from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.android import inspect_aar  # noqa: E402
from droidpy.appcheck import inspect_app  # noqa: E402


def make_aar(path: Path, *, with_bridge: bool = True) -> None:
    classes = io.BytesIO()
    with zipfile.ZipFile(classes, "w") as jar:
        jar.writestr("com/example/demo/Core.class", b"fake")
        jar.writestr("io/github/intersetwq/droidpy/runtime/DroidpyBridge.class", b"fake")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("jni/arm64-v8a/libpython3.14.so", b"so")
        archive.writestr("jni/arm64-v8a/libsqlite3_python.so", b"so")
        archive.writestr("jni/x86_64/libpython3.14.so", b"so")
        archive.writestr("assets/droidpy/manifest.json", b"{}")
        if with_bridge:
            archive.writestr("classes.jar", classes.getvalue())
        archive.writestr("AndroidManifest.xml", b"<manifest/>")


class InspectTests(unittest.TestCase):
    def test_inspect_aar_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.aar"
            make_aar(path)
            summary = inspect_aar(path, expected_class="com/example/demo/Core.class")
            self.assertEqual(summary["abis"], ["arm64-v8a", "x86_64"])
            self.assertEqual(
                summary["native_libs"]["arm64-v8a"],
                ["libpython3.14.so", "libsqlite3_python.so"],
            )
            self.assertEqual(summary["asset_entries"], 1)
            self.assertEqual(summary["class_count"], 2)
            self.assertTrue(summary["bridge_class_found"])
            self.assertEqual(summary["sha256"], __import__("hashlib").sha256(path.read_bytes()).hexdigest())

    def test_missing_bridge_class_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.aar"
            make_aar(path, with_bridge=False)
            summary = inspect_aar(path, expected_class="com/example/demo/Core.class")
            self.assertFalse(summary["bridge_class_found"])
            self.assertEqual(summary["abis"], ["arm64-v8a", "x86_64"])


class AppIntegrationTests(unittest.TestCase):
    def _write_app(self, root: Path, build_text: str, *, aar: Path | None = None) -> None:
        app = root / "app"
        app.mkdir(parents=True)
        (app / "build.gradle.kts").write_text(build_text, encoding="utf-8")
        (root / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
        if aar is not None:
            libs = app / "libs"
            libs.mkdir()
            target = libs / aar.name
            target.write_bytes(aar.read_bytes())
            sidecar = target.with_suffix(".json")
            sidecar.write_text(
                json.dumps({"bridge_class": "com/example/demo/Core.class"}),
                encoding="utf-8",
            )

    def test_app_integration_passes_static_and_dynamic_abi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            aar = root / "demo.aar"
            make_aar(aar)
            build = """
android {
    defaultConfig {
        minSdk = 24
        ndk { abiFilters += "arm64-v8a" }
    }
    packaging { jniLibs { useLegacyPackaging = true } }
}
dependencies { implementation(files("libs/demo.aar")) }
"""
            self._write_app(root, build, aar=aar)
            report = inspect_app(root, abi="arm64-v8a")
            self.assertTrue(report["ok"], report["checks"])
            names = {item["name"] for item in report["checks"]}
            self.assertIn("useLegacyPackaging", names)
            self.assertIn("ABI selection", names)
            self.assertEqual(report["aars"][0]["abis"], ["arm64-v8a", "x86_64"])

    def test_app_integration_reports_missing_legacy_packaging_and_abi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            aar = root / "demo.aar"
            make_aar(aar)
            build = """
val appAbi = providers.gradleProperty("abi").orNull ?: "arm64-v8a"
android {
    defaultConfig {
        ndk { abiFilters += appAbi }
    }
}
dependencies { implementation(files("libs/demo.aar")) }
"""
            self._write_app(root, build, aar=aar)
            report = inspect_app(root, abi="armeabi-v7a")
            self.assertFalse(report["ok"])
            failed = {item["name"] for item in report["checks"] if not item["ok"]}
            self.assertIn("useLegacyPackaging", failed)
            self.assertIn("ABI selection", failed)

            dynamic = inspect_app(root)
            self.assertFalse(dynamic["ok"])
            dynamic_failed = {item["name"] for item in dynamic["checks"] if not item["ok"]}
            self.assertIn("useLegacyPackaging", dynamic_failed)
            self.assertNotIn("ABI selection", dynamic_failed)
            abi_check = next(
                item for item in dynamic["checks"] if item["name"] == "ABI selection"
            )
            self.assertIn("dynamic -Pabi", abi_check["detail"])


if __name__ == "__main__":
    unittest.main()
