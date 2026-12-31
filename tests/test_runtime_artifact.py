import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy import __version__  # noqa: E402
from droidpy.bindings import generate_bindings  # noqa: E402
from droidpy.config import load_config  # noqa: E402
from droidpy.runtime_artifact import (  # noqa: E402
    RuntimeArtifactError,
    core_asset_path,
    core_id_for,
    feature_metadata,
    load_runtime_metadata,
    render_runtime_host_java,
    rewrite_deterministic_aar,
    runtime_aar_name,
    runtime_classifier,
    stamp_feature_aar,
)
from droidpy.templates import render_bridge_java, render_module_build_gradle  # noqa: E402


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
            f"droidpy-runtime-{__version__}-cp313-x86_64.aar",
        )
        config = load_config(ROOT / "examples" / "hello_core")
        self.assertEqual(core_id_for(config), "hello_core")
        self.assertEqual(core_asset_path("hello_core"), "droidpy/cores/hello_core.imy")
        host = render_runtime_host_java("3.14")
        self.assertIn("public static void ensureCore(Context context, String coreId, String assetPath)", host)
        self.assertIn('PYTHON_VERSION = "3.14"', host)
        self.assertIn("DroidpyBridge.initialize(application)", host)
        self.assertIn("DroidpyBridge.addSysPath", host)
        self.assertNotIn("com.chaquo", host)

    def test_load_runtime_metadata_from_sidecar_and_embedded(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            aar = root / "runtime.aar"
            payload = {
                "kind": "runtime",
                "runtime_version": "0.1.0",
                "runtime_engine": "droidpy",
                "python_version": "3.14",
                "abi": "arm64-v8a",
            }
            with zipfile.ZipFile(aar, "w") as archive:
                archive.writestr("META-INF/droidpy/runtime.json", json.dumps(payload))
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
                archive.writestr("jni/arm64-v8a/libdroidpy_ext_orjson.orjson.cpython-314-aarch64-linux-android.so", b"lib")
                archive.writestr("assets/droidpy/cores/hello_core.imy", _zip_bytes({"hello_core/__init__.py": b"a"}))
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
                asset="droidpy/cores/hello_core.imy",
                abi="arm64-v8a",
                python_version="3.14",
                runtime_version="0.1.0",
            ) | {"native_modules": ["orjson.orjson"]})
            with zipfile.ZipFile(destination) as archive:
                names = set(archive.namelist())
                self.assertIn("classes.jar", names)
                self.assertIn("assets/other/data.txt", names)
                self.assertIn("assets/droidpy/cores/hello_core.imy", names)
                self.assertIn("jni/arm64-v8a/libdroidpy_ext_orjson.orjson.cpython-314-aarch64-linux-android.so", names)
                self.assertIn("META-INF/droidpy/feature.json", names)
                descriptor = json.loads(archive.read("META-INF/droidpy/feature.json"))
                self.assertEqual(descriptor["runtime_version"], "0.1.0")
                self.assertEqual(descriptor["kind"], "feature")

    def test_rewrite_deterministic_aar_is_bit_identical(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            nested = _zip_bytes({"B.class": b"b", "A.class": b"a"})
            outputs = []
            for index, order in enumerate((
                ["z.txt", "classes.jar", "a.txt"],
                ["a.txt", "z.txt", "classes.jar"],
            )):
                source = root / f"source-{index}.aar"
                with zipfile.ZipFile(source, "w") as archive:
                    for item in order:
                        info = zipfile.ZipInfo(item, (2026, 1, 1 + index, 12, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED if item != "a.txt" else zipfile.ZIP_STORED
                        info.external_attr = 0o600 << 16
                        data = nested if item == "classes.jar" else item.encode("ascii")
                        archive.writestr(info, data)
                destination = root / f"normalized-{index}.aar"
                rewrite_deterministic_aar(
                    source,
                    destination,
                    extra_entries={"META-INF/droidpy/feature.json": b"{}\n"},
                )
                outputs.append(destination.read_bytes())
            self.assertEqual(outputs[0], outputs[1])
            normalized = root / "normalized-0.aar"
            with zipfile.ZipFile(normalized) as archive:
                names = archive.namelist()
                self.assertEqual(names, sorted(names))
                for info in archive.infolist():
                    self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                with zipfile.ZipFile(__import__("io").BytesIO(archive.read("classes.jar"))) as jar:
                    self.assertEqual(jar.namelist(), ["A.class", "B.class"])
                    for info in jar.infolist():
                        self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))

    def test_payload_installer_supports_wheel_files_modes(self):
        source = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                  "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                  "DroidpyPayload.java").read_text(encoding="utf-8")
        self.assertIn("wheel_files", source)
        self.assertIn(".wheel_files", source)
        self.assertIn("Unsupported wheel_files mode", source)
        self.assertIn("droidpyVersion", source)
        diagnostics = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                       "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                       "DroidpyDiagnostics.java").read_text(encoding="utf-8")
        self.assertIn("diagnostics_json", diagnostics)
        self.assertIn("payloadId", diagnostics)
        self.assertIn("formatReport", diagnostics)
        self.assertIn("setProfilingEnabled", diagnostics)
        self.assertIn("resetProfiling", diagnostics)
        self.assertIn("profilingReport", diagnostics)
        profiler = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                    "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                    "DroidpyProfiler.java").read_text(encoding="utf-8")
        for fragment in (
            "setEnabled",
            "isEnabled",
            "reset",
            "measure",
            "snapshot",
            "enabled",
            "totalNanos",
            "avgNanos",
            "maxNanos",
        ):
            self.assertIn(fragment, profiler)
        debug = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                 "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                 "DroidpyDebug.java").read_text(encoding="utf-8")
        self.assertIn("getPythonTraceback", debug)
        self.assertIn("isDebuggable", debug)

    def test_platform_surface_includes_p31_operations(self):
        java = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                "DroidpyPlatform.java").read_text(encoding="utf-8")
        c_source = (ROOT / "droidpy" / "runtime" / "android" / "c" /
                    "droidpy_platform.c").read_text(encoding="utf-8")
        for method in (
            "networkType",
            "batteryLevel",
            "appVersion",
            "setClipboard",
            "getClipboard",
            "shareText",
            "createNotificationChannel",
            "notifyWithId",
            "pickDocument",
            "createDocument",
            "persistUriPermission",
            "releaseUriPermission",
            "copyContentToFile",
            "copyFileToContent",
            "handleActivityResult",
            "nativeDocumentResult",
            "registerHost",
            "unregisterHost",
            "hasHost",
            "hostCount",
            "invokeHost",
        ):
            self.assertIn(method + "(", java, method)
        for function in (
            "network_type",
            "battery_level",
            "set_clipboard",
            "get_clipboard",
            "share_text",
            "create_notification_channel",
            "notify_with_id",
            "pick_document",
            "create_document",
            "persist_uri_permission",
            "release_uri_permission",
            "copy_content_to_file",
            "copy_file_to_content",
            "call_host",
            "has_host",
            "host_count",
        ):
            self.assertIn(function, c_source, function)
        service_java = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                        "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                        "DroidpyPlatformService.java").read_text(encoding="utf-8")
        for method in ("onTimeout(int startId)", "onTimeout(int startId, int foregroundServiceType)",
                       "startForeground rejected"):
            self.assertIn(method, service_java, method)
        self.assertIn("Manifest.permission.POST_NOTIFICATIONS", java)
        bridge_source = (ROOT / "droidpy" / "runtime" / "android" / "c" /
                         "droidpy_bridge.c").read_text(encoding="utf-8")
        bridge_java = (ROOT / "droidpy" / "runtime" / "android" / "java" /
                       "io" / "github" / "intersetwq" / "droidpy" / "runtime" /
                       "DroidpyBridge.java").read_text(encoding="utf-8")
        self.assertIn("droidpy_py_to_java_value", bridge_source)
        self.assertIn("droidpy_java_to_py_value", bridge_source)
        self.assertIn("nativeLiveCallbackRefCount", bridge_source)
        self.assertIn("liveCallbackRefCount", bridge_java)
        self.assertIn("config.site_import = 0;", bridge_source)

    def test_generated_bridge_exposes_diagnostics(self):
        config = load_config(ROOT / "examples" / "hello_core")
        bridge = render_bridge_java(config)
        self.assertIn("public static String diagnostics()", bridge)
        self.assertIn("DroidpyDiagnostics.reportJson(version())", bridge)
        no_version = config.__class__(
            **{
                **config.__dict__,
                "service": config.service.__class__(
                    start=config.service.start, stop=config.service.stop, version=None
                ),
            }
        )
        bridge = render_bridge_java(no_version)
        self.assertIn("DroidpyDiagnostics.reportJson(\"\")", bridge)

    def test_shared_codegen_uses_runtime_host(self):
        config = load_config(ROOT / "examples" / "hello_core")
        info = {
            "core_id": "hello_core",
            "asset_path": "droidpy/cores/hello_core.imy",
            "runtime_aar": "/tmp/runtime.aar",
            "runtime_version": "0.1.0",
            "classifier": "cp314-arm64-v8a",
        }
        bridge = render_bridge_java(config, shared_runtime=info)
        self.assertIn("DroidpyRuntimeHost.ensureCore", bridge)
        self.assertNotIn("DroidpyBridge.initialize", bridge)
        bindings = generate_bindings(config, shared_runtime=info)
        runtime = bindings["DroidpyRuntime.java"]
        self.assertIn("DroidpyRuntimeHost.ensureCore", runtime)
        self.assertNotIn("DroidpyBridge.initialize", runtime)
        self.assertIn(
            "DroidpyBridge.initialize",
            generate_bindings(config)["DroidpyRuntime.java"],
        )
        self.assertIn("DroidpyBridge.initialize", render_bridge_java(config))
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
        from droidpy.templates import render_consumer_rules

        rules = render_consumer_rules("io.example.core")
        self.assertIn("-keep class io.github.intersetwq.droidpy.runtime.** { *; }", rules)
        self.assertIn("-keep class io.example.core.** { *; }", rules)
        runtime_rules = render_consumer_rules("io.github.intersetwq.droidpy.runtime")
        self.assertEqual(runtime_rules.count("droidpy.runtime.**"), 1)


