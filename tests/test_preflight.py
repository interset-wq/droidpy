from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy._preflight_worker import (  # noqa: E402
    _wheel_build_sort_key,
    local_wheel_requires_dist,
    marker_environment,
    parse_simple_index_entries,
    parse_wheel_filename,
    wheel_requires_dist_from_url,
    wheel_supports,
)
from droidpy.preflight import format_report  # noqa: E402

EXAMPLE_STDLIB = ROOT / "examples" / "hello_core"
EXAMPLE_FASTAPI = ROOT / "examples" / "fastapi_core"
EXAMPLE_FASTAPI_V2 = ROOT / "examples" / "fastapi_v2"


def wheel(filename: str) -> dict:
    parsed = parse_wheel_filename(filename)
    assert parsed is not None, filename
    return parsed


class WheelCompatibilityTests(unittest.TestCase):
    def test_parse_wheel_with_build_tag(self) -> None:
        parsed = wheel("cryptography-42.0.8-1-cp313-cp313-android_24_arm64_v8a.whl")
        self.assertEqual(parsed["name"], "cryptography")
        self.assertEqual(parsed["version"], "42.0.8")
        self.assertEqual(parsed["python"], ["cp313"])
        self.assertEqual(parsed["abi"], ["cp313"])
        self.assertEqual(parsed["platform"], ["android_24_arm64_v8a"])
        self.assertIsNone(parse_wheel_filename("not-a-wheel.tar.gz"))

    def test_pure_wheel(self) -> None:
        item = wheel("fastapi-0.120.0-py3-none-any.whl")
        self.assertEqual(wheel_supports(item, "3.13", "arm64-v8a", 24), "pure")
        self.assertEqual(wheel_supports(item, "3.14", "x86_64", 24), "pure")

    def test_android_wheel_tags(self) -> None:
        item = wheel("numpy-1.26.2-0-cp313-cp313-android_24_arm64_v8a.whl")
        self.assertEqual(wheel_supports(item, "3.13", "arm64-v8a", 24), "android")
        self.assertIsNone(wheel_supports(item, "3.13", "x86_64", 24))
        self.assertIsNone(wheel_supports(item, "3.14", "arm64-v8a", 24))
        # android_24 wheel is not installable when minSdk is 21
        self.assertIsNone(wheel_supports(item, "3.13", "arm64-v8a", 21))

    def test_old_api_wheel_with_newer_min_sdk(self) -> None:
        item = wheel("numpy-1.26.2-0-cp312-cp312-android_21_arm64_v8a.whl")
        self.assertEqual(wheel_supports(item, "3.12", "arm64-v8a", 24), "android")

    def test_abi3_wheel(self) -> None:
        item = wheel("demo-1.0-cp38-abi3-android_24_arm64_v8a.whl")
        self.assertEqual(wheel_supports(item, "3.13", "arm64-v8a", 24), "android")
        self.assertIsNone(wheel_supports(item, "3.7", "arm64-v8a", 24))

    def test_desktop_wheel_is_not_android(self) -> None:
        item = wheel("cryptography-42.0.8-cp313-cp313-manylinux_2_28_aarch64.whl")
        self.assertIsNone(wheel_supports(item, "3.13", "arm64-v8a", 24))

    def test_platform_shared_library_wheel(self) -> None:
        # Flet's support-library wheels use py3-none-android_24_*.
        item = wheel("flet_libjpeg-3.2.1-1-py3-none-android_24_arm64_v8a.whl")
        self.assertEqual(item["build"], "1")
        self.assertEqual(wheel_supports(item, "3.14", "arm64-v8a", 24), "android")
        self.assertIsNone(wheel_supports(item, "3.14", "x86_64", 24))
        self.assertIsNone(wheel_supports(item, "3.14", "arm64-v8a", 21))
        self.assertIsNone(
            wheel_supports(
                wheel("demo-1.0-py3-none-manylinux_2_28_x86_64.whl"),
                "3.14",
                "x86_64",
                24,
            )
        )

    def test_higher_wheel_build_is_preferred(self) -> None:
        wheels = [
            {"tags": wheel("flet_libcpp_shared-27.3.13750724-4-py3-none-android_24_arm64_v8a.whl")},
            {"tags": wheel("flet_libcpp_shared-27.3.13750724-11-py3-none-android_24_arm64_v8a.whl")},
            {"tags": wheel("flet_libcpp_shared-27.3.13750724-2-py3-none-android_24_arm64_v8a.whl")},
        ]
        ordered = sorted(wheels, key=_wheel_build_sort_key, reverse=True)
        self.assertEqual(ordered[0]["tags"]["build"], "11")

    def test_simple_index_captures_requires_python(self) -> None:
        entries = parse_simple_index_entries(
            '<a rel="internal" href="demo-1.0-py3-none-any.whl#sha256='
            + "a" * 64
            + '" data-requires-python="&gt;=3.12">demo-1.0-py3-none-any.whl</a>',
            "https://example.test/simple/demo/",
        )
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["requires_python"], ">=3.12")
        self.assertEqual(entries[0]["sha256"], "a" * 64)

    def test_wheel_metadata_from_url_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "demo-1.0-py3-none-any.whl"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(
                    "demo-1.0.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n"
                    "Requires-Dist: flet-libjpeg==3.2.1\n",
                )
            cache = root / "cache"
            result = wheel_requires_dist_from_url(path.as_uri(), cache)
            self.assertEqual(result, ["flet-libjpeg==3.2.1"])
            meta_files = list((cache / "wheel-meta").glob("*.json"))
            self.assertEqual(len(meta_files), 1)
            # Remove the wheel so the second call must use the cached metadata.
            path.unlink()
            self.assertEqual(
                wheel_requires_dist_from_url(path.as_uri(), cache),
                ["flet-libjpeg==3.2.1"],
            )

    def test_marker_environment(self) -> None:
        env = marker_environment("3.13", "arm64-v8a")
        self.assertEqual(env["sys_platform"], "android")
        self.assertEqual(env["platform_system"], "Android")
        self.assertEqual(env["python_version"], "3.13")
        self.assertEqual(env["platform_machine"], "aarch64")
        self.assertEqual(marker_environment("3.13", "x86_64")["platform_machine"], "x86_64")

    def test_local_wheel_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / "demo-1.0-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr(
                    "demo-1.0.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n"
                    "Requires-Dist: typing-extensions>=4.16.0\n"
                    'Requires-Dist: colorama; sys_platform == "win32"\n',
                )
            self.assertEqual(
                local_wheel_requires_dist(str(wheel)),
                ["typing-extensions>=4.16.0", 'colorama; sys_platform == "win32"'],
            )
            self.assertEqual(local_wheel_requires_dist(str(Path(tmp) / "missing.whl")), [])


