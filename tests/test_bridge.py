from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.config import load_config  # noqa: E402
from droidpy.templates import (  # noqa: E402
    groovy_str,
    render_root_build_gradle,
    render_bridge_java,
    render_cmake_lists,
    render_module_build_gradle,
    render_settings_gradle,
)

EXAMPLE = ROOT / "examples" / "hello_core"


class BridgeTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(EXAMPLE)

    def test_bridge_java_contains_expected_api(self) -> None:
        source = render_bridge_java(self.config)
        self.assertIn("package io.github.intersetwq.droidpy.hellocore;", source)
        self.assertIn("public final class HelloCore {", source)
        self.assertIn("public static synchronized int start(Context context, String dataDir, String token)", source)
        self.assertIn('DroidpyBridge.module("hello_core")', source)
        self.assertIn('callAttr("start", dataDir, token).toLong()', source)
        self.assertIn("public static synchronized void stop()", source)
        self.assertIn('callAttr("stop")', source)
        self.assertIn("public static synchronized String version()", source)
        self.assertIn("DroidpyBridge.initialize(context.getApplicationContext())", source)
        self.assertIn("DroidpyScope.open()", source)
        self.assertNotIn("com.chaquo", source)
        self.assertEqual(source.count("import io.github.intersetwq.droidpy.runtime.DroidpyBridge;"), 1)

    def test_shared_bridge_uses_runtime_host(self) -> None:
        info = {
            "core_id": "hello_core",
            "asset_path": "droidpy/cores/hello_core.imy",
            "runtime_aar": "/tmp/runtime.aar",
            "runtime_version": "0.1.0",
            "classifier": "cp314-arm64-v8a",
        }
        source = render_bridge_java(self.config, shared_runtime=info)
        self.assertIn("DroidpyRuntimeHost.ensureCore", source)
        self.assertNotIn("DroidpyBridge.initialize", source)

    def test_optional_service_methods_are_omitted(self) -> None:
        service = replace(self.config.service, stop=None, version=None)
        config = replace(self.config, service=service)
        source = render_bridge_java(config)
        self.assertIn("int start(", source)
        self.assertNotIn("void stop()", source)
        self.assertNotIn("String version()", source)

    def test_module_gradle_wiring(self) -> None:
        gradle = render_module_build_gradle(
            self.config,
            {"arm64-v8a": "/prefix/arm", "x86_64": "/prefix/x64"},
            ndk_version="28.2.13676358",
        )
        self.assertIn("id 'com.android.library'", gradle)
        self.assertNotIn("com.chaquo", gradle)
        self.assertIn("namespace 'io.github.intersetwq.droidpy.hellocore'", gradle)
        self.assertIn("compileSdk 36", gradle)
        self.assertIn("minSdk 24", gradle)
        self.assertIn("abiFilters 'arm64-v8a', 'x86_64'", gradle)
        self.assertIn("ndkVersion '28.2.13676358'", gradle)
        self.assertIn("path 'CMakeLists.txt'", gradle)
        self.assertIn("version '3.22.1'", gradle)
        self.assertNotIn("pip {", gradle)

    def test_kotlin_bindings_use_agp_builtin_kotlin(self) -> None:
        gradle = render_module_build_gradle(
            self.config,
            {"arm64-v8a": "/prefix/arm", "x86_64": "/prefix/x64"},
            kotlin=True,
        )
        self.assertIn("id 'com.android.library'", gradle)
        self.assertNotIn("org.jetbrains.kotlin", gradle)
        self.assertNotIn("com.chaquo", gradle)

    def test_feature_gradle_uses_compile_only_runtime(self) -> None:
        info = {
            "core_id": "hello_core",
            "asset_path": "droidpy/cores/hello_core.imy",
            "runtime_aar": "/tmp/runtime.aar",
            "runtime_version": "0.1.0",
            "classifier": "cp314-arm64-v8a",
        }
        gradle = render_module_build_gradle(
            self.config,
            None,
            include_runtime=False,
            shared_runtime=info,
        )
        self.assertIn("compileOnly files('/tmp/runtime.aar')", gradle)
        self.assertNotIn("CMakeLists.txt", gradle)
        self.assertNotIn("externalNativeBuild", gradle)

    def test_cmake_lists_per_abi_prefix(self) -> None:
        cmake = render_cmake_lists(
            {"arm64-v8a": "/prefix/arm", "x86_64": "/prefix/x64"}, "3.14"
        )
        self.assertIn('ANDROID_ABI STREQUAL "arm64-v8a"', cmake)
        self.assertIn('ANDROID_ABI STREQUAL "x86_64"', cmake)
        self.assertIn('set(DROIDPY_PYTHON_PREFIX "/prefix/arm")', cmake)
        self.assertIn('include/python3.14', cmake)
        self.assertIn('libpython3.14.so', cmake)
        self.assertIn("max-page-size=16384", cmake)

    def test_groovy_escaping(self) -> None:
        self.assertEqual(groovy_str("a'b\\c"), "'a\\'b\\\\c'")

    def test_root_build_gradle_kotlin_stays_single_plugin(self) -> None:
        gradle = render_root_build_gradle(kotlin=True)
        self.assertIn("com.android.library", gradle)
        self.assertNotIn("org.jetbrains.kotlin", gradle)

    def test_settings_include_module(self) -> None:
        settings = render_settings_gradle()
        self.assertIn("include ':droidpy-core'", settings)
        self.assertIn("google()", settings)
        self.assertIn("mavenCentral()", settings)


if __name__ == "__main__":
    unittest.main()
