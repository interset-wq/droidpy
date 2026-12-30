import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pymobile import __version__  # noqa: E402
from pymobile.bindings import generate_bindings  # noqa: E402
from pymobile.config import load_config  # noqa: E402
from pymobile.runtime_artifact import (  # noqa: E402
    RuntimeArtifactError,
    core_asset_path,
    core_id_for,
    feature_metadata,
    load_runtime_metadata,
    render_runtime_host_java,
    runtime_aar_name,
    runtime_classifier,
    stamp_feature_aar,
)
from pymobile.templates import render_bridge_java, render_module_build_gradle  # noqa: E402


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
        self.assertEqual(
            runtime_aar_name("3.13", "x86_64"),
            f"pymobile-runtime-{__version__}-cp313-x86_64.aar",
        )
        config = load_config(ROOT / "examples" / "hello_core")
        self.assertEqual(core_id_for(config), "hello_core")
        self.assertEqual(core_asset_path("hello_core"), "pymobile/cores/hello_core.imy")
        host = render_runtime_host_java("3.14")
        self.assertIn("public static void ensureCore(Context context, String coreId, String assetPath)", host)
        self.assertIn('PYTHON_VERSION = "3.14"', host)
        self.assertIn("PymobileBridge.initialize(application)", host)
        self.assertIn("PymobileBridge.addSysPath", host)
        self.assertNotIn("com.chaquo", host)

    def test_load_runtime_metadata_from_sidecar_and_embedded(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            aar = root / "runtime.aar"
            payload = {
                "kind": "runtime",
                "runtime_version": "0.1.0",
                "runtime_engine": "pymobile",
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

    def test_stamp_feature_aar_preserves_payload_and_embeds_descriptor(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            full = root / "full.aar"
            with zipfile.ZipFile(full, "w") as archive:
                archive.writestr("AndroidManifest.xml", "<manifest/>")
                archive.writestr("classes.jar", b"classes")
                archive.writestr("jni/arm64-v8a/libpymobile_ext_orjson.orjson.cpython-314-aarch64-linux-android.so", b"lib")
                archive.writestr("assets/pymobile/cores/hello_core.imy", _zip_bytes({"hello_core/__init__.py": b"a"}))
                archive.writestr("assets/other/data.txt", b"keep")
            destination = root / "feature.aar"
            embedded = stamp_feature_aar(
                full,
                destination,
                core_id="hello_core",
                abi="arm64-v8a",
                python_version="3.14",
                runtime_version="0.1.0",
                embedded_metadata={"native_modules": ["orjson.orjson"]},
            )
            self.assertEqual(embedded, feature_metadata(
                core_id="hello_core",
                asset="pymobile/cores/hello_core.imy",
                abi="arm64-v8a",
                python_version="3.14",
                runtime_version="0.1.0",
            ) | {"native_modules": ["orjson.orjson"]})
            with zipfile.ZipFile(destination) as archive:
                names = set(archive.namelist())
                self.assertIn("classes.jar", names)
                self.assertIn("assets/other/data.txt", names)
                self.assertIn("assets/pymobile/cores/hello_core.imy", names)
                self.assertIn("jni/arm64-v8a/libpymobile_ext_orjson.orjson.cpython-314-aarch64-linux-android.so", names)
                self.assertIn("META-INF/pymobile/feature.json", names)
                descriptor = json.loads(archive.read("META-INF/pymobile/feature.json"))
                self.assertEqual(descriptor["runtime_version"], "0.1.0")
                self.assertEqual(descriptor["kind"], "feature")

    def test_shared_codegen_uses_runtime_host(self):
        config = load_config(ROOT / "examples" / "hello_core")
        info = {
            "core_id": "hello_core",
            "asset_path": "pymobile/cores/hello_core.imy",
            "runtime_aar": "/tmp/runtime.aar",
            "runtime_version": "0.1.0",
            "classifier": "cp314-arm64-v8a",
        }
        bridge = render_bridge_java(config, shared_runtime=info)
        self.assertIn("PymobileRuntimeHost.ensureCore", bridge)
        self.assertNotIn("PymobileBridge.initialize", bridge)
        bindings = generate_bindings(config, shared_runtime=info)
        runtime = bindings["PymobileRuntime.java"]
        self.assertIn("PymobileRuntimeHost.ensureCore", runtime)
        self.assertNotIn("PymobileBridge.initialize", runtime)
        self.assertIn(
            "PymobileBridge.initialize",
            generate_bindings(config)["PymobileRuntime.java"],
        )
        self.assertIn("PymobileBridge.initialize", render_bridge_java(config))
        gradle = render_module_build_gradle(
            config,
            None,
            include_runtime=False,
            shared_runtime=info,
        )
        self.assertIn("compileOnly files('/tmp/runtime.aar')", gradle)
        self.assertNotIn("CMakeLists.txt", gradle)
        self.assertIn("consumerProguardFiles 'consumer-rules.pro'", gradle)

    def test_consumer_rules_keep_jni_and_generated_api(self):
        from pymobile.templates import render_consumer_rules

        rules = render_consumer_rules("io.example.core")
        self.assertIn("-keep class io.github.intersetwq.pymobile.runtime.** { *; }", rules)
        self.assertIn("-keep class io.example.core.** { *; }", rules)
        runtime_rules = render_consumer_rules("io.github.intersetwq.pymobile.runtime")
        self.assertEqual(runtime_rules.count("pymobile.runtime.**"), 1)


class BuildMetadataTests(unittest.TestCase):
    def test_non_split_build_metadata_records_pymobile_runtime(self):
        from pymobile.android import build_android

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            workspace = root / "workspace"
            built_dir = workspace / "pymobile-core" / "build" / "outputs" / "aar"
            built_dir.mkdir(parents=True)
            config = load_config(ROOT / "examples" / "hello_core").with_abis(("arm64-v8a",))
            classes = root / "classes.jar"
            with zipfile.ZipFile(classes, "w") as archive:
                archive.writestr(config.class_file, b"fake")
            built = built_dir / "pymobile-core-release.aar"
            with zipfile.ZipFile(built, "w") as archive:
                archive.writestr("classes.jar", classes.read_bytes())
                archive.writestr("jni/arm64-v8a/libpython3.14.so", b"x")
            info = {
                "payloads": [{"abi": "arm64-v8a", "payload_id": "cp314-arm64-v8a-test"}],
                "licenses": [],
                "native_modules": ["_ssl"],
                "feature_asset": "",
            }
            with mock.patch("pymobile.android.find_android_sdk", return_value=root), \
                    mock.patch("pymobile.android.detect_build_python", return_value="/py"), \
                    mock.patch("pymobile.android._ensure_prefixes", return_value=({"arm64-v8a": "/prefix"}, root, {})), \
                    mock.patch("pymobile.preflight.resolve_for_build", return_value={"ok": True, "packages": []}), \
                    mock.patch("pymobile.android._prepare_workspace", return_value=(workspace, info)), \
                    mock.patch("pymobile.android._run_gradle"):
                result = build_android(config, output_dir=root / "dist")
            self.assertEqual(result.metadata["classifier"], "cp314-arm64-v8a")
            self.assertEqual(result.metadata["abis"], ["arm64-v8a"])
            self.assertEqual(result.metadata["abi"], "arm64-v8a")
            self.assertIsNone(result.metadata["runtime"])
            self.assertEqual(result.metadata["runtime_engine"], "pymobile")
            self.assertIsNotNone(result.metadata["runtime_version"])
            self.assertEqual(result.metadata["payloads"][0]["payload_id"], "cp314-arm64-v8a-test")


if __name__ == "__main__":
    unittest.main()
