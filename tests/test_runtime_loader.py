from __future__ import annotations

import ast
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.runtime import droidpy_loader as loader  # noqa: E402


def _wheel(path: Path, package: str, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


class _RuntimeState:
    def __enter__(self):
        self.meta_path = list(sys.meta_path)
        self.sys_path = list(sys.path)
        self.environ = {key: os.environ.get(key) for key in ("TMPDIR", "TEMP", "TMP")}
        self.tempdir = tempfile.tempdir
        self.dont_write_bytecode = sys.dont_write_bytecode
        self.modules = set(sys.modules)
        return self

    def __exit__(self, *_exc):
        sys.meta_path[:] = self.meta_path
        sys.path[:] = self.sys_path
        for key, value in self.environ.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        tempfile.tempdir = self.tempdir
        sys.dont_write_bytecode = self.dont_write_bytecode
        for name in list(sys.modules):
            if name not in self.modules:
                del sys.modules[name]


class RuntimeLoaderTests(unittest.TestCase):
    def test_bootstrap_top_level_imports_stay_pure(self):
        # droidpy_loader is imported from stdlib.zip before the native finder
        # is registered, so top-level imports must not pull native modules
        # such as binascii (used by zipfile).
        tree = ast.parse(Path(loader.__file__).read_text(encoding="utf-8"))
        names = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertLessEqual(names, {"__future__", "importlib", "os", "sys"})

    def test_extract_mode_reads_package_data_and_reuses_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = root / "droidpy" / "payloads" / "cp314-test"
            wheels = payload / "wheels"
            wheels.mkdir(parents=True)
            native = root / "native"
            native.mkdir()
            wheel = _wheel(
                wheels / "probe-1.0-py3-none-any.whl",
                "probe",
                {
                    "probe/__init__.py": (
                        "from pathlib import Path\n"
                        "VALUE = 42\n"
                        "def read_data():\n"
                        "    return Path(__file__).with_name('data.txt').read_text(encoding='utf-8')\n"
                    ).encode(),
                    "probe/data.txt": b"package-data\n",
                    "probe/_native.so": b"native-extension",
                },
            )
            (payload / loader.WHEEL_MODE_MARKER).write_text("extract\n", encoding="utf-8")

            with _RuntimeState():
                summary = loader.install(str(payload), str(native))
                site_packages = payload / loader.SITE_PACKAGES_DIR
                self.assertIn("wheel_files=extract", summary)
                self.assertIn("reused=False", summary)
                fresh_bytes = summary.split("bytes=")[1].split()[0]
                self.assertIn(str(site_packages), summary)
                self.assertIn(str(site_packages), sys.path)
                self.assertNotIn(str(wheel), sys.path)
                self.assertTrue((site_packages / "probe" / "__init__.py").is_file())
                self.assertTrue((site_packages / "probe" / "data.txt").is_file())
                self.assertFalse((site_packages / "probe" / "_native.so").exists())
                self.assertFalse((site_packages / "probe" / "__pycache__").exists())

                import probe  # noqa: PLC0415

                self.assertEqual(probe.VALUE, 42)
                self.assertEqual(probe.read_data(), "package-data\n")
                state = loader.diagnostics()
                self.assertEqual(state["wheel_files"], "extract")
                self.assertEqual(state["wheel_count"], 1)
                self.assertIn("probe-1.0-py3-none-any.whl", state["wheels"])
                self.assertEqual(state["extract_reused"], False)
                self.assertGreater(state["extracted_bytes"], 0)
                self.assertTrue(state["python_version"].startswith(tuple(f"3.{n}" for n in range(6, 20))))
                self.assertIn("native_modules_available", state)
                self.assertIn("native_modules_loaded", state)

                temp = site_packages.with_name(site_packages.name + ".tmp")
                temp.mkdir()
                (temp / "stale.txt").write_text("partial", encoding="utf-8")
                summary = loader.install(str(payload), str(native))
                self.assertIn("reused=True", summary)
                self.assertIn("bytes=" + fresh_bytes, summary)
                self.assertFalse(temp.exists())
                self.assertEqual(sys.path.count(str(site_packages)), 1)

    def test_zip_mode_keeps_wheel_archives_on_sys_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = root / "droidpy" / "payloads" / "cp314-test"
            wheels = payload / "wheels"
            wheels.mkdir(parents=True)
            native = root / "native"
            native.mkdir()
            wheel = _wheel(
                wheels / "zipdata-1.0-py3-none-any.whl",
                "zipdata",
                {
                    "zipdata/__init__.py": (
                        "from pathlib import Path\n"
                        "def read_data():\n"
                        "    return Path(__file__).with_name('data.txt').read_text(encoding='utf-8')\n"
                    ).encode(),
                    "zipdata/data.txt": b"package-data\n",
                },
            )

            with _RuntimeState():
                summary = loader.install(str(payload), str(native))
                self.assertIn("wheel_files=zip", summary)
                self.assertIn(str(wheel), sys.path)
                self.assertFalse((payload / loader.SITE_PACKAGES_DIR).exists())
                import zipdata  # noqa: PLC0415

                with self.assertRaises(OSError):
                    zipdata.read_data()

    def test_extract_mode_rejects_unsafe_or_invalid_wheels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = root / "payload"
            payload.mkdir()
            wheel = _wheel(
                root / "bad-1.0-py3-none-any.whl",
                "bad",
                {"../escape.py": b"bad", "bad/__init__.py": b""},
            )
            with self.assertRaises(RuntimeError):
                loader.prepare_site_packages(str(payload), [str(wheel)])
            self.assertFalse((payload / loader.SITE_PACKAGES_DIR).exists())
            self.assertFalse((payload / (loader.SITE_PACKAGES_DIR + ".tmp")).exists())
            self.assertFalse((root / "escape.py").exists())

            (payload / loader.WHEEL_MODE_MARKER).write_text("unpack\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                loader._wheel_mode(str(payload))


if __name__ == "__main__":
    unittest.main()
