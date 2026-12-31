from __future__ import annotations

import contextlib
import difflib
import io
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from droidpy.bindings import (  # noqa: E402
    PYTHON_RUNTIME_SOURCE,
    BindingError,
    camel_case,
    generate_bindings,
)
from droidpy.cli import main  # noqa: E402
from droidpy.config import load_config  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "bindings_demo"
GOLDEN = ROOT / "tests" / "golden" / "bindings_demo"
GOLDEN_KOTLIN = ROOT / "tests" / "golden" / "bindings_demo_kotlin"
HELLO = ROOT / "examples" / "hello_core"

SERVICE_STUB = """
def start(data_dir, token):
    return 1


def stop():
    return None


def version():
    return "0.1.0"
"""


class GoldenBindingsTests(unittest.TestCase):
    def test_golden_java_output(self) -> None:
        config = load_config(FIXTURE)
        generated = generate_bindings(config)
        expected_files = sorted(path.name for path in GOLDEN.glob("*.java"))
        self.assertEqual(sorted(generated), expected_files)
        for name in expected_files:
            expected = (GOLDEN / name).read_text(encoding="utf-8")
            if generated[name] != expected:
                diff = "\n".join(
                    difflib.unified_diff(
                        expected.splitlines(),
                        generated[name].splitlines(),
                        fromfile=f"golden/{name}",
                        tofile=f"generated/{name}",
                        lineterm="",
                    )
                )
                self.fail(f"{name} differs from golden output:\n{diff}")

    def test_golden_kotlin_output(self) -> None:
        base = load_config(FIXTURE)
        config = replace(base, bind=replace(base.bind, language="kotlin"))
        generated = generate_bindings(config)
        expected_files = sorted(path.name for path in GOLDEN_KOTLIN.glob("*.kt"))
        self.assertEqual(sorted(generated), expected_files)
        for name in expected_files:
            expected = (GOLDEN_KOTLIN / name).read_text(encoding="utf-8")
            if generated[name] != expected:
                diff = "\n".join(
                    difflib.unified_diff(
                        expected.splitlines(),
                        generated[name].splitlines(),
                        fromfile=f"golden/{name}",
                        tofile=f"generated/{name}",
                        lineterm="",
                    )
                )
                self.fail(f"{name} differs from Kotlin golden output:\n{diff}")
        client = generated["DemoClient.kt"]
        for fragment in (
            "object DemoClient",
            "@JvmStatic",
            "fun makeItem(",
            "suspend fun makeItemAwait(",
            "CompletableFuture<Item>",
            "DroidpyRuntime.profile(\"demo.api.make_item\") {",
            "DroidpyScope.open().use {",
            "DroidpyException.from(e, \"demo.api.make_item\")",
        ):
            self.assertIn(fragment, client)
        self.assertIn("DroidpyRuntime.profile(\"demo.api.Store.add\") {", generated["Store.kt"])
        self.assertIn("fun <T> profile(label: String, body: () -> T): T", generated["DroidpyRuntime.kt"])
        self.assertIn("DroidpyProfiler.measure(label, Supplier { body() })", generated["DroidpyRuntime.kt"])
        self.assertIn("data class Item(", generated["Item.kt"])
        self.assertIn("val labels: List<String> = emptyList()", generated["Item.kt"])
        self.assertIn("class Store : AutoCloseable", generated["Store.kt"])
        self.assertIn("suspend fun addAwait(", generated["Store.kt"])
        self.assertIn("val size: Long", generated["Store.kt"])
        self.assertIn("var label: String", generated["Store.kt"])
        self.assertIn("fun interface TickCallback", generated["TickCallback.kt"])
        self.assertIn("fun call(arg0: Long, arg1: String): Boolean", generated["TickCallback.kt"])
        exception = generated["DroidpyException.kt"]
        for fragment in (
            "class DroidpyException",
            "val pythonType: String",
            "val pythonMessage: String",
            "val pythonTraceback: String",
        ):
            self.assertIn(fragment, exception)

    def test_both_language_generates_java_and_kotlin_subpackage(self) -> None:
        base = load_config(FIXTURE)
        config = replace(base, bind=replace(base.bind, language="both"))
        generated = generate_bindings(config)
        self.assertIn("DemoClient.java", generated)
        self.assertIn("DemoClient.kt", generated)
        self.assertIn("package io.droidpy.demo.kt", generated["DemoClient.kt"])
        self.assertIn("package io.droidpy.demo.kt", generated["Item.kt"])
        self.assertIn("package io.droidpy.demo;", generated["DemoClient.java"])

    def test_hello_core_generates_typed_client(self) -> None:
        config = load_config(HELLO)
        generated = generate_bindings(config)
        self.assertIn("HelloClient.java", generated)
        client = generated["HelloClient.java"]
        for fragment in (
            "package io.github.intersetwq.droidpy.hellocore;",
            "public static void initialize(Context context)",
            "public static String greet(String name)",
            "public static CompletableFuture<String> greetAsync(String name)",
            "public static byte[] echoBytes(byte[] data)",
            "public static void failDemo(String kind)",
            "DroidpyRuntime.toPythonBytes(data)",
            "DroidpyRuntime.fromPythonBytes(result",
            "DroidpyRuntime.profile(\"hello_core.api.greet\", () -> {",
            "DroidpyRuntime.profile(\"hello_core.api.fail_demo\", () -> {",
            "throw DroidpyException.from(e, \"hello_core.api.greet\")",
            "throw DroidpyException.from(e, \"hello_core.api.fail_demo\")",
        ):
            self.assertIn(fragment, client)
        self.assertEqual(
            sorted(generated),
            ["DroidpyException.java", "DroidpyHandles.java", "DroidpyRuntime.java", "HelloClient.java"],
        )
        self.assertIn("public final class DroidpyException extends RuntimeException", generated["DroidpyException.java"])

    def test_droidpy_runtime_generation(self) -> None:
        config = load_config(FIXTURE)
        generated = generate_bindings(config)
        self.assertEqual(generated, generate_bindings(config, runtime="droidpy"))
        self.assertEqual(generated, generate_bindings(config, runtime="jni"))
        self.assertNotIn("com.chaquo", "\n".join(generated.values()))
        self.assertNotIn("com.chaquo", "\n".join(generate_bindings(config).values()))
        client = generated["DemoClient.java"]
        self.assertIn("import io.github.intersetwq.droidpy.runtime.DroidpyObject;", client)
        self.assertIn("import io.github.intersetwq.droidpy.runtime.DroidpyScope;", client)
        self.assertIn("try (DroidpyScope scope = DroidpyScope.open())", client)
        self.assertIn("DroidpyRuntime.persist(", client)
        self.assertIn("object.persist();", generated["DroidpyHandles.java"])
        runtime = generated["DroidpyRuntime.java"]
        self.assertIn("DroidpyBridge.initialize(application);", runtime)
        self.assertIn("DroidpyBridge.module(name).persist();", runtime)
        self.assertIn("DroidpyBridge.none().persist();", runtime)
        self.assertIn("import io.github.intersetwq.droidpy.runtime.DroidpyProfiler;", runtime)
        self.assertIn("static <T> T profile(String label, Supplier<T> body)", runtime)
        self.assertIn("DroidpyProfiler.measure(label, body);", runtime)
        self.assertIn("DroidpyRuntime.profile(\"demo.api.make_item\", () -> {", client)
        self.assertIn("DroidpyRuntime.profile(\"demo.api.Store.add\", () -> {", generated["Store.java"])
        self.assertIn(
            "import io.github.intersetwq.droidpy.runtime.PyException;",
            generated["DroidpyException.java"],
        )
        self.assertEqual(
            sorted(generated),
            sorted(generate_bindings(config)),
        )
        with self.assertRaises(ValueError):
            generate_bindings(config, runtime="unknown")

    def test_python_runtime_helper(self) -> None:
        for function in ("is_none", "none", "get_attr", "set_attr", "has_attr", "wrap_callback", "to_bytes"):
            self.assertIn(f"def {function}(", PYTHON_RUNTIME_SOURCE)
        self.assertIn("return bytes(value)", PYTHON_RUNTIME_SOURCE)

    def test_camel_case(self) -> None:
        self.assertEqual(camel_case("list_tracks"), "listTracks")
        self.assertEqual(camel_case("create"), "create")
        self.assertEqual(camel_case("parse_http_url"), "parseHttpUrl")