def sample_report(ok: bool) -> dict:
    target = {"python_version": "3.13", "min_sdk": 24, "abis": ["arm64-v8a"]}
    if ok:
        return {
            "ok": True,
            "target": target,
            "packages": [
                {"name": "fastapi", "version": "0.120.0", "kind": "pure", "source": "pypi", "extras": []},
                {"name": "pydantic", "version": "1.10.24", "kind": "pure", "source": "pypi", "extras": []},
                {"name": "cryptography", "version": "42.0.8", "kind": "native", "source": "index", "index_url": "/repo/index", "extras": []},
            ],
            "problems": [],
            "warnings": [],
        }
    return {
        "ok": False,
        "target": target,
        "packages": [
            {"name": "fastapi", "version": "0.170.1", "kind": "pure", "source": "pypi", "extras": []},
        ],
        "problems": [
            {
                "name": "pydantic-core",
                "kind": "missing-native",
                "required_by": ["fastapi 0.170.1", "pydantic 2.14.4"],
                "detail": "version 2.14.4 only provides a source distribution",
                "suggestion": "Pin pydantic==1.10.24",
            }
        ],
        "warnings": ["could not fetch dependency metadata for x"],
    }


class FormatReportTests(unittest.TestCase):
    def test_ok_report(self) -> None:
        text = format_report(sample_report(True))
        self.assertIn("Dependency preflight (Python 3.13, minSdk 24, ABIs arm64-v8a)", text)
        self.assertIn("fastapi", text)
        self.assertIn("pure", text)
        self.assertIn("index /repo/index", text)
        self.assertIn("Preflight result: all requirements look installable", text)
        self.assertNotIn("Problems", text)

    def test_problem_report(self) -> None:
        text = format_report(sample_report(False))
        self.assertIn("Problems (1):", text)
        self.assertIn("pydantic-core", text)
        self.assertIn("fastapi 0.170.1 -> pydantic 2.14.4", text)
        self.assertIn("hint: Pin pydantic==1.10.24", text)
        self.assertIn("Warnings:", text)
        self.assertIn("Preflight result: problems found", text)

    def test_skipped_and_empty_reports(self) -> None:
        skipped = format_report({"skipped": True, "reason": "offline", "ok": True, "target": {}})
        self.assertIn("skipped: offline", skipped)
        empty = format_report(
            {
                "ok": True,
                "empty": True,
                "target": {"python_version": "3.14", "min_sdk": 24, "abis": ["arm64-v8a"]},
            }
        )
        self.assertIn("no third-party requirements", empty)


