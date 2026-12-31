from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.config import (  # noqa: E402
    ConfigError,
    load_config,
    pascal_case,
    parse_abis,
)

EXAMPLE = ROOT / "examples" / "hello_core"


class ConfigTests(unittest.TestCase):
    def test_example_config_loads(self) -> None:
        config = load_config(EXAMPLE)
        self.assertEqual(config.name, "hello_core")
        self.assertEqual(config.version, "0.1.0")
        self.assertEqual(config.module, "hello_core")
        self.assertEqual(config.android.abis, ("arm64-v8a", "x86_64"))
        self.assertEqual(config.android.java_class, "HelloCore")
        self.assertEqual(config.android.namespace, "io.github.intersetwq.droidpy.hellocore")
        self.assertEqual(config.android.python_version, "3.14")
        self.assertEqual(config.class_file, "io/github/intersetwq/droidpy/hellocore/HelloCore.class")
        self.assertEqual(config.bind_client_class, "HelloClient")
        self.assertEqual(
            config.bind.exports,
            (
                "hello_core.api.greet",
                "hello_core.api.echo_bytes",
                "hello_core.api.fail_demo",
            ),
        )

    def test_defaults_and_class_derivation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "demo_app").mkdir(parents=True)
            (root / "src" / "demo_app" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1.2.3'\n",
                encoding="utf-8",
            )
            (root / "droidpy.toml").write_text(
                '[package]\nname = "demo-app"\nversion = "1.2.3"\nmodule = "demo_app"\n',
                encoding="utf-8",
            )
            config = load_config(root)
            self.assertEqual(config.android.namespace, "io.droidpy.demoapp")
            self.assertEqual(config.android.java_class, "DemoApp")
            self.assertEqual(config.android.abis, ("arm64-v8a", "x86_64"))
            self.assertEqual(config.service.start, "start")
            self.assertEqual(config.service.stop, "stop")
            self.assertEqual(config.requirements, ())

    def test_runtime_is_droidpy_by_default_and_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "demo_app").mkdir(parents=True)
            (root / "src" / "demo_app" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            base = '[package]\nname = "demo"\nversion = "1"\nmodule = "demo_app"\n'
            (root / "droidpy.toml").write_text(base, encoding="utf-8")
            self.assertEqual(load_config(root).android.runtime, "droidpy")
            (root / "droidpy.toml").write_text(
                base + '[android]\nruntime = "droidpy"\n', encoding="utf-8"
            )
            self.assertEqual(load_config(root).android.runtime, "droidpy")
            (root / "droidpy.toml").write_text(
                base + '[android]\nruntime = "legacy"\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("runtime", str(ctx.exception))

    def test_missing_module_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "droidpy.toml").write_text(
                '[package]\nname = "x"\nversion = "1"\nmodule = "missing"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(root)

    def test_missing_service_function_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "droidpy.toml").write_text(
                '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("start", str(ctx.exception))

    def test_unsupported_abi_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            (root / "droidpy.toml").write_text(
                '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
                '[android]\nabis = ["armeabi-v7a"]\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("armeabi-v7a", str(ctx.exception))

    def test_local_wheel_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            (root / "wheels").mkdir()
            wheel = root / "wheels" / "demo-1.0-py3-none-any.whl"
            wheel.write_bytes(b"")
            (root / "droidpy.toml").write_text(
                '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
                '[python]\nrequirements = ["wheels/demo-1.0-py3-none-any.whl", "idna==3.10"]\n',
                encoding="utf-8",
            )
            config = load_config(root)
            self.assertEqual(config.local_wheels, (wheel.resolve(),))
            self.assertEqual(config.index_requirements, ("idna==3.10",))

            wheel.unlink()
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("local wheel not found", str(ctx.exception))

    def test_wheelhouse_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            (root / "wheels").mkdir()
            (root / "droidpy.toml").write_text(
                '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
                '[python]\nwheelhouse = "wheels"\nrequirements = ["idna==3.10"]\n',
                encoding="utf-8",
            )
            config = load_config(root)
            self.assertEqual(config.wheelhouse_dir, (root / "wheels").resolve())
            self.assertEqual(config.requirements, ("idna==3.10",))

            (root / "droidpy.toml").write_text(
                '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
                '[python]\nwheelhouse = "missing-wheels"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("wheelhouse directory not found", str(ctx.exception))


    def test_wheel_files_mode_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            base = '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
            (root / "droidpy.toml").write_text(base, encoding="utf-8")
            self.assertEqual(load_config(root).wheel_files, "zip")
            (root / "droidpy.toml").write_text(
                base + '[python]\nwheel_files = "extract"\n', encoding="utf-8"
            )
            self.assertEqual(load_config(root).wheel_files, "extract")
            (root / "droidpy.toml").write_text(
                base + '[python]\nwheel_files = "unpack"\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("wheel_files", str(ctx.exception))

    def test_stdlib_exclude_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            base = '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'
            (root / "droidpy.toml").write_text(base, encoding="utf-8")
            self.assertEqual(load_config(root).stdlib_exclude, ())
            (root / "droidpy.toml").write_text(
                base
                + '[python]\nstdlib_exclude = ["unittest", "xmlrpc/", "pydoc.py", "unittest"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                load_config(root).stdlib_exclude,
                ("unittest", "xmlrpc", "pydoc.py"),
            )
            for bad, needle in [
                ("stdlib_exclude = \"unittest\"", "list of relative"),
                ("stdlib_exclude = [\"\"]", "list of relative"),
                ("stdlib_exclude = [\"../escape\"]", "relative path"),
                ("stdlib_exclude = [\"/abs\"]", "relative path"),
                ("stdlib_exclude = [\"a\\\\b\"]", "relative path"),
                ("stdlib_exclude = [\"droidpy_loader.py\"]", "cannot remove"),
            ]:
                (root / "droidpy.toml").write_text(
                    base + "[python]\n" + bad + "\n", encoding="utf-8"
                )
                with self.assertRaises(ConfigError) as ctx:
                    load_config(root)
                self.assertIn(needle, str(ctx.exception))

    def test_bind_config_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text(
                "def start(data_dir, token):\n    return 1\n\n"
                "def stop():\n    pass\n\n"
                "def version():\n    return '1'\n",
                encoding="utf-8",
            )
            base = '[package]\nname = "pkg"\nversion = "1"\nmodule = "pkg"\n'

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["pkg.api.ping"]\n', encoding="utf-8"
            )
            config = load_config(root)
            self.assertEqual(config.bind.exports, ("pkg.api.ping",))
            self.assertEqual(config.bind_client_class, "PkgClient")
            self.assertEqual(config.bind.language, "java")

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["pkg.api.ping"]\nlanguage = "kotlin"\n',
                encoding="utf-8",
            )
            self.assertEqual(load_config(root).bind.language, "kotlin")
            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["pkg.api.ping"]\nlanguage = "both"\n',
                encoding="utf-8",
            )
            self.assertEqual(load_config(root).bind.language, "both")
            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["pkg.api.ping"]\nlanguage = "swift"\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("language must be", str(ctx.exception))

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["not-dotted"]\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("must be a dotted", str(ctx.exception))

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = ["pkg.api.ping", "pkg.api.ping"]\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("duplicate export", str(ctx.exception))

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = "pkg.api.ping"\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("must be a list", str(ctx.exception))

            (root / "droidpy.toml").write_text(
                base + '[bind]\nexports = []\nclient_class = "bad_name"\n', encoding="utf-8"
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            self.assertIn("client_class", str(ctx.exception))

    def test_parse_abis(self) -> None:
        self.assertEqual(parse_abis("arm64-v8a, x86_64"), ("arm64-v8a", "x86_64"))
        self.assertEqual(parse_abis("arm64-v8a,arm64-v8a"), ("arm64-v8a",))
        with self.assertRaises(ConfigError):
            parse_abis("mips")
        with self.assertRaises(ConfigError):
            parse_abis(" , ")

    def test_pascal_case(self) -> None:
        self.assertEqual(pascal_case("hello_core"), "HelloCore")
        self.assertEqual(pascal_case("demo-app"), "DemoApp")
        self.assertEqual(pascal_case("x"), "X")


if __name__ == "__main__":
    unittest.main()
