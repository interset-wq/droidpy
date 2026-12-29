from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pymobile.config import load_config  # noqa: E402
from pymobile.templates import (  # noqa: E402
    groovy_str,
    render_bridge_java,
    render_module_build_gradle,
    render_settings_gradle,
)

EXAMPLE = ROOT / "examples" / "qilv_core"


class BridgeTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(EXAMPLE)

    def test_bridge_java_contains_expected_api(self) -> None:
        source = render_bridge_java(self.config)
        self.assertIn("package io.github.intersetwq.pymobile.qilvcore;", source)
        self.assertIn("public final class QilvCore {", source)
        self.assertIn("public static synchronized int start(Context context, String dataDir, String token)", source)
        self.assertIn('getModule("qilv_core")', source)
        self.assertIn('callAttr("start", dataDir, token).toInt()', source)
        self.assertIn("public static synchronized void stop()", source)
        self.assertIn('callAttr("stop")', source)
        self.assertIn("public static synchronized String version()", source)
        self.assertIn("Python.start(new AndroidPlatform(context.getApplicationContext()))", source)

    def test_optional_service_methods_are_omitted(self) -> None:
        service = replace(self.config.service, stop=None, version=None)
        config = replace(self.config, service=service)
        source = render_bridge_java(config)
        self.assertIn("int start(", source)
        self.assertNotIn("void stop()", source)
        self.assertNotIn("String version()", source)

    def test_module_gradle_wiring(self) -> None:
        gradle = render_module_build_gradle(self.config, "/opt/py 3.14/bin/python", None)
        self.assertIn("id 'com.android.library'", gradle)
        self.assertIn("id 'com.chaquo.python'", gradle)
        self.assertIn("namespace 'io.github.intersetwq.pymobile.qilvcore'", gradle)
        self.assertIn("compileSdk 36", gradle)
        self.assertIn("minSdk 24", gradle)
        self.assertIn("abiFilters 'arm64-v8a', 'x86_64'", gradle)
        self.assertIn("version '3.14'", gradle)
        self.assertIn("buildPython '/opt/py 3.14/bin/python'", gradle)
        self.assertNotIn("pip {", gradle)

    def test_module_gradle_pip_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "requirements.txt"
            req.write_text("idna==3.10\n", encoding="utf-8")
            wheel = Path(tmp) / "demo-1.0-py3-none-any.whl"
            wheel.write_bytes(b"")
            wheelhouse = Path(tmp) / "wheels"
            wheelhouse.mkdir()
            config = replace(
                self.config,
                requirements=("requests==2.32.3", str(wheel)),
                requirements_file="requirements.txt",
                wheelhouse=str(wheelhouse),
            )
            gradle = render_module_build_gradle(config, "/usr/bin/python3.14", req)
            self.assertIn("pip {", gradle)
            self.assertIn(f"options('--find-links', '{wheelhouse.resolve()}')", gradle)
            self.assertIn("install('requests==2.32.3')", gradle)
            self.assertIn(f"install('{wheel.resolve()}')", gradle)
            self.assertIn(f"install('-r', '{req}')", gradle)

    def test_groovy_escaping(self) -> None:
        self.assertEqual(groovy_str("a'b\\c"), "'a\\'b\\\\c'")

    def test_settings_include_module(self) -> None:
        settings = render_settings_gradle()
        self.assertIn("include ':pymobile-core'", settings)
        self.assertIn("google()", settings)
        self.assertIn("mavenCentral()", settings)


if __name__ == "__main__":
    unittest.main()