def _run_worker_via_build_python(project: Path, request_overrides: dict | None = None) -> dict:
    from droidpy.android import detect_build_python
    from droidpy.config import load_config

    config = load_config(project)
    build_python = detect_build_python(config)
    request = {
        "requirements": list(config.index_requirements),
        "requirements_file": None,
        "local_wheels": [
            {"path": str(wheel), "filename": wheel.name} for wheel in config.local_wheels
        ],
        "wheelhouse": str(config.wheelhouse_dir) if config.wheelhouse_dir else None,
        "index_urls": list(config.index_urls),
        "python_version": config.android.python_version,
        "min_sdk": config.android.min_sdk,
        "abis": list(config.android.abis),
        "cache_dir": tempfile.mkdtemp(prefix="droidpy-preflight-cache-"),
    }
    if request_overrides:
        request.update(request_overrides)
    process = subprocess.run(
        [build_python, str(ROOT / "droidpy" / "_preflight_worker.py")],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert process.returncode in (0, 1), process.stderr
    return json.loads(process.stdout)


@unittest.skipUnless(os.environ.get("DROIDPY_LIVE_TESTS") == "1", "set DROIDPY_LIVE_TESTS=1 for network tests")
class LivePreflightTests(unittest.TestCase):
    def test_fastapi_pinned_stack_passes(self) -> None:
        report = _run_worker_via_build_python(EXAMPLE_FASTAPI)
        self.assertTrue(report["ok"], report)
        names = {item["name"] for item in report["packages"]}
        self.assertTrue({"fastapi", "pydantic", "starlette", "uvicorn"}.issubset(names))

    def test_latest_fastapi_flags_pydantic_core(self) -> None:
        report = _run_worker_via_build_python(
            EXAMPLE_FASTAPI, {"requirements": ["fastapi"], "python_version": "3.13"}
        )
        self.assertFalse(report["ok"], report)
        self.assertIn("pydantic-core", [problem["name"] for problem in report["problems"]])

    def test_stdlib_example_has_no_requirements(self) -> None:
        report = _run_worker_via_build_python(EXAMPLE_STDLIB)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["packages"], [])

    def test_custom_index_supplies_native_wheel(self) -> None:
        from droidpy.wheel import build_index

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheels = root / "wheels"
            wheels.mkdir()
            wheel = ROOT / "examples" / "fastapi_v2" / "wheels" / "orjson-3.13.0-cp314-cp314-android_24_arm64_v8a.whl"
            (wheels / wheel.name).write_bytes(wheel.read_bytes())
            index = build_index(wheels, root / "index")
            report = _run_worker_via_build_python(
                EXAMPLE_FASTAPI,
                {
                    "requirements": ["orjson==3.13.0"],
                    "python_version": "3.14",
                    "abis": ["arm64-v8a"],
                    "wheelhouse": None,
                    "index_urls": [str(index)],
                },
            )
            self.assertTrue(report["ok"], report)
            packages = {item["name"]: item for item in report["packages"]}
            self.assertEqual(packages["orjson"]["source"], "index")
            self.assertEqual(packages["orjson"]["index_url"], str(index))
            self.assertEqual(packages["orjson"]["wheels"], [wheel.name])

    def test_fastapi_v2_uses_local_pydantic_core_and_orjson_wheels(self) -> None:
        report = _run_worker_via_build_python(EXAMPLE_FASTAPI_V2)
        self.assertTrue(report["ok"], report)
        packages = {item["name"]: item for item in report["packages"]}
        core = packages["pydantic-core"]
        self.assertEqual(core["kind"], "native")
        self.assertEqual(core["source"], "wheelhouse")
        self.assertEqual(core["version"], "2.50.5")
        orjson = packages["orjson"]
        self.assertEqual(orjson["kind"], "native")
        self.assertEqual(orjson["source"], "wheelhouse")
        self.assertEqual(orjson["version"], "3.13.0")


if __name__ == "__main__":
    unittest.main()
