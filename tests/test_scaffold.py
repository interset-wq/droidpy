from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.bindings import generate_bindings  # noqa: E402
from droidpy.cli import main  # noqa: E402
from droidpy.config import ConfigError, load_config  # noqa: E402
from droidpy.scaffold import scaffold_project  # noqa: E402


class ScaffoldTests(unittest.TestCase):
    def test_compose_scaffold_generates_loadable_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = scaffold_project("hello-demo", Path(tmp) / "hello-demo")
            self.assertTrue((root / "droidpy.toml").is_file())
            self.assertTrue((root / "src" / "hello_demo" / "__init__.py").is_file())
            self.assertTrue((root / "src" / "hello_demo" / "api.py").is_file())
            self.assertTrue((root / "src" / "hello_demo" / "service.py").is_file())
            self.assertTrue((root / "gradlew").is_file())
            self.assertTrue((root / "gradle" / "wrapper" / "gradle-wrapper.jar").is_file())
            self.assertTrue((root / "app" / "build.gradle.kts").is_file())
            self.assertTrue(
                (
                    root
                    / "app"
                    / "src"
                    / "main"
                    / "java"
                    / "com"
                    / "example"
                    / "hello_demo"
                    / "app"
                    / "MainActivity.kt"
                ).is_file()
            )
            script = root / "scripts" / "build-android.sh"
            self.assertTrue(script.is_file())
            self.assertTrue(script.stat().st_mode & 0o111)
            manifest = (root / "app" / "src" / "main" / "AndroidManifest.xml").read_text()
            self.assertIn("MainActivity", manifest)
            gradle = (root / "app" / "build.gradle.kts").read_text()
            self.assertIn("useLegacyPackaging = true", gradle)
            self.assertIn("hello-demo-0.1.0-android.aar", gradle)
            self.assertIn("import java.util.Properties", gradle)
            self.assertIn("DROIDPY_RELEASE_KEYSTORE", gradle)
            self.assertIn('rootProject.file("keystore.properties")', gradle)
            self.assertIn('signingConfigs.getByName("release")', gradle)
            self.assertIn('signingConfigs.getByName("debug")', gradle)
            build_script = (root / "scripts" / "build-android.sh").read_text()
            self.assertIn("droidpy checksums", build_script)
            self.assertIn("SHA256SUMS", build_script)
            activity = (
                root
                / "app"
                / "src"
                / "main"
                / "java"
                / "com"
                / "example"
                / "hello_demo"
                / "app"
                / "MainActivity.kt"
            ).read_text()
            self.assertIn("HelloDemoClient.initialize", activity)
            self.assertIn("greetAwait(name)", activity)
            self.assertIn("HelloDemoCore.diagnostics()", activity)
            self.assertIn("DroidpyDebug.format", activity)
            self.assertIn("DroidpyDiagnostics", activity)

            config = load_config(root)
            self.assertEqual(config.name, "hello-demo")
            self.assertEqual(config.module, "hello_demo")
            self.assertEqual(config.android.namespace, "com.example.hello_demo")
            app_gradle = (root / "app" / "build.gradle.kts").read_text()
            self.assertIn('namespace = "com.example.hello_demo.app"', app_gradle)
            self.assertEqual(config.android.java_class, "HelloDemoCore")
            self.assertEqual(config.bind.language, "kotlin")
            self.assertEqual(
                config.bind.exports,
                ("hello_demo.api.greet", "hello_demo.api.version"),
            )
            bindings = generate_bindings(config)
            self.assertIn("HelloDemoClient.kt", bindings)
            self.assertIn("DroidpyException.kt", bindings)
            self.assertIn("fun greetAwait(", bindings["HelloDemoClient.kt"])

            for path in root.rglob("*"):
                if path.is_file() and path.suffix in {".py", ".toml", ".kt", ".kts", ".md", ".sh", ".xml", ".properties"}:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                    self.assertFalse(
                        any("\u4e00" <= ch <= "\u9fff" for ch in text),
                        f"non-ASCII CJK text in {path}",
                    )

    def test_generated_core_greet_and_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = scaffold_project("core-demo", Path(tmp) / "core-demo")
            sys.path.insert(0, str(root / "src"))
            try:
                import core_demo  # noqa: PLC0415
                import core_demo.api  # noqa: PLC0415

                self.assertEqual(core_demo.api.greet("Android"), "Hello, Android!")
                with self.assertRaises(ValueError):
                    core_demo.api.greet("  ")
                self.assertEqual(core_demo.version(), "0.1.0")
                port = core_demo.start(tmp, "secret")
                self.assertGreater(port, 0)
                core_demo.stop()
            finally:
                sys.path.remove(str(root / "src"))
                for name in [key for key in sys.modules if key == "core_demo" or key.startswith("core_demo.")]:
                    del sys.modules[name]

    def test_scaffold_rejects_bad_inputs_and_nonempty_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "exists"
            target.mkdir()
            (target / "file.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ConfigError):
                scaffold_project("demo", target)
            with self.assertRaises(ConfigError):
                scaffold_project("demo", Path(tmp) / "x", template="unknown")
            with self.assertRaises(ConfigError):
                scaffold_project("demo", Path(tmp) / "y", namespace="Bad")
            with self.assertRaises(ConfigError):
                scaffold_project("../escape", Path(tmp) / "z")

    def test_cli_new_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cli-app"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["new", "cli-app", "--template", "compose", "--output", str(target)])
            self.assertEqual(code, 0)
            self.assertTrue((target / "droidpy.toml").is_file())
            self.assertIn("Next steps", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