class BuildMetadataTests(unittest.TestCase):
    def test_non_split_build_metadata_records_droidpy_runtime(self):
        from droidpy.android import build_android

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            workspace = root / "workspace"
            built_dir = workspace / "droidpy-core" / "build" / "outputs" / "aar"
            built_dir.mkdir(parents=True)
            config = load_config(ROOT / "examples" / "hello_core").with_abis(("arm64-v8a",))
            classes = root / "classes.jar"
            with zipfile.ZipFile(classes, "w") as archive:
                archive.writestr(config.class_file, b"fake")
            built = built_dir / "droidpy-core-release.aar"
            with zipfile.ZipFile(built, "w") as archive:
                archive.writestr("classes.jar", classes.read_bytes())
                archive.writestr("jni/arm64-v8a/libpython3.14.so", b"x")
            info = {
                "payloads": [{"abi": "arm64-v8a", "payload_id": "cp314-arm64-v8a-test"}],
                "licenses": [],
                "native_modules": ["_ssl"],
                "feature_asset": "",
            }
            with mock.patch("droidpy.android.find_android_sdk", return_value=root), \
                    mock.patch("droidpy.android.detect_build_python", return_value="/py"), \
                    mock.patch("droidpy.android._ensure_prefixes", return_value=({"arm64-v8a": "/prefix"}, root, {})), \
                    mock.patch("droidpy.preflight.resolve_for_build", return_value={"ok": True, "packages": []}), \
                    mock.patch("droidpy.android._prepare_workspace", return_value=(workspace, info)), \
                    mock.patch("droidpy.android._run_gradle"):
                result = build_android(config, output_dir=root / "dist")
            self.assertEqual(result.metadata["classifier"], "cp314-arm64-v8a")
            self.assertEqual(result.metadata["abis"], ["arm64-v8a"])
            self.assertEqual(result.metadata["abi"], "arm64-v8a")
            self.assertIsNone(result.metadata["runtime"])
            self.assertEqual(result.metadata["runtime_engine"], "droidpy")
            self.assertIsNotNone(result.metadata["runtime_version"])
            self.assertEqual(result.metadata["payloads"][0]["payload_id"], "cp314-arm64-v8a-test")
            sbom_path = root / "dist" / "hello_core-0.1.0-android.cdx.json"
            notice_path = root / "dist" / "hello_core-0.1.0-android.NOTICE"
            self.assertTrue(sbom_path.is_file())
            self.assertTrue(notice_path.is_file())
            self.assertEqual(json.loads(sbom_path.read_text(encoding="utf-8"))["bomFormat"], "CycloneDX")
            self.assertIn("hello_core 0.1.0 NOTICE", notice_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
