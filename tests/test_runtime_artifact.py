import json
import tempfile
import unittest
import zipfile
from unittest import mock
from pathlib import Path

from pymobile.bindings import generate_bindings
from pymobile.config import load_config
from pymobile.runtime_artifact import (
    RuntimeArtifactError,
    core_asset_path,
    core_id_for,
    load_runtime_metadata,
    render_runtime_host_java,
    runtime_aar_name,
    runtime_classifier,
    split_feature_aar,
)
from pymobile.templates import render_bridge_java, render_module_build_gradle

ROOT = Path(__file__).resolve().parents[1]


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class RuntimeArtifactTests(unittest.TestCase):
    def test_names_and_ids(self):
        self.assertEqual(runtime_classifier("3.14", "arm64-v8a"), "cp314-arm64-v8a")
        self.assertEqual(runtime_aar_name("3.13", "x86_64"), "pymobile-runtime-0.1.0-cp313-x86_64.aar")
        config = load_config(ROOT / "examples" / "qilv_core")
        self.assertEqual(core_id_for(config), "qilv_core")
        self.assertEqual(core_asset_path("qilv_core"), "pymobile/cores/qilv_core.imy")
        host = render_runtime_host_java("3.14")
        self.assertIn("public static void ensureCore(Context context, String coreId, String assetPath)", host)
        self.assertIn('PYTHON_VERSION = "3.14"', host)

    def test_load_runtime_metadata_from_sidecar_and_embedded(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            aar = root / "runtime.aar"
            payload = {
                "kind": "runtime",
                "runtime_version": "0.1.0",
                "python_version": "3.14",
                "abi": "arm64-v8a",
            }
            with zipfile.ZipFile(aar, "w") as archive:
                archive.writestr("META-INF/pymobile/runtime.json", json.dumps(payload))
            self.assertEqual(load_runtime_metadata(aar)["abi"], "arm64-v8a")
            aar.with_suffix(".json").write_text(json.dumps(dict(payload, abi="x86_64")), encoding="utf-8")
            self.assertEqual(load_runtime_metadata(aar)["abi"], "x86_64")
            bogus = root / "bogus.aar"
            with zipfile.ZipFile(bogus, "w") as archive:
                archive.writestr("classes.jar", b"x")
            with self.assertRaises(RuntimeArtifactError):
                load_runtime_metadata(bogus)

    def test_split_feature_aar_strips_runtime_and_combines_imy(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            full = root / "full.aar"
            with zipfile.ZipFile(full, "w") as archive:
                archive.writestr("AndroidManifest.xml", "<manifest/>")
                archive.writestr("classes.jar", b"classes")
                archive.writestr("jni/arm64-v8a/libpython3.14.so", b"runtime-lib")
                archive.writestr("libs/chaquopy_java-17.2.0.jar", b"chaquopy-java")
                archive.writestr("proguard.txt", "-keep class com.chaquo.python.** { *; }")
                archive.writestr("assets/chaquopy/app.imy", _zip_bytes({"qilv_core/__init__.pyc": b"a"}))
                archive.writestr(
                    "assets/chaquopy/requirements-common.imy",
                    _zip_bytes({"fastapi/__init__.pyc": b"b"}),
                )
                archive.writestr(
                    "assets/chaquopy/requirements-arm64-v8a.imy",
                    _zip_bytes({"fastapi/_speedups.so": b"c"}),
                )
                archive.writestr("assets/chaquopy/stdlib-common.imy", _zip_bytes({"os.pyc": b"d"}))
                archive.writestr("assets/other/data.txt", b"keep")
            destination = root / "feature.aar"
            split_feature_aar(
                full,
                destination,
                core_id="qilv_core",
                abi="arm64-v8a",
                python_version="3.14",
                runtime_version="0.1.0",
            )
            with zipfile.ZipFile(destination) as archive:
                names = set(archive.namelist())
                self.assertIn("classes.jar", names)
                self.assertIn("assets/other/data.txt", names)
                self.assertIn("assets/pymobile/cores/qilv_core.imy", names)
                self.assertIn("META-INF/pymobile/feature.json", names)
                self.assertFalse(any(n.startswith("jni/") for n in names))
                self.assertFalse(any(n.startswith("assets/chaquopy/") for n in names))
                self.assertFalse(any(n.startswith("libs/") for n in names))
                self.assertNotIn("proguard.txt", names)
                embedded = json.loads(archive.read("META-INF/pymobile/feature.json"))
                self.assertEqual(embedded["runtime_version"], "0.1.0")
                import io

                core_entries = zipfile.ZipFile(io.BytesIO(archive.read("assets/pymobile/cores/qilv_core.imy")))
                self.assertEqual(
                    set(core_entries.namelist()),
                    {
                        "qilv_core/__init__.pyc",
                        "fastapi/__init__.pyc",
                        "fastapi/_speedups.so",
                    },
                )

    def test_split_codegen_uses_runtime_host(self):
        config = load_config(ROOT / "examples" / "qilv_core")
        info = {
            "core_id": "qilv_core",
            "asset_path": "pymobile/cores/qilv_core.imy",
            "runtime_aar": "/tmp/runtime.aar",
            "runtime_version": "0.1.0",
            "classifier": "cp314-arm64-v8a",
        }
        bridge = render_bridge_java(config, shared_runtime=info)
        self.assertIn("PymobileRuntimeHost.ensureCore", bridge)
        self.assertNotIn("Python.start(new AndroidPlatform", bridge)
        bindings = generate_bindings(config, shared_runtime=info)
        runtime = bindings["PymobileRuntime.java"]
        self.assertIn("PymobileRuntimeHost.ensureCore", runtime)
        self.assertNotIn("Python.start(new AndroidPlatform", runtime)
        self.assertIn(
            "Python.start(new AndroidPlatform",
            generate_bindings(config)["PymobileRuntime.java"],
        )
        self.assertIn("Python.start(new AndroidPlatform", render_bridge_java(config))
        gradle = render_module_build_gradle(
            config,
            "/usr/bin/python3.14",
            None,
            shared_runtime=info,
        )
        self.assertIn("compileOnly files('/tmp/runtime.aar')", gradle)



class BuildMetadataTests(unittest.TestCase):
    def test_non_split_build_metadata_has_classifier_and_no_runtime(self):
        from pymobile.android import build_android

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            workspace = root / "workspace"
            built_dir = workspace / "pymobile-core" / "build" / "outputs" / "aar"
            built_dir.mkdir(parents=True)
            config = load_config(ROOT / "examples" / "qilv_core").with_abis(("arm64-v8a",))
            classes = root / "classes.jar"
            with zipfile.ZipFile(classes, "w") as archive:
                archive.writestr(config.class_file, b"fake")
            built = built_dir / "pymobile-core-release.aar"
            with zipfile.ZipFile(built, "w") as archive:
                archive.writestr("classes.jar", classes.read_bytes())
                archive.writestr("jni/arm64-v8a/libpython3.14.so", b"x")
            with mock.patch("pymobile.android.find_android_sdk", return_value=root), \
                    mock.patch("pymobile.android.detect_build_python", return_value="/py"), \
                    mock.patch("pymobile.android._prepare_workspace", return_value=workspace), \
                    mock.patch("pymobile.android._run_gradle"):
                result = build_android(config, output_dir=root / "dist")
            self.assertEqual(result.metadata["classifier"], "cp314-arm64-v8a")
            self.assertEqual(result.metadata["abis"], ["arm64-v8a"])
            self.assertEqual(result.metadata["abi"], "arm64-v8a")
            self.assertIsNone(result.metadata["runtime"])
            self.assertIsNone(result.metadata["runtime_version"])


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
