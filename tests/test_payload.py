from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.config import load_config  # noqa: E402
from droidpy.payload import (  # noqa: E402
    PayloadError,
    _reject_forbidden_license,
    build_app_wheel_entries,
    build_stdlib_zip,
    download_wheel,
    prepare_runtime_payload,
    select_wheel_download,
)


def _pure_wheel(path: Path, name: str, version: str, files: dict[str, bytes]) -> Path:
    entries = dict(files)
    dist_info = f"{name.replace('-', '_')}-{version}.dist-info"
    entries[f"{dist_info}/METADATA"] = (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense: MIT\n"
    ).encode()
    entries[f"{dist_info}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode()
    records = []
    for entry_name, data in sorted(entries.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        records.append(f"{entry_name},sha256={digest},{len(data)}")
    records.append(f"{dist_info}/RECORD,,")
    entries[f"{dist_info}/RECORD"] = ("\n".join(records) + "\n").encode()
    with zipfile.ZipFile(path, "w") as archive:
        for entry_name, data in entries.items():
            archive.writestr(entry_name, data)
    return path


class PayloadTests(unittest.TestCase):
    def test_select_wheel_download_per_abi(self):
        package = {
            "name": "demo",
            "version": "1.0",
            "downloads": [
                {
                    "filename": "demo-1.0-cp314-cp314-android_24_arm64_v8a.whl",
                    "url": "https://example.invalid/arm.whl",
                    "sha256": "a" * 64,
                },
                {
                    "filename": "demo-1.0-py3-none-any.whl",
                    "url": "https://example.invalid/pure.whl",
                    "sha256": "b" * 64,
                },
            ],
        }
        chosen = select_wheel_download(package, "3.14", "x86_64", 24)
        self.assertEqual(chosen["filename"], "demo-1.0-py3-none-any.whl")
        native_only = dict(package, downloads=[package["downloads"][0]])
        self.assertEqual(
            select_wheel_download(native_only, "3.14", "arm64-v8a", 24)["filename"],
            "demo-1.0-cp314-cp314-android_24_arm64_v8a.whl",
        )
        with self.assertRaises(PayloadError):
            select_wheel_download(native_only, "3.14", "x86_64", 24)

    def test_download_wheel_local_wheelhouse_and_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "demo").mkdir(parents=True)
            (root / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            (root / "wheels").mkdir()
            wheel = _pure_wheel(
                root / "wheels" / "idna-3.10-py3-none-any.whl",
                "idna",
                "3.10",
                {"idna/__init__.py": b"VALUE = 1\n"},
            )
            (root / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n'
                '[python]\nwheelhouse = "wheels"\nrequirements = ["idna==3.10"]\n',
                encoding="utf-8",
            )
            config = load_config(root)
            item = {
                "filename": wheel.name,
                "path": str(wheel),
                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            }
            self.assertEqual(download_wheel(item, config=config, cache_dir=root / "cache"), wheel)
            item["sha256"] = "0" * 64
            # Local paths are verified later by resolve_wheels; download_wheel returns them.
            self.assertEqual(download_wheel(item, config=config, cache_dir=root / "cache"), wheel)
            # A local PEP 503 index link carries a file:// URL with a #sha256 fragment.
            file_item = {
                "filename": wheel.name,
                "url": wheel.as_uri() + "#sha256=" + hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            }
            self.assertEqual(
                download_wheel(file_item, config=config, cache_dir=root / "cache"), wheel
            )

    def test_app_wheel_contains_sources_and_recovery_helper(self):
        root = ROOT / "examples" / "hello_core"
        config = load_config(root)
        entries = build_app_wheel_entries(config)
        self.assertIn("hello_core/__init__.py", entries)
        self.assertIn("hello_core/service.py", entries)
        self.assertIn("droidpy_recovery.py", entries)
        self.assertIn("hello_core-0.1.0.dist-info/METADATA", entries)
        self.assertNotIn("__pycache__", " ".join(entries))

    def test_stdlib_zip_and_native_payload_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "prefix"
            (prefix / "include" / "python3.14").mkdir(parents=True)
            (prefix / "include" / "python3.14" / "Python.h").write_text("", encoding="utf-8")
            stdlib = prefix / "lib" / "python3.14"
            stdlib.mkdir(parents=True)
            (stdlib / "os.py").write_text("", encoding="utf-8")
            (stdlib / "extra.py").write_text("", encoding="utf-8")
            (stdlib / "test").mkdir()
            (stdlib / "test" / "test_bad.py").write_text("", encoding="utf-8")
            dynload = stdlib / "lib-dynload"
            dynload.mkdir()
            suffix = ".cpython-314-aarch64-linux-android.so"
            (dynload / f"_ssl{suffix}").write_bytes(b"ssl")
            (dynload / f"_testcapi{suffix}").write_bytes(b"skip")
            (prefix / "lib").mkdir(exist_ok=True)
            for name in (
                "libpython3.14.so",
                "libpython3.so",
                "libssl_python.so",
                "libcrypto_python.so",
                "libsqlite3_python.so",
            ):
                (prefix / "lib" / name).write_bytes(b"lib")

            project = root / "project"
            (project / "src" / "demo").mkdir(parents=True)
            (project / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            wheel = _pure_wheel(
                root / "idna-3.10-py3-none-any.whl",
                "idna",
                "3.10",
                {"idna/__init__.py": b"VALUE = 1\n"},
            )
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n'
                '[python]\nstdlib_exclude = ["extra.py"]\n',
                encoding="utf-8",
            )
            config = load_config(project)
            report = {
                "ok": True,
                "packages": [
                    {
                        "name": "idna",
                        "version": "3.10",
                        "kind": "pure",
                        "downloads": [
                            {
                                "filename": wheel.name,
                                "path": str(wheel),
                                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ],
            }
            assets = root / "assets"
            jni = root / "jni"
            info = prepare_runtime_payload(
                config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=assets,
                jni_dir=jni,
                cache_dir=root / "cache",
            )
            self.assertTrue(info.payload_id.startswith("cp314-arm64-v8a-"))
            manifest = json.loads((assets / "droidpy" / "manifest.json").read_text())
            self.assertEqual(manifest["format"], 2)
            self.assertEqual(manifest["payloads"][0]["abi"], "arm64-v8a")
            self.assertEqual(manifest["payloads"][0]["wheel_files"], "zip")
            self.assertEqual(len(manifest["payloads"][0]["wheels"]), 2)  # app + idna
            from droidpy import __version__
            self.assertEqual(manifest["payloads"][0]["droidpy_version"], __version__)
            self.assertTrue((assets / "droidpy" / info.payload_id / "stdlib.zip").is_file())
            self.assertTrue(
                (jni / "libdroidpy_ext__ssl.cpython-314-aarch64-linux-android.so").is_file()
            )
            self.assertFalse(
                (jni / "libdroidpy_ext__testcapi.cpython-314-aarch64-linux-android.so").exists()
            )
            for module_file in jni.iterdir():
                self.assertTrue(
                    module_file.name.startswith("lib") and module_file.name.endswith(".so"),
                    f"native module not extractable by Android: {module_file.name}",
                )
            with zipfile.ZipFile(assets / "droidpy" / info.payload_id / "stdlib.zip") as archive:
                names = set(archive.namelist())
            self.assertIn("os.py", names)
            self.assertIn("droidpy_loader.py", names)
            self.assertIn("_droidpy_runtime.py", names)
            self.assertNotIn("extra.py", names)
            self.assertNotIn("test/test_bad.py", names)

    def test_stdlib_exclude_trims_opt_in_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "prefix"
            stdlib = prefix / "lib" / "python3.14"
            (stdlib / "xmlrpc").mkdir(parents=True)
            (stdlib / "unittest").mkdir()
            (stdlib / "os.py").write_text("", encoding="utf-8")
            (stdlib / "pydoc.py").write_text("", encoding="utf-8")
            (stdlib / "xmlrpc" / "__init__.py").write_text("", encoding="utf-8")
            (stdlib / "unittest" / "__init__.py").write_text("", encoding="utf-8")
            output = root / "stdlib.zip"
            count, size = build_stdlib_zip(
                prefix,
                "3.14",
                output,
                exclude=("xmlrpc", "pydoc.py"),
            )
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
            self.assertIn("os.py", names)
            self.assertIn("unittest/__init__.py", names)
            self.assertIn("droidpy_loader.py", names)
            self.assertNotIn("pydoc.py", names)
            self.assertNotIn("xmlrpc/__init__.py", names)
            self.assertGreater(count, 0)
            self.assertGreater(size, 0)

    def test_payload_wheel_files_mode_and_shared_feature_zip(self):
        def make_prefix(base: Path) -> Path:
            prefix = base / "prefix"
            (prefix / "include" / "python3.14").mkdir(parents=True)
            (prefix / "include" / "python3.14" / "Python.h").write_text("", encoding="utf-8")
            stdlib = prefix / "lib" / "python3.14"
            (stdlib / "lib-dynload").mkdir(parents=True)
            (stdlib / "os.py").write_text("", encoding="utf-8")
            suffix = ".cpython-314-aarch64-linux-android.so"
            (stdlib / "lib-dynload" / f"_ssl{suffix}").write_bytes(b"ssl")
            for name in (
                "libpython3.14.so",
                "libpython3.so",
                "libssl_python.so",
                "libcrypto_python.so",
                "libsqlite3_python.so",
            ):
                (prefix / "lib" / name).write_bytes(b"lib")
            return prefix

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = make_prefix(root)
            project = root / "project"
            (project / "src" / "demo").mkdir(parents=True)
            (project / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n'
                '[python]\nwheel_files = "extract"\n',
                encoding="utf-8",
            )
            extract_config = load_config(project)
            idna = _pure_wheel(
                root / "idna-3.10-py3-none-any.whl",
                "idna",
                "3.10",
                {"idna/__init__.py": b"VALUE = 1\n", "idna/data.txt": b"data"},
            )
            report = {
                "ok": True,
                "packages": [
                    {
                        "name": "idna",
                        "version": "3.10",
                        "kind": "pure",
                        "downloads": [
                            {
                                "filename": idna.name,
                                "path": str(idna),
                                "sha256": hashlib.sha256(idna.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ],
            }
            # Build the same project with the default zip mode for comparison.
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n',
                encoding="utf-8",
            )
            zip_config = load_config(project)
            zip_assets = root / "zip-assets"
            zip_info = prepare_runtime_payload(
                zip_config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=zip_assets,
                jni_dir=root / "zip-jni",
                cache_dir=root / "cache",
            )
            extract_assets = root / "extract-assets"
            extract_info = prepare_runtime_payload(
                extract_config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=extract_assets,
                jni_dir=root / "extract-jni",
                cache_dir=root / "cache",
            )
            self.assertEqual(zip_info.wheel_files, "zip")
            self.assertEqual(extract_info.wheel_files, "extract")
            self.assertNotEqual(zip_info.payload_id, extract_info.payload_id)
            for assets, info, expected in (
                (zip_assets, zip_info, "zip"),
                (extract_assets, extract_info, "extract"),
            ):
                manifest = json.loads((assets / "droidpy" / "manifest.json").read_text())
                self.assertEqual(manifest["payloads"][0]["wheel_files"], expected)

            feature_assets = root / "feature-assets"
            feature_info = prepare_runtime_payload(
                extract_config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=feature_assets,
                jni_dir=root / "feature-jni",
                cache_dir=root / "cache",
                shared_feature=True,
            )
            feature_zip = feature_assets / feature_info.feature_asset
            with zipfile.ZipFile(feature_zip) as archive:
                names = set(archive.namelist())
            self.assertIn("idna/__init__.py", names)
            self.assertIn("idna/data.txt", names)
            self.assertIn("demo/__init__.py", names)

    def test_loader_finder_maps_lib_prefixed_native_modules(self):
        from droidpy.runtime.droidpy_loader import DroidpyNativeFinder

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "libdroidpy_ext_math.cpython-314-aarch64-linux-android.so").write_bytes(b"x")
            (root / "libdroidpy_ext_PIL._imaging.cpython-314-aarch64-linux-android.so").write_bytes(b"x")
            (root / "libdroidpy_ext__rust.abi3.so").write_bytes(b"x")
            (root / "libdroidpy_dep_demo__libcustom.so").write_bytes(b"x")
            (root / "libpython3.14.so").write_bytes(b"x")
            finder = DroidpyNativeFinder(str(root))
            self.assertEqual(finder.suffix, ".cpython-314-aarch64-linux-android.so")
            spec = finder.find_spec("math")
            self.assertIsNotNone(spec)
            self.assertTrue(spec.origin.endswith("libdroidpy_ext_math.cpython-314-aarch64-linux-android.so"))
            self.assertIsNotNone(finder.find_spec("PIL._imaging"))
            self.assertIsNotNone(finder.find_spec("_rust"))
            self.assertIsNone(finder.find_spec("libpython3.14"))
            self.assertIsNone(finder.find_spec("missing"))
            self.assertEqual(
                [name for name, _path in finder.dependencies], ["libcustom.so"]
            )

    def test_loader_finder_rejects_shared_library_collisions(self):
        from droidpy.runtime.droidpy_loader import DroidpyNativeFinder

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "libdroidpy_dep_core_a__libcustom.so").write_bytes(b"a")
            (root / "libdroidpy_dep_core_b__libcustom.so").write_bytes(b"b")
            with self.assertRaises(RuntimeError) as error:
                DroidpyNativeFinder(str(root))
            message = str(error.exception)
            self.assertIn("libcustom.so", message)
            self.assertIn("core_a", message)
            self.assertIn("core_b", message)

    def test_shared_feature_packages_extra_shared_libraries(self):
        from droidpy.payload import native_library_namespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "prefix"
            (prefix / "include" / "python3.14").mkdir(parents=True)
            (prefix / "include" / "python3.14" / "Python.h").write_text("", encoding="utf-8")
            stdlib = prefix / "lib" / "python3.14"
            (stdlib / "lib-dynload").mkdir(parents=True)
            (stdlib / "os.py").write_text("", encoding="utf-8")
            suffix = ".cpython-314-aarch64-linux-android.so"
            (stdlib / "lib-dynload" / f"_ssl{suffix}").write_bytes(b"ssl")
            for name in (
                "libpython3.14.so",
                "libpython3.so",
                "libssl_python.so",
                "libcrypto_python.so",
                "libsqlite3_python.so",
            ):
                (prefix / "lib" / name).write_bytes(b"lib")
            project = root / "project"
            (project / "src" / "demo").mkdir(parents=True)
            (project / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n',
                encoding="utf-8",
            )
            config = load_config(project)
            wheel = root / "nativepkg-1.0-cp314-cp314-android_24_arm64_v8a.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("nativepkg/__init__.py", b"VALUE = 1\n")
                archive.writestr(f"nativepkg/_ext{suffix}", b"extension")
                archive.writestr("nativepkg.libs/libcustom.so", b"shared")
                archive.writestr(
                    "nativepkg-1.0.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: nativepkg\nVersion: 1.0\nLicense: MIT\n",
                )
            report = {
                "ok": True,
                "packages": [
                    {
                        "name": "nativepkg",
                        "version": "1.0",
                        "kind": "native",
                        "downloads": [
                            {
                                "filename": wheel.name,
                                "path": str(wheel),
                                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ],
            }
            assets = root / "assets"
            jni = root / "jni"
            info = prepare_runtime_payload(
                config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=assets,
                jni_dir=jni,
                cache_dir=root / "cache",
                shared_feature=True,
            )
            namespace = native_library_namespace("demo")
            self.assertTrue((jni / f"libdroidpy_ext_nativepkg._ext{suffix}").is_file())
            self.assertTrue(
                (jni / f"libdroidpy_dep_{namespace}__libcustom.so").is_file()
            )
            self.assertEqual(
                info.native_libraries,
                [{"name": "libcustom.so", "file": f"libdroidpy_dep_{namespace}__libcustom.so"}],
            )
            with zipfile.ZipFile(assets / info.feature_asset) as archive:
                names = set(archive.namelist())
            self.assertIn("nativepkg/__init__.py", names)
            self.assertNotIn(f"nativepkg/_ext{suffix}", names)
            self.assertNotIn("nativepkg.libs/libcustom.so", names)

    def test_full_payload_wheel_asset_omits_native_libraries(self):
        from droidpy.payload import native_library_namespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "prefix"
            (prefix / "include" / "python3.14").mkdir(parents=True)
            (prefix / "include" / "python3.14" / "Python.h").write_text("", encoding="utf-8")
            stdlib = prefix / "lib" / "python3.14"
            (stdlib / "lib-dynload").mkdir(parents=True)
            (stdlib / "os.py").write_text("", encoding="utf-8")
            suffix = ".cpython-314-aarch64-linux-android.so"
            (stdlib / "lib-dynload" / f"_ssl{suffix}").write_bytes(b"ssl")
            for name in (
                "libpython3.14.so",
                "libpython3.so",
                "libssl_python.so",
                "libcrypto_python.so",
                "libsqlite3_python.so",
            ):
                (prefix / "lib" / name).write_bytes(b"lib")
            project = root / "project"
            (project / "src" / "demo").mkdir(parents=True)
            (project / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n',
                encoding="utf-8",
            )
            config = load_config(project)
            wheel = root / "nativepkg-1.0-cp314-cp314-android_24_arm64_v8a.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("nativepkg/__init__.py", b"VALUE = 1\n")
                archive.writestr(f"nativepkg/_ext{suffix}", b"extension")
                archive.writestr("nativepkg.libs/libcustom.so", b"shared")
                archive.writestr(
                    "nativepkg-1.0.dist-info/METADATA",
                    "Metadata-Version: 2.1\nName: nativepkg\nVersion: 1.0\nLicense: MIT\n",
                )
            report = {
                "ok": True,
                "packages": [
                    {
                        "name": "nativepkg",
                        "version": "1.0",
                        "kind": "native",
                        "downloads": [
                            {
                                "filename": wheel.name,
                                "path": str(wheel),
                                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ],
            }
            assets = root / "assets"
            jni = root / "jni"
            info = prepare_runtime_payload(
                config,
                abi="arm64-v8a",
                python_version="3.14",
                prefix=prefix,
                report=report,
                assets_dir=assets,
                jni_dir=jni,
                cache_dir=root / "cache",
            )
            namespace = native_library_namespace("demo")
            self.assertTrue((jni / f"libdroidpy_ext_nativepkg._ext{suffix}").is_file())
            self.assertTrue(
                (jni / f"libdroidpy_dep_{namespace}__libcustom.so").is_file()
            )
            wheel_asset = assets / "droidpy" / info.payload_id / "wheels" / wheel.name
            with zipfile.ZipFile(wheel_asset) as archive:
                names = set(archive.namelist())
            self.assertIn("nativepkg/__init__.py", names)
            self.assertIn("nativepkg-1.0.dist-info/METADATA", names)
            self.assertNotIn(f"nativepkg/_ext{suffix}", names)
            self.assertNotIn("nativepkg.libs/libcustom.so", names)

    def test_shared_library_duplicate_across_wheels_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "prefix"
            (prefix / "include" / "python3.14").mkdir(parents=True)
            (prefix / "include" / "python3.14" / "Python.h").write_text("", encoding="utf-8")
            stdlib = prefix / "lib" / "python3.14"
            (stdlib / "lib-dynload").mkdir(parents=True)
            (stdlib / "os.py").write_text("", encoding="utf-8")
            suffix = ".cpython-314-aarch64-linux-android.so"
            (stdlib / "lib-dynload" / f"_ssl{suffix}").write_bytes(b"ssl")
            for name in (
                "libpython3.14.so",
                "libpython3.so",
                "libssl_python.so",
                "libcrypto_python.so",
                "libsqlite3_python.so",
            ):
                (prefix / "lib" / name).write_bytes(b"lib")
            project = root / "project"
            (project / "src" / "demo").mkdir(parents=True)
            (project / "src" / "demo" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.0'\n",
                encoding="utf-8",
            )
            (project / "droidpy.toml").write_text(
                '[package]\nname = "demo"\nversion = "1.0"\nmodule = "demo"\n',
                encoding="utf-8",
            )
            config = load_config(project)
            packages = []
            for package, data in (("first", b"one"), ("second", b"two")):
                wheel = root / f"{package}-1.0-cp314-cp314-android_24_arm64_v8a.whl"
                with zipfile.ZipFile(wheel, "w") as archive:
                    archive.writestr(f"{package}/__init__.py", b"X = 1\n")
                    archive.writestr(f"{package}/_ext{suffix}", b"extension")
                    archive.writestr("shared.libs/libsame.so", data)
                    archive.writestr(
                        f"{package}-1.0.dist-info/METADATA",
                        f"Metadata-Version: 2.1\nName: {package}\nVersion: 1.0\nLicense: MIT\n",
                    )
                packages.append(
                    {
                        "name": package,
                        "version": "1.0",
                        "kind": "native",
                        "downloads": [
                            {
                                "filename": wheel.name,
                                "path": str(wheel),
                                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                )
            with self.assertRaises(PayloadError) as error:
                prepare_runtime_payload(
                    config,
                    abi="arm64-v8a",
                    python_version="3.14",
                    prefix=prefix,
                    report={"ok": True, "packages": packages},
                    assets_dir=root / "assets",
                    jni_dir=root / "jni",
                    cache_dir=root / "cache",
                    shared_feature=True,
                )
            self.assertIn("libsame.so", str(error.exception))

    def test_forbidden_license_rejected(self):
        with self.assertRaises(PayloadError):
            _reject_forbidden_license(
                "bad", "GPL-3.0-only", ()
            )
        with self.assertRaises(PayloadError):
            _reject_forbidden_license(
                "bad", "", ("License :: OSI Approved :: GNU Affero General Public License v3",)
            )
        _reject_forbidden_license("ok", "MIT", ("License :: OSI Approved :: MIT License",))
        _reject_forbidden_license("ok", "LGPL-2.1-only", ())


if __name__ == "__main__":
    unittest.main()
