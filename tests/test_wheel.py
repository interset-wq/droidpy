from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy._preflight_worker import parse_simple_index  # noqa: E402
from droidpy.config import load_config  # noqa: E402
from droidpy.preflight import format_report  # noqa: E402
from droidpy.templates import render_module_build_gradle  # noqa: E402
from droidpy.wheel import (  # noqa: E402
    build_index,
    parse_wheel_filename,
    verify_wheel,
)
from droidpy.wheel_recipes import (  # noqa: E402
    RecipeError,
    find_recipe,
    load_recipe,
)

REAL_ORJSON_X86 = ROOT / "examples" / "fastapi_v2" / "wheels" / "orjson-3.13.0-cp314-cp314-android_24_x86_64.whl"
REAL_ORJSON_ARM = ROOT / "examples" / "fastapi_v2" / "wheels" / "orjson-3.13.0-cp314-cp314-android_24_arm64_v8a.whl"


def _write_minimal_project(root: Path, python_section: str = "") -> None:
    (root / "src" / "demo_app").mkdir(parents=True)
    (root / "src" / "demo_app" / "__init__.py").write_text(
        "def start(data_dir, token):\n    return 1\n\n"
        "def stop():\n    pass\n\n"
        "def version():\n    return '0.1.0'\n",
        encoding="utf-8",
    )
    (root / "droidpy.toml").write_text(
        '[package]\nname = "demo-app"\nversion = "0.1.0"\nmodule = "demo_app"\n'
        + python_section,
        encoding="utf-8",
    )


