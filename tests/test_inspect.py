from __future__ import annotations

import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pymobile.android import inspect_aar  # noqa: E402


def make_aar(path: Path, *, with_bridge: bool = True) -> None:
    classes = io.BytesIO()
    with zipfile.ZipFile(classes, "w") as jar:
        jar.writestr("com/example/demo/Core.class", b"fake")
        jar.writestr("io/github/intersetwq/pymobile/runtime/PymobileBridge.class", b"fake")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("jni/arm64-v8a/libpython3.14.so", b"so")
        archive.writestr("jni/arm64-v8a/libsqlite3_python.so", b"so")
        archive.writestr("jni/x86_64/libpython3.14.so", b"so")
        archive.writestr("assets/pymobile/manifest.json", b"{}")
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


if __name__ == "__main__":
    unittest.main()