class BindingsValidationTests(unittest.TestCase):
    def _project(
        self,
        files: dict[str, str],
        exports: list[str],
        *,
        extra_bind: str = "",
        pkg: str = "pkg",
    ) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "src" / pkg).mkdir(parents=True)
        (root / "src" / pkg / "__init__.py").write_text(SERVICE_STUB, encoding="utf-8")
        for name, content in files.items():
            path = root / "src" / pkg / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(content), encoding="utf-8")
        exports_toml = ",\n".join(f'  "{item}"' for item in exports)
        bind_block = f"[bind]\nexports = [\n{exports_toml}\n]\n{extra_bind}\n"
        (root / "droidpy.toml").write_text(
            '[package]\nname = "pkg"\nversion = "0.1.0"\nmodule = "pkg"\n\n'
            + bind_block
            + '\n[android]\nnamespace = "io.droidpy.pkg"\njava_class = "PkgCore"\n'
            'abis = ["x86_64"]\npython_version = "3.14"\n',
            encoding="utf-8",
        )
        return root

    def _error(self, root: Path) -> BindingError:
        config = load_config(root)
        with self.assertRaises(BindingError) as ctx:
            generate_bindings(config)
        return ctx.exception

    def test_missing_parameter_annotation_reports_file_and_line(self) -> None:
        root = self._project(
            {"api.py": "def ping(value):\n    return None\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("src/pkg/api.py:1:", str(error))
        self.assertIn("missing type annotation for parameter 'value'", str(error))

    def test_missing_return_annotation(self) -> None:
        root = self._project(
            {"api.py": "def ping(value: int):\n    return value\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("src/pkg/api.py:1:", str(error))
        self.assertIn("missing return type annotation", str(error))

    def test_unsupported_collection_type(self) -> None:
        root = self._project(
            {"api.py": "def ping(value: set[int]) -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("src/pkg/api.py:1:", str(error))
        self.assertIn("set[...]", str(error))

    def test_any_is_rejected(self) -> None:
        root = self._project(
            {"api.py": "from typing import Any\n\ndef ping(value: Any) -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("'Any'", str(error))

    def test_varargs_are_rejected(self) -> None:
        root = self._project(
            {"api.py": "def ping(*values: int) -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("src/pkg/api.py:1:", str(error))
        self.assertIn("*args and **kwargs", str(error))

    def test_keyword_only_parameter_is_rejected(self) -> None:
        root = self._project(
            {"api.py": "def ping(*, value: int) -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("src/pkg/api.py:1:", str(error))
        self.assertIn("keyword-only", str(error))

    def test_decorated_function_is_rejected(self) -> None:
        root = self._project(
            {"api.py": "@staticmethod\ndef ping() -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("decorated functions are not supported", str(error))

    def test_callback_inside_list_is_rejected(self) -> None:
        root = self._project(
            {
                "api.py": "from typing import Callable\n\ndef ping(values: list[Callable[[int], None]]) -> None:\n    pass\n"
            },
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("callbacks are only supported as top-level parameters or return values", str(error))

    def test_unknown_class_type(self) -> None:
        root = self._project(
            {"api.py": "def ping(value: Missing) -> None:\n    pass\n"},
            ["pkg.api.ping"],
        )
        error = self._error(root)
        self.assertIn("unknown type 'Missing'", str(error))

    def test_missing_export_symbol(self) -> None:
        root = self._project({"api.py": "def ping() -> None:\n    pass\n"}, ["pkg.api.missing"])
        error = self._error(root)
        self.assertIn("'missing' is not a top-level function or class", str(error))

    def test_missing_export_module(self) -> None:
        root = self._project({"api.py": "def ping() -> None:\n    pass\n"}, ["pkg.missing.ping"])
        error = self._error(root)
        self.assertIn("module 'pkg.missing' not found", str(error))

    def test_dataclass_field_call_is_rejected(self) -> None:
        root = self._project(
            {
                "models.py": (
                    "from dataclasses import dataclass, field\n\n"
                    "@dataclass\nclass Item:\n    value: int = field(default=1)\n"
                ),
                "api.py": "from .models import Item\n\ndef get() -> Item:\n    return Item()\n",
            },
            ["pkg.api.get"],
        )
        error = self._error(root)
        self.assertIn("dataclass field() declarations are not supported", str(error))

    def test_enum_method_is_rejected(self) -> None:
        root = self._project(
            {
                "models.py": (
                    "from enum import Enum\n\n"
                    "class Mode(Enum):\n    A = 'a'\n\n    def label(self) -> str:\n        return self.value\n"
                ),
                "api.py": "from .models import Mode\n\ndef get() -> Mode:\n    return Mode.A\n",
            },
            ["pkg.api.get"],
        )
        error = self._error(root)
        self.assertIn("methods on bound enums are not supported", str(error))

    def test_class_inheritance_is_rejected(self) -> None:
        root = self._project(
            {
                "api.py": (
                    "class Base:\n    pass\n\n"
                    "class Store(Base):\n    def __init__(self) -> None:\n        pass\n"
                )
            },
            ["pkg.api.Store"],
        )
        error = self._error(root)
        self.assertIn("class inheritance is not supported", str(error))

    def test_class_keyword_only_parameter_is_rejected(self) -> None:
        root = self._project(
            {
                "api.py": (
                    "class Store:\n"
                    "    def __init__(self, *, root: str) -> None:\n        pass\n"
                )
            },
            ["pkg.api.Store"],
        )
        error = self._error(root)
        self.assertIn("keyword-only", str(error))

    def test_property_setter_type_mismatch(self) -> None:
        root = self._project(
            {
                "api.py": (
                    "class Store:\n"
                    "    def __init__(self) -> None:\n        pass\n\n"
                    "    @property\n    def label(self) -> str:\n        return 'x'\n\n"
                    "    @label.setter\n    def label(self, value: int) -> None:\n        pass\n"
                )
            },
            ["pkg.api.Store"],
        )
        error = self._error(root)
        self.assertIn("does not match its getter", str(error))

    def test_client_method_collision(self) -> None:
        root = self._project(
            {"api.py": "def initialize() -> None:\n    pass\n"},
            ["pkg.api.initialize"],
        )
        error = self._error(root)
        self.assertIn("collides with a client method", str(error))

    def test_generated_class_name_collision(self) -> None:
        root = self._project(
            {
                "models.py": (
                    "from dataclasses import dataclass\n\n@dataclass\nclass PkgCoreClient:\n    value: int\n"
                ),
                "api.py": "from .models import PkgCoreClient\n\ndef make() -> PkgCoreClient:\n    return PkgCoreClient(1)\n",
            },
            ["pkg.api.make"],
        )
        error = self._error(root)
        self.assertIn("collides with the generated client class", str(error))

    def test_cli_rejects_invalid_bindings_before_build(self) -> None:
        root = self._project(
            {"api.py": "def ping(value):\n    return None\n"},
            ["pkg.api.ping"],
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(["bind", "-p", str(root), "--skip-preflight"])
        self.assertEqual(code, 2)
        self.assertIn("src/pkg/api.py:1:", stderr.getvalue())
        self.assertIn("missing type annotation", stderr.getvalue())

    def test_callback_name_conflict_with_different_signature(self) -> None:
        root = self._project(
            {
                "api.py": (
                    "from typing import Callable\n\n"
                    "def first(on_event: Callable[[int], None]) -> None:\n    pass\n\n"
                    "def second(on_event: Callable[[str], None]) -> None:\n    pass\n"
                )
            },
            ["pkg.api.first", "pkg.api.second"],
        )
        error = self._error(root)
        self.assertIn("callback interface name 'OnEventCallback' conflicts", str(error))


if __name__ == "__main__":
    unittest.main()