def _pure_wheel(
    path: Path,
    name: str = "demo_pkg",
    version: str = "1.0.0",
    *,
    license_text: str = "",
) -> Path:
    dist = f"{name.replace('-', '_')}-{version}"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    if license_text:
        metadata += f"License: {license_text}\n"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{dist}.dist-info/METADATA", metadata)
        archive.writestr(f"{dist}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(f"{dist}.dist-info/RECORD", "")
        archive.writestr(f"{dist}.dist-info/top_level.txt", "demo_pkg\n")
    return path


def _native_wheel_with_payload(path: Path, member: str, payload: bytes) -> Path:
    dist = "demo_pkg-1.0.0"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{dist}.dist-info/METADATA", "Metadata-Version: 2.1\nName: demo-pkg\nVersion: 1.0.0\n")
        archive.writestr(f"{dist}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp314-cp314-android_24_x86_64\n")
        archive.writestr(f"{dist}.dist-info/RECORD", "")
        archive.writestr(member, payload)
    return path


class RecipeTests(unittest.TestCase):
    def test_repository_recipes_load(self) -> None:
        orjson = load_recipe(ROOT / "recipes" / "orjson")
        self.assertEqual(orjson.name, "orjson")
        self.assertEqual(orjson.kind, "python")
        self.assertEqual(orjson.build_backend, "maturin")
        self.assertEqual(orjson.python_versions, ("3.14",))
        self.assertEqual(len(orjson.patches), 1)
        self.assertEqual(orjson.test_import, "orjson")

        lxml = load_recipe(ROOT / "recipes" / "lxml")
        self.assertEqual(lxml.deps, ("zlib", "libxml2", "libxslt"))
        self.assertEqual(lxml.python_versions, ("3.13", "3.14"))

        regex = load_recipe(ROOT / "recipes" / "regex")
        self.assertEqual(regex.name, "regex")
        self.assertEqual(regex.kind, "python")
        self.assertEqual(regex.build_backend, "setuptools")
        self.assertEqual(regex.python_versions, ("3.14",))
        self.assertEqual(len(regex.patches), 1)
        self.assertEqual(regex.test_import, "regex")

        zlib = load_recipe(ROOT / "recipes" / "zlib")
        self.assertEqual(zlib.kind, "library")
        self.assertEqual(zlib.build_backend, "cmake")
        self.assertEqual(zlib.python_versions, ())

        libxslt = load_recipe(ROOT / "recipes" / "libxslt")
        self.assertEqual(libxslt.deps, ("libxml2",))
        self.assertTrue(any("{dep:libxml2}" in arg for arg in libxslt.cmake_args))

        libffi = load_recipe(ROOT / "recipes" / "libffi")
        self.assertEqual(libffi.kind, "library")
        self.assertEqual(libffi.build_backend, "autotools")
        self.assertEqual(libffi.python_versions, ())

        cffi = load_recipe(ROOT / "recipes" / "cffi")
        self.assertEqual(cffi.version, "2.1.1")
        self.assertEqual(cffi.deps, ("libffi",))
        self.assertEqual(cffi.test_import, "cffi")

        openssl = load_recipe(ROOT / "recipes" / "openssl")
        self.assertEqual(openssl.kind, "library")
        self.assertEqual(openssl.build_backend, "openssl")
        self.assertEqual(openssl.python_versions, ())

        cryptography = load_recipe(ROOT / "recipes" / "cryptography")
        self.assertEqual(cryptography.version, "51.0.1")
        self.assertEqual(cryptography.build_backend, "maturin")
        self.assertEqual(cryptography.deps, ("openssl",))
        self.assertEqual(cryptography.env["OPENSSL_STATIC"], "1")
        self.assertEqual(cryptography.test_import, "cryptography")

        new_wheels = {
            "aiohttp": "3.14.5",
            "frozenlist": "1.8.0",
            "multidict": "7.3.0",
            "propcache": "0.5.4",
            "yarl": "1.25.1",
            "zstandard": "0.26.0",
        }
        for name, version in new_wheels.items():
            recipe = load_recipe(ROOT / "recipes" / name)
            self.assertEqual(recipe.name, name)
            self.assertEqual(recipe.version, version)
            self.assertEqual(recipe.kind, "python")
            self.assertEqual(recipe.build_backend, "setuptools")
            self.assertEqual(recipe.python_versions, ("3.14",))
            self.assertEqual(recipe.test_import, name)

    def test_find_recipe_by_name_and_path(self) -> None:
        by_name = find_recipe("orjson", recipes_root=ROOT / "recipes")
        self.assertEqual(by_name.name, "orjson")
        by_path = find_recipe(str(ROOT / "recipes" / "orjson"), recipes_root=ROOT / "recipes")
        self.assertEqual(by_path.name, "orjson")
        with self.assertRaises(RecipeError):
            find_recipe("does-not-exist", recipes_root=ROOT / "recipes")

    def test_invalid_recipes_are_rejected(self) -> None:
        cases = {
            "missing name": '[recipe]\nversion = "1"\n',
            "bad kind": '[recipe]\nname = "x"\nversion = "1"\nkind = "rust"\n',
            "bad python": '[recipe]\nname = "x"\nversion = "1"\npython-versions = ["3.9"]\n',
            "empty python list": '[recipe]\nname = "x"\nversion = "1"\npython-versions = []\n',
            "bad abi": '[recipe]\nname = "x"\nversion = "1"\nabis = ["armeabi-v7a"]\n',
            "bad min sdk": '[recipe]\nname = "x"\nversion = "1"\nmin-sdk = 21\n',
            "bad backend": '[recipe]\nname = "x"\nversion = "1"\nbuild-backend = "cmake"\n',
            "missing patch": '[recipe]\nname = "x"\nversion = "1"\npatches = ["nope.py"]\n',
            "bad sha": '[recipe]\nname = "x"\nversion = "1"\nsource = "https://example.com/x.tar.gz"\nsha256 = "abc"\n',
            "library from pypi": '[recipe]\nname = "x"\nversion = "1"\nkind = "library"\n',
            "bad env": '[recipe]\nname = "x"\nversion = "1"\n[env]\n"BAD KEY" = "1"\n',
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label, text in cases.items():
                directory = root / label.replace(" ", "-")
                directory.mkdir()
                (directory / "recipe.toml").write_text(text, encoding="utf-8")
                with self.subTest(label=label), self.assertRaises(RecipeError):
                    load_recipe(directory)

    def test_library_accepts_cmake_args_and_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "libfoo"
            directory.mkdir()
            (directory / "recipe.toml").write_text(
                '[recipe]\nname = "libfoo"\nversion = "1.2.3"\nkind = "library"\n'
                'source = "https://example.com/libfoo.tar.gz"\nbuild-backend = "cmake"\n'
                'abis = ["x86_64"]\nmin-sdk = 24\n'
                'cmake-args = ["-DFOO={dep:zlib}/lib"]\n'
                '[env]\nFOO_ROOT = "{dep:zlib}"\n',
                encoding="utf-8",
            )
            recipe = load_recipe(directory)
            self.assertEqual(recipe.kind, "library")
            self.assertEqual(recipe.cmake_args, ("-DFOO={dep:zlib}/lib",))
            self.assertEqual(recipe.env, {"FOO_ROOT": "{dep:zlib}"})


class IndexConfigTests(unittest.TestCase):
    def test_custom_indexes_are_loaded_and_ordered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index_dir = root / "index"
            index_dir.mkdir()
            _write_minimal_project(
                root,
                '\n[python]\nindex_url = "index"\n'
                'extra_index_urls = ["https://example.com/simple/"]\n'
                "bundled_index = true\n",
            )
            config = load_config(root)
            self.assertEqual(config.index_url, str(index_dir.resolve()))
            self.assertEqual(config.extra_index_urls, ("https://example.com/simple",))
            self.assertTrue(config.bundled_index)
            urls = config.index_urls
            self.assertEqual(urls[0], str(index_dir.resolve()))
            self.assertEqual(urls[1], "https://example.com/simple")
            self.assertEqual(len(urls), 3 if "DROIDPY_BUNDLED_INDEX_URL" not in __import__("os").environ else len(urls))

    def test_missing_local_index_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_project(root, '\n[python]\nindex_url = "missing-index"\n')
            with self.assertRaises(Exception):
                load_config(root)

    def test_bad_index_types_are_rejected(self) -> None:
        for section in (
            '\n[python]\nindex_url = 3\n',
            '\n[python]\nindex_url = ""\n',
            '\n[python]\nextra_index_urls = "https://example.com"\n',
            '\n[python]\nbundled_index = "yes"\n',
        ):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_minimal_project(root, section)
                with self.assertRaises(Exception):
                    load_config(root)

    def test_indexes_are_not_embedded_in_gradle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index_dir = root / "index"
            index_dir.mkdir()
            _write_minimal_project(
                root,
                '\n[python]\nrequirements = ["lxml==6.2.1"]\n'
                'index_url = "index"\n'
                'extra_index_urls = ["https://example.com/simple/"]\n',
            )
            config = load_config(root)
            self.assertEqual(
                config.index_urls,
                (str(index_dir.resolve()), "https://example.com/simple"),
            )
            gradle = render_module_build_gradle(
                config, {"x86_64": "/prefix/x86_64"}
            )
            self.assertNotIn("pip {", gradle)
            self.assertNotIn("options(", gradle)
            self.assertNotIn("chaquo", gradle)
            self.assertIn("CMakeLists.txt", gradle)


class SimpleIndexParsingTests(unittest.TestCase):
    def test_parse_simple_index(self) -> None:
        page = """
        <html><body>
        <a href="../orjson-3.13.0-cp314-cp314-android_24_x86_64.whl#sha256=abc">orjson wheel</a>
        <a href="https://example.com/files/lxml-6.2.1-cp314-cp314-android_24_x86_64.whl">lxml</a>
        <a href="../not-a-wheel.tar.gz">sdist</a>
        <a href="../download">demo_pkg-1.0.0-py3-none-any.whl</a>
        </body></html>
        """
        entries = parse_simple_index(page, "https://index.example/simple/orjson/")
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0][0], "orjson-3.13.0-cp314-cp314-android_24_x86_64.whl")
        self.assertEqual(
            entries[0][1],
            "https://index.example/simple/orjson-3.13.0-cp314-cp314-android_24_x86_64.whl#sha256=abc",
        )
        self.assertEqual(entries[1][1], "https://example.com/files/lxml-6.2.1-cp314-cp314-android_24_x86_64.whl")
        self.assertEqual(entries[2][0], "demo_pkg-1.0.0-py3-none-any.whl")

    def test_format_report_shows_index_source(self) -> None:
        report = {
            "ok": True,
            "target": {"python_version": "3.14", "min_sdk": 24, "abis": ["x86_64"]},
            "packages": [
                {
                    "name": "lxml",
                    "version": "6.2.1",
                    "kind": "native",
                    "source": "index",
                    "index_url": "/repo/index",
                    "wheels": ["lxml-6.2.1-cp314-cp314-android_24_x86_64.whl"],
                    "extras": [],
                }
            ],
            "problems": [],
            "warnings": [],
        }
        text = format_report(report)
        self.assertIn("index /repo/index", text)


class WheelIndexTests(unittest.TestCase):
    def test_build_index_layout_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheels = root / "wheels"
            wheels.mkdir()
            _pure_wheel(wheels / "demo_pkg-1.0.0-py3-none-any.whl")
            _pure_wheel(wheels / "demo_pkg-2.0.0-py3-none-any.whl", version="2.0.0")
            (wheels / "notes.txt").write_text("ignored", encoding="utf-8")
            output = root / "index"
            build_index(wheels, output)
            self.assertTrue((output / "index.html").is_file())
            project_page = (output / "demo-pkg" / "index.html").read_text(encoding="utf-8")
            self.assertIn("demo_pkg-1.0.0-py3-none-any.whl", project_page)
            self.assertIn("demo_pkg-2.0.0-py3-none-any.whl", project_page)
            self.assertIn("#sha256=", project_page)
            self.assertIn("../demo_pkg-1.0.0-py3-none-any.whl", project_page)
            self.assertTrue((output / "demo_pkg-1.0.0-py3-none-any.whl").is_file())
            self.assertTrue((output / "demo_pkg-2.0.0-py3-none-any.whl").is_file())
            root_page = (output / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="demo-pkg/"', root_page)
            # Re-running over an existing output is fine.
            build_index(wheels, output)
            entries = parse_simple_index(
                project_page, (output / "demo-pkg" / "index.html").as_uri()
            )
            self.assertEqual(len(entries), 2)

    def test_build_index_writes_license_inventory_and_rejects_gpl(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheels = root / "wheels"
            wheels.mkdir()
            _pure_wheel(
                wheels / "demo_pkg-1.0.0-py3-none-any.whl",
                license_text="MIT",
            )
            output = root / "index"
            build_index(wheels, output)
            rows = json.loads((output / "licenses.json").read_text(encoding="utf-8"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["name"], "demo_pkg")
            self.assertEqual(rows[0]["version"], "1.0.0")
            self.assertEqual(rows[0]["license"], "MIT")
            self.assertEqual(rows[0]["wheels"], ["demo_pkg-1.0.0-py3-none-any.whl"])
            notice = (output / "NOTICE").read_text(encoding="utf-8")
            self.assertIn("demo_pkg 1.0.0: MIT", notice)
            self.assertIn("wheel: demo_pkg-1.0.0-py3-none-any.whl", notice)

            bad = root / "bad"
            bad.mkdir()
            _pure_wheel(
                bad / "bad_pkg-1.0.0-py3-none-any.whl",
                name="bad_pkg",
                license_text="GPL-3.0-only",
            )
            with self.assertRaises(Exception) as ctx:
                build_index(bad, root / "bad-index")
            self.assertIn("GPL", str(ctx.exception))

    def test_build_index_with_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheels = root / "wheels"
            wheels.mkdir()
            _pure_wheel(wheels / "demo_pkg-1.0.0-py3-none-any.whl")
            output = root / "index"
            build_index(wheels, output, base_url="https://example.com/simple")
            project_page = (output / "demo-pkg" / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="https://example.com/simple/demo_pkg-1.0.0-py3-none-any.whl#sha256=', project_page)
            root_page = (output / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="https://example.com/simple/demo-pkg/"', root_page)


class WheelVerifyTests(unittest.TestCase):
    def test_parse_wheel_filename(self) -> None:
        parsed = parse_wheel_filename("orjson-3.13.0-cp314-cp314-android_24_x86_64.whl")
        self.assertEqual(parsed["name"], "orjson")
        self.assertEqual(parsed["version"], "3.13.0")
        self.assertEqual(parsed["py"], ["cp314"])
        self.assertEqual(parsed["plat"], ["android_24_x86_64"])
        with_build = parse_wheel_filename("pkg-1.0-1-cp313-cp313-android_24_arm64_v8a.whl")
        self.assertEqual(with_build["build"], "1")
        abi3 = parse_wheel_filename("cryptography-51.0.1-cp314-abi3-android_24_x86_64.whl")
        self.assertEqual(abi3["py"], ["cp314"])
        self.assertEqual(abi3["abi"], ["abi3"])
        self.assertIsNone(parse_wheel_filename("not-a-wheel.tar.gz"))

    def test_committed_android_wheel_passes(self) -> None:
        report = verify_wheel(REAL_ORJSON_X86, python_version="3.14", abis=["x86_64"], min_sdk=24)
        self.assertTrue(report["ok"], report["errors"])
        self.assertFalse(report["pure"])
        self.assertTrue(report["files"])
        self.assertTrue(all(entry["pages_16kb"] for entry in report["files"]))
        self.assertTrue(any(entry["pyinit_symbols"] for entry in report["files"]))
        self.assertEqual(report["files"][0]["machine"], "x86_64")

    def test_wrong_abi_and_python_are_rejected(self) -> None:
        wrong_abi = verify_wheel(REAL_ORJSON_ARM, python_version="3.14", abis=["x86_64"], min_sdk=24)
        self.assertFalse(wrong_abi["ok"])
        self.assertTrue(any("does not match ABI" in error for error in wrong_abi["errors"]))
        wrong_elf = verify_wheel(REAL_ORJSON_X86, python_version="3.14", abis=["arm64-v8a"], min_sdk=24)
        self.assertFalse(wrong_elf["ok"])
        self.assertTrue(any("does not match requested ABI" in error for error in wrong_elf["errors"]))
        wrong_py = verify_wheel(REAL_ORJSON_X86, python_version="3.13", abis=["x86_64"], min_sdk=24)
        self.assertFalse(wrong_py["ok"])
        self.assertTrue(any("do not match cp313" in error for error in wrong_py["errors"]))
        wrong_sdk = verify_wheel(REAL_ORJSON_X86, python_version="3.14", abis=["x86_64"], min_sdk=30)
        self.assertFalse(wrong_sdk["ok"])

    def test_pure_wheel_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _pure_wheel(Path(tmp) / "demo_pkg-1.0.0-py3-none-any.whl")
            report = verify_wheel(path, python_version="3.14", abis=["x86_64"])
            self.assertTrue(report["ok"], report["errors"])
            self.assertTrue(report["pure"])

    def test_broken_wheels_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            not_zip = root / "demo_pkg-1.0.0-cp314-cp314-android_24_x86_64.whl"
            not_zip.write_bytes(b"not a zip")
            self.assertFalse(verify_wheel(not_zip, python_version="3.14", abis=["x86_64"])["ok"])

            bad_name = root / "demo_pkg-1.0.0.zip"
            self.assertFalse(verify_wheel(bad_name, python_version="3.14", abis=["x86_64"])["ok"])

            no_so = _native_wheel_with_payload(
                root / "demo_pkg-1.0.0-cp314-cp314-android_24_x86_64.whl",
                "demo_pkg-1.0.0.dist-info/METADATA",
                b"Metadata-Version: 2.1\n",
            )
            report = verify_wheel(no_so, python_version="3.14", abis=["x86_64"])
            self.assertFalse(report["ok"])
            self.assertTrue(any("contains no .so" in error for error in report["errors"]))

            bad_elf = _native_wheel_with_payload(
                root / "broken_pkg-1.0.0-cp314-cp314-android_24_x86_64.whl",
                "broken_pkg.cpython-314-x86_64-linux-android.so",
                b"\x7fELF" + b"\x00" * 100,
            )
            report = verify_wheel(bad_elf, python_version="3.14", abis=["x86_64"])
            self.assertFalse(report["ok"])
            self.assertTrue(any("invalid ELF" in error for error in report["errors"]))

    def test_wheel_with_wrong_platform_tag_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _pure_wheel(Path(tmp) / "demo_pkg-1.0.0-py3-none-linux_x86_64.whl")
            report = verify_wheel(path, python_version="3.14", abis=["x86_64"])
            self.assertFalse(report["ok"])

    def test_platform_shared_library_wheel_is_accepted(self) -> None:
        with zipfile.ZipFile(REAL_ORJSON_X86) as source:
            member = next(name for name in source.namelist() if name.endswith(".so"))
            elf_payload = source.read(member)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flet_libdemo-1.0-1-py3-none-android_24_x86_64.whl"
            dist = "flet_libdemo-1.0.dist-info"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(f"{dist}/METADATA", "Metadata-Version: 2.1\nName: flet-libdemo\nVersion: 1.0\n")
                archive.writestr(
                    f"{dist}/WHEEL",
                    "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: py3-none-android_24_x86_64\n",
                )
                archive.writestr(f"{dist}/RECORD", "")
                archive.writestr("opt/lib/libdemo.so", elf_payload)
            report = verify_wheel(path, python_version="3.14", abis=["x86_64"], min_sdk=24)
            self.assertTrue(report["ok"], report["errors"])
            self.assertFalse(report["pure"])
            self.assertEqual([entry["path"] for entry in report["files"]], ["opt/lib/libdemo.so"])
            wrong_py_path = Path(tmp) / "flet_libdemo-1.0-1-py310-none-android_24_x86_64.whl"
            wrong_py_path.write_bytes(path.read_bytes())
            wrong_py = verify_wheel(
                wrong_py_path, python_version="3.14", abis=["x86_64"], min_sdk=24
            )
            self.assertFalse(wrong_py["ok"])
            self.assertTrue(
                any("do not match Python 3.14" in error for error in wrong_py["errors"])
            )


class WheelCliTests(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "droidpy", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_verify_exit_codes(self) -> None:
        good = self._run(
            "wheel", "verify", str(REAL_ORJSON_X86), "--python", "3.14", "--abis", "x86_64"
        )
        self.assertEqual(good.returncode, 0, good.stderr + good.stdout)
        self.assertIn("16 KB pages: yes", good.stdout)
        bad = self._run(
            "wheel", "verify", str(REAL_ORJSON_X86), "--python", "3.14", "--abis", "arm64-v8a"
        )
        self.assertEqual(bad.returncode, 1)
        self.assertIn("FAIL", bad.stdout)

    def test_verify_json_output(self) -> None:
        result = self._run(
            "wheel", "verify", str(REAL_ORJSON_X86), "--python", "3.14", "--abis", "x86_64", "--json"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        import json

        payload = json.loads(result.stdout)
        self.assertTrue(payload[0]["ok"])
        self.assertEqual(payload[0]["name"], "orjson")

    def test_index_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheels = root / "wheels"
            wheels.mkdir()
            _pure_wheel(wheels / "demo_pkg-1.0.0-py3-none-any.whl")
            output = root / "index"
            result = self._run("wheel", "index", str(wheels), "--output", str(output))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((output / "index.html").is_file())
            self.assertTrue((output / "demo-pkg" / "index.html").is_file())

    def test_missing_recipe_reports_error(self) -> None:
        result = self._run("wheel", "build", "no-such-recipe-xyz")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not found", result.stderr)


if __name__ == "__main__":
    unittest.main()
