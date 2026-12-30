"""Static parser and Java generator for pymobile typed bindings.

Bindings are parsed from the project's Python source with ``ast`` only; project
code is never imported. Supported constructs are intentionally small and
documented in ``docs/bindings.md``.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from .config import ProjectConfig, pascal_case

PYTHON_RUNTIME_SOURCE = '''"""Runtime helpers imported by pymobile generated Java bindings."""


def is_none(value):
    return value is None


def none():
    return None


def get_attr(target, name):
    return getattr(target, name)


def set_attr(target, name, value):
    setattr(target, name, value)


def has_attr(target, name):
    return hasattr(target, name)


def wrap_callback(java_object, method_name):
    method = getattr(java_object, method_name)

    def callback(*args):
        return method(*args)

    return callback


def to_bytes(value):
    return bytes(value)
'''

_PYTHON_RUNTIME_FILENAME = "_pymobile_runtime.py"
_ACTIVE_RUNTIME = "chaquopy"

_JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "final", "finally", "float", "for", "goto", "if", "implements",
    "import", "instanceof", "int", "interface", "long", "native", "new",
    "package", "private", "protected", "public", "return", "short", "static",
    "strictfp", "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "true", "false", "null",
    "_",
}

_PRIMITIVE_NAMES = {
    "bool": "bool",
    "int": "int",
    "float": "float",
    "str": "str",
    "bytes": "bytes",
    "None": "none",
}

_TYPING_NAMES = {
    "Optional", "List", "Dict", "Callable", "Any", "Union", "Tuple", "Set",
    "Sequence", "Mapping", "Iterable", "Iterator", "Type", "Literal",
    "ClassVar", "Final", "Annotated", "Awaitable", "Coroutine",
}

_ENUM_BASES = {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"}
_CLIENT_RESERVED = {
    "initialize", "isInitialized", "setHandleDebug", "dumpOpenHandles",
    "openHandleCount",
}
_OBJECT_METHODS = {
    "getClass", "hashCode", "equals", "toString", "notify", "notifyAll",
    "wait", "finalize", "clone", "close",
}


class BindingError(Exception):
    """Raised when ``[bind]`` declarations or annotated Python code are unsupported."""


@dataclass(frozen=True)
class TypeRef:
    kind: str
    args: tuple["TypeRef", ...] = ()
    module: str | None = None
    name: str | None = None
    returns: "TypeRef | None" = None


@dataclass(frozen=True)
class ParamModel:
    python_name: str
    java_name: str
    type: TypeRef
    location: str


@dataclass(frozen=True)
class FieldModel:
    python_name: str
    java_name: str
    getter: str
    type: TypeRef
    location: str


@dataclass(frozen=True)
class FunctionModel:
    module: str
    python_name: str
    java_name: str
    params: tuple[ParamModel, ...]
    returns: TypeRef
    location: str


@dataclass(frozen=True)
class PropertyModel:
    python_name: str
    getter: str
    setter: str | None
    type: TypeRef
    location: str


@dataclass(frozen=True)
class PojoModel:
    module: str
    name: str
    fields: tuple[FieldModel, ...]
    location: str


@dataclass(frozen=True)
class EnumModel:
    module: str
    name: str
    members: tuple[str, ...]
    location: str


@dataclass(frozen=True)
class HandleModel:
    module: str
    name: str
    init_params: tuple[ParamModel, ...]
    methods: tuple[FunctionModel, ...]
    properties: tuple[PropertyModel, ...]
    has_close: bool
    location: str


@dataclass(frozen=True)
class CallbackModel:
    name: str
    params: tuple[TypeRef, ...]
    returns: TypeRef
    location: str


@dataclass(frozen=True)
class BindingModel:
    config: ProjectConfig
    client_class: str
    functions: tuple[FunctionModel, ...]
    handles: tuple[HandleModel, ...]
    pojos: tuple[PojoModel, ...]
    enums: tuple[EnumModel, ...]
    callbacks: tuple[CallbackModel, ...]


@dataclass
class _ModuleInfo:
    name: str
    path: Path
    tree: ast.Module
    is_package: bool
    imports: dict[str, tuple[str, str | None, str | None]]
    classes: dict[str, tuple[ast.ClassDef, ast.Module]]
    functions: dict[str, tuple[ast.FunctionDef, ast.Module]]


def camel_case(name: str) -> str:
    """Turn a snake_case Python identifier into a lowerCamelCase Java name."""
    parts = [part for part in name.split("_") if part]
    if not parts:
        return name
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def _java_identifier(name: str) -> bool:
    return bool(re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", name))


def _method_name(name: str) -> str:
    result = camel_case(name)
    if result in _JAVA_KEYWORDS or not _java_identifier(result):
        raise ValueError(name)
    return result


def _param_name(name: str) -> str:
    result = camel_case(name)
    if result in _JAVA_KEYWORDS or not _java_identifier(result):
        result += "Arg"
    return result


def _rel_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _decorator_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _decorator_name(node.func)
    return None


def _is_dataclass(node: ast.ClassDef) -> bool:
    return any(_decorator_name(item) == "dataclass" for item in node.decorator_list)


def _enum_base(node: ast.ClassDef) -> str | None:
    for base in node.bases:
        name = None
        if isinstance(base, ast.Name):
            name = base.id
        elif isinstance(base, ast.Attribute):
            name = base.attr
        if name in _ENUM_BASES:
            return name
    return None


def _single_target(target: ast.expr) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    return None


class _Parser:
    def __init__(self, config: ProjectConfig) -> None:
        self.config = config
        self.root = config.root
        self.python_root = config.python_root
        self.modules: dict[str, _ModuleInfo] = {}
        self._scan_modules()
        self._class_index: dict[str, list[tuple[str, ast.ClassDef]]] = {}
        for module in self.modules.values():
            for name, (node, _) in module.classes.items():
                self._class_index.setdefault(name, []).append((module.name, node))
        self.pojos: dict[tuple[str, str], PojoModel] = {}
        self.enums: dict[tuple[str, str], EnumModel] = {}
        self.handles: dict[tuple[str, str], HandleModel] = {}
        self.callbacks: dict[str, CallbackModel] = {}
        self.functions: list[FunctionModel] = []
        self._resolving_pojos: set[tuple[str, str]] = set()
        self._resolving_handles: set[tuple[str, str]] = set()
        self._resolving_enums: set[tuple[str, str]] = set()
        self._exported_functions: set[tuple[str, str]] = set()

    # -- module loading -------------------------------------------------
    def _scan_modules(self) -> None:
        for path in sorted(self.python_root.rglob("*.py")):
            if "__pycache__" in path.parts or path.name == _PYTHON_RUNTIME_FILENAME:
                continue
            relative = path.relative_to(self.python_root)
            parts = list(relative.parts)
            if parts[-1] == "__init__.py":
                parts = parts[:-1]
                is_package = True
                if not parts:
                    continue
            else:
                parts[-1] = parts[-1][:-3]
                is_package = False
            module_name = ".".join(parts)
            try:
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text, filename=str(path))
            except (OSError, SyntaxError, UnicodeDecodeError) as exc:
                raise BindingError(f"{_rel_path(path, self.root)}: cannot parse module: {exc}") from exc
            imports: dict[str, tuple[str, str | None, str | None]] = {}
            classes: dict[str, tuple[ast.ClassDef, ast.Module]] = {}
            functions: dict[str, tuple[ast.FunctionDef, ast.Module]] = {}
            for node in tree.body:
                if isinstance(node, ast.ImportFrom):
                    resolved = self._resolve_import_module(
                        module_name, is_package, node.level, node.module or ""
                    )
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        local = alias.asname or alias.name
                        if alias.asname:
                            imports[local] = ("symbol", resolved, alias.name)
                        else:
                            imports[local] = ("symbol", resolved, alias.name)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        local = alias.asname or alias.name.split(".")[0]
                        target = alias.name if alias.asname else alias.name.split(".")[0]
                        imports[local] = ("module", target, None)
                elif isinstance(node, ast.ClassDef):
                    classes[node.name] = (node, tree)
                elif isinstance(node, ast.FunctionDef):
                    functions[node.name] = (node, tree)
            self.modules[module_name] = _ModuleInfo(
                name=module_name,
                path=path,
                tree=tree,
                is_package=is_package,
                imports=imports,
                classes=classes,
                functions=functions,
            )

    @staticmethod
    def _resolve_import_module(current: str, is_package: bool, level: int, module: str) -> str:
        if level == 0:
            return module
        parts = current.split(".")
        base = parts if is_package else parts[:-1]
        drop = level - 1
        if drop > 0:
            if drop > len(base):
                return module
            base = base[:-drop]
        if module:
            base = base + module.split(".")
        return ".".join(base)

    def _find_module(self, name: str) -> _ModuleInfo | None:
        if name in self.modules:
            return self.modules[name]
        prefixed = self.config.module + "." + name
        if prefixed in self.modules:
            return self.modules[prefixed]
        return None

    def _loc(self, path: Path, line: int) -> str:
        return f"{_rel_path(path, self.root)}:{line}"

    def _error(self, path: Path, line: int, message: str) -> BindingError:
        return BindingError(f"{self._loc(path, line)}: {message}")

    # -- class resolution ----------------------------------------------
    def _find_class(self, name: str, module: _ModuleInfo, line: int) -> tuple[str, ast.ClassDef]:
        if name in module.classes:
            return module.name, module.classes[name][0]
        imported = module.imports.get(name)
        if imported is not None:
            kind, target_module, target_name = imported
            if kind == "symbol" and target_module in self.modules:
                target = self.modules[target_module]
                if target_name in target.classes:
                    return target_module, target.classes[target_name][0]
            if kind == "module" and target_module in self.modules:
                target = self.modules[target_module]
                if name in target.classes:
                    return target_module, target.classes[name][0]
            raise self._error(
                module.path,
                line,
                f"unknown type '{name}' (imported from {target_module!r} but no class with that name)",
            )
        candidates = [
            (mod_name, node)
            for mod_name, node in self._class_index.get(name, [])
            if mod_name in self.modules
        ]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            locations = ", ".join(f"{self._rel_path(self.modules[m].path, self.root)}" for m, _ in candidates)
            raise self._error(
                module.path,
                line,
                f"ambiguous type '{name}' defined in {locations}; import it explicitly",
            )
        raise self._error(
            module.path,
            line,
            f"unknown type '{name}'; use a supported builtin type or define/import a project class",
        )

    # -- type parsing ---------------------------------------------------
    def _parse_type(
        self,
        node: ast.expr,
        module: _ModuleInfo,
        line: int,
        *,
        allow_callable: bool,
        allow_none: bool,
        callable_name: str | None = None,
        location: str | None = None,
    ) -> TypeRef:
        where = location or self._loc(module.path, getattr(node, "lineno", line))
        if isinstance(node, ast.Constant):
            if node.value is None:
                if not allow_none:
                    raise BindingError(f"{where}: None is not supported here")
                return TypeRef("none")
            if isinstance(node.value, str):
                try:
                    parsed = ast.parse(node.value, mode="eval").body
                except SyntaxError as exc:
                    raise BindingError(f"{where}: invalid type annotation {node.value!r}: {exc}") from exc
                return self._parse_type(
                    parsed,
                    module,
                    line,
                    allow_callable=allow_callable,
                    allow_none=allow_none,
                    callable_name=callable_name,
                    location=where,
                )
            raise BindingError(f"{where}: unsupported type annotation literal {node.value!r}")
        if isinstance(node, ast.Name):
            name = node.id
            if name in _PRIMITIVE_NAMES:
                kind = _PRIMITIVE_NAMES[name]
                if kind == "none":
                    if not allow_none:
                        raise BindingError(f"{where}: None is not supported here")
                return TypeRef(kind)
            if name in _TYPING_NAMES:
                raise BindingError(f"{where}: type '{name}' requires a type argument or is not supported")
            if name == "object":
                raise BindingError(f"{where}: type 'object' is not supported; annotate a concrete type")
            target_module, class_node = self._find_class(name, module, line)
            return self._class_type(target_module, class_node, where)
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr in _TYPING_NAMES or attr in ("typing",):
                if attr in _TYPING_NAMES:
                    raise BindingError(f"{where}: type '{attr}' requires a type argument or is not supported")
            if isinstance(node.value, ast.Name):
                imported = module.imports.get(node.value.id)
                if imported is not None:
                    kind, target_module, _ = imported
                    if kind == "module" and target_module in self.modules:
                        target = self.modules[target_module]
                        if attr in target.classes:
                            return self._class_type(target_module, target.classes[attr][0], where)
                        raise BindingError(f"{where}: unknown class '{attr}' in module {target_module!r}")
            raise BindingError(f"{where}: unsupported type annotation '{ast.unparse(node)}'")
        if isinstance(node, ast.Subscript):
            base = node.value
            base_name = None
            if isinstance(base, ast.Name):
                base_name = base.id
            elif isinstance(base, ast.Attribute):
                base_name = base.attr
            if base_name in ("list", "List"):
                if isinstance(node.slice, ast.Tuple):
                    raise BindingError(f"{where}: list[...] takes exactly one type argument")
                inner = self._parse_type(
                    node.slice,
                    module,
                    line,
                    allow_callable=False,
                    allow_none=False,
                    location=where,
                )
                return TypeRef("list", args=(inner,))
            if base_name in ("dict", "Dict"):
                if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                    raise BindingError(f"{where}: dict[str, T] takes exactly two type arguments")
                key_node, value_node = node.slice.elts
                key_type = self._parse_type(
                    key_node, module, line, allow_callable=False, allow_none=False, location=where
                )
                if key_type.kind != "str":
                    raise BindingError(f"{where}: dict keys must be str")
                value_type = self._parse_type(
                    value_node,
                    module,
                    line,
                    allow_callable=False,
                    allow_none=False,
                    location=where,
                )
                return TypeRef("dict", args=(value_type,))
            if base_name == "Optional":
                if isinstance(node.slice, ast.Tuple):
                    raise BindingError(f"{where}: Optional[...] takes exactly one type argument")
                inner = self._parse_type(
                    node.slice,
                    module,
                    line,
                    allow_callable=False,
                    allow_none=False,
                    location=where,
                )
                if inner.kind == "optional":
                    return inner
                return TypeRef("optional", args=(inner,))
            if base_name == "Callable":
                if not allow_callable:
                    raise BindingError(
                        f"{where}: callbacks are only supported as top-level parameters or return values"
                    )
                if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                    raise BindingError(f"{where}: Callable[[args...], result] is the supported callback form")
                params_node, result_node = node.slice.elts
                if not isinstance(params_node, ast.List):
                    raise BindingError(
                        f"{where}: Callable must list parameter types, for example Callable[[int, str], None]"
                    )
                if callable_name is None:
                    raise BindingError(f"{where}: internal error: callback name is missing")
                param_types: list[TypeRef] = []
                for item in params_node.elts:
                    param_types.append(
                        self._parse_type(
                            item,
                            module,
                            line,
                            allow_callable=False,
                            allow_none=False,
                            location=where,
                        )
                    )
                result_type = self._parse_type(
                    result_node,
                    module,
                    line,
                    allow_callable=False,
                    allow_none=True,
                    location=where,
                )
                self._register_callback(callable_name, tuple(param_types), result_type, where)
                return TypeRef(
                    "callable",
                    args=tuple(param_types),
                    name=callable_name,
                    returns=result_type,
                )
            if base_name in ("Union", "tuple", "Tuple", "set", "Set"):
                raise BindingError(f"{where}: type '{base_name}[...]' is not supported")
            raise BindingError(f"{where}: unsupported type annotation '{ast.unparse(node)}'")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            left = node.left
            right = node.right
            if isinstance(right, ast.Constant) and right.value is None:
                optional_node = left
            elif isinstance(left, ast.Constant) and left.value is None:
                optional_node = right
            else:
                raise BindingError(f"{where}: union types are not supported; use Optional[T]")
            inner = self._parse_type(
                optional_node,
                module,
                line,
                allow_callable=False,
                allow_none=False,
                location=where,
            )
            if inner.kind == "optional":
                return inner
            return TypeRef("optional", args=(inner,))
        raise BindingError(f"{where}: unsupported type annotation '{ast.unparse(node)}'")

    def _class_type(self, module_name: str, node: ast.ClassDef, where: str) -> TypeRef:
        if not re.match(r"^[A-Z][A-Za-z0-9]*$", node.name):
            raise BindingError(f"{where}: class name '{node.name}' must be UpperCamelCase with no underscores")
        if _is_dataclass(node):
            pojo = self._parse_pojo(module_name, node)
            return TypeRef("pojo", module=pojo.module, name=pojo.name)
        if _enum_base(node) is not None:
            enum = self._parse_enum(module_name, node)
            return TypeRef("enum", module=enum.module, name=enum.name)
        self._parse_handle(module_name, node)
        return TypeRef("handle", module=module_name, name=node.name)

    def _register_callback(
        self, name: str, params: tuple[TypeRef, ...], returns: TypeRef, where: str
    ) -> None:
        model = CallbackModel(name=name, params=params, returns=returns, location=where)
        existing = self.callbacks.get(name)
        if existing is not None:
            if existing.params != model.params or existing.returns != model.returns:
                raise BindingError(
                    f"{where}: callback interface name '{name}' conflicts with a different signature "
                    f"used at {existing.location}"
                )
            return
        self.callbacks[name] = model

    # -- dataclasses / enums / classes ---------------------------------
    def _parse_pojo(self, module_name: str, node: ast.ClassDef) -> PojoModel:
        key = (module_name, node.name)
        if key in self.pojos:
            return self.pojos[key]
        where = self._loc(self.modules[module_name].path, node.lineno)
        if key in self._resolving_pojos:
            raise BindingError(f"{where}: recursive dataclass types are not supported")
        module = self.modules[module_name]
        for base in node.bases:
            base_name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", None)
            if base_name not in (None, "object"):
                raise BindingError(f"{where}: dataclass inheritance is not supported")
        self._resolving_pojos.add(key)
        fields: list[FieldModel] = []
        seen_java: set[str] = set()
        try:
            for item in node.body:
                if not isinstance(item, ast.AnnAssign):
                    continue
                field_name = _single_target(item.target)
                if field_name is None:
                    raise self._error(module.path, item.lineno, "unsupported dataclass field")
                if field_name.startswith("_"):
                    raise self._error(
                        module.path,
                        item.lineno,
                        "private dataclass fields are not supported; expose a public field",
                    )
                annotation = item.annotation
                text = ast.unparse(annotation)
                if text == "ClassVar" or text.startswith("ClassVar[") or text.endswith(".ClassVar"):
                    continue
                if isinstance(item.value, ast.Call) and isinstance(item.value.func, ast.Name) and item.value.func.id == "field":
                    raise self._error(
                        module.path,
                        item.lineno,
                        "dataclass field() declarations are not supported; use plain defaults",
                    )
                field_type = self._parse_type(
                    annotation,
                    module,
                    item.lineno,
                    allow_callable=False,
                    allow_none=False,
                    callable_name=None,
                )
                if field_type.kind == "none":
                    raise self._error(module.path, item.lineno, "dataclass field cannot be None")
                getter = "get" + pascal_case(field_name)
                if getter in seen_java or getter in _OBJECT_METHODS:
                    raise self._error(
                        module.path, item.lineno, f"dataclass field '{field_name}' collides on Java method {getter}"
                    )
                seen_java.add(getter)
                fields.append(
                    FieldModel(
                        python_name=field_name,
                        java_name=_param_name(field_name),
                        getter=getter,
                        type=field_type,
                        location=self._loc(module.path, item.lineno),
                    )
                )
        finally:
            self._resolving_pojos.discard(key)
        model = PojoModel(module=module_name, name=node.name, fields=tuple(fields), location=where)
        self.pojos[key] = model
        return model

    def _parse_enum(self, module_name: str, node: ast.ClassDef) -> EnumModel:
        key = (module_name, node.name)
        if key in self.enums:
            return self.enums[key]
        where = self._loc(self.modules[module_name].path, node.lineno)
        if key in self._resolving_enums:
            raise BindingError(f"{where}: recursive enum definition is not supported")
        module = self.modules[module_name]
        enum_base = _enum_base(node)
        if enum_base is None:
            raise BindingError(f"{where}: not an Enum class")
        for base in node.bases:
            name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", None)
            if name not in _ENUM_BASES and name not in ("str", "int"):
                raise BindingError(f"{where}: unsupported enum base '{name}'")
        self._resolving_enums.add(key)
        members: list[str] = []
        try:
            for item in node.body:
                if isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant):
                    continue
                if isinstance(item, ast.Assign):
                    if len(item.targets) != 1 or not isinstance(item.targets[0], ast.Name):
                        raise self._error(module.path, item.lineno, "enum members must be simple NAME = value assignments")
                    member = item.targets[0].id
                    if member.startswith("_"):
                        continue
                    if not isinstance(item.value, ast.Constant):
                        raise self._error(module.path, item.lineno, "enum values must be string or integer literals")
                    if member in members:
                        raise self._error(module.path, item.lineno, f"duplicate enum member '{member}'")
                    if not _java_identifier(member) or member in _JAVA_KEYWORDS:
                        raise self._error(module.path, item.lineno, f"enum member '{member}' is not a valid Java identifier")
                    members.append(member)
                elif isinstance(item, ast.AnnAssign):
                    raise self._error(module.path, item.lineno, "annotated enum members are not supported")
                elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    raise self._error(module.path, item.lineno, "methods on bound enums are not supported")
        finally:
            self._resolving_enums.discard(key)
        if not members:
            raise BindingError(f"{where}: enum has no members")
        model = EnumModel(module=module_name, name=node.name, members=tuple(members), location=where)
        self.enums[key] = model
        return model

    @staticmethod
    def _callback_name(param_name: str, owner_name: str) -> str:
        if param_name == "callback" and owner_name:
            base = pascal_case(owner_name)
        else:
            base = pascal_case(param_name)
        if base.endswith("Callback"):
            return base
        return base + "Callback"

    def _parse_params(
        self,
        args: ast.arguments,
        module: _ModuleInfo,
        *,
        line: int,
        skip_self: bool,
        allow_callable: bool,
        owner_name: str = "",
    ) -> tuple[ParamModel, ...]:
        positional = list(args.posonlyargs) + list(args.args)
        if skip_self:
            if not positional or positional[0].arg != "self":
                raise self._error(module.path, line, "method first parameter must be 'self'")
            positional = positional[1:]
        if args.vararg is not None or args.kwarg is not None:
            raise self._error(
                module.path,
                line,
                "*args and **kwargs are not supported in bindings",
            )
        if args.kwonlyargs:
            first = args.kwonlyargs[0]
            raise self._error(
                module.path,
                first.lineno,
                "keyword-only parameters are not supported in bindings",
            )
        params: list[ParamModel] = []
        seen: set[str] = set()
        for arg in positional:
            if arg.annotation is None:
                raise self._error(module.path, arg.lineno, f"missing type annotation for parameter '{arg.arg}'")
            if arg.arg.startswith("_"):
                raise self._error(module.path, arg.lineno, f"parameter '{arg.arg}' must not start with '_'")
            try:
                java_name = _param_name(arg.arg)
            except ValueError as exc:
                raise self._error(module.path, arg.lineno, f"invalid Java parameter name for '{arg.arg}'") from exc
            if java_name in seen:
                raise self._error(module.path, arg.lineno, f"duplicate Java parameter name '{java_name}'")
            seen.add(java_name)
            callback_name = self._callback_name(arg.arg, owner_name)
            param_type = self._parse_type(
                arg.annotation,
                module,
                arg.lineno,
                allow_callable=allow_callable,
                allow_none=False,
                callable_name=callback_name if allow_callable else None,
            )
            if param_type.kind == "none":
                raise self._error(module.path, arg.lineno, "parameter type cannot be None")
            params.append(
                ParamModel(
                    python_name=arg.arg,
                    java_name=java_name,
                    type=param_type,
                    location=self._loc(module.path, arg.lineno),
                )
            )
        return tuple(params)

    def _parse_return(
        self,
        node: ast.expr | None,
        module: _ModuleInfo,
        line: int,
        callable_name: str,
    ) -> TypeRef:
        if node is None:
            raise self._error(module.path, line, "missing return type annotation")
        result = self._parse_type(
            node,
            module,
            line,
            allow_callable=True,
            allow_none=True,
            callable_name=callable_name,
        )
        return result

    def _parse_handle(self, module_name: str, node: ast.ClassDef) -> HandleModel:
        key = (module_name, node.name)
        if key in self.handles:
            return self.handles[key]
        where = self._loc(self.modules[module_name].path, node.lineno)
        if key in self._resolving_handles:
            return HandleModel(
                module=module_name,
                name=node.name,
                init_params=(),
                methods=(),
                properties=(),
                has_close=False,
                location=where,
            )
        module = self.modules[module_name]
        if node.decorator_list:
            raise BindingError(f"{where}: class decorators are not supported on bound classes")
        for base in node.bases:
            base_name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", None)
            if base_name not in (None, "object"):
                raise BindingError(f"{where}: class inheritance is not supported for bound classes")
        self._resolving_handles.add(key)
        init_params: tuple[ParamModel, ...] = ()
        methods: list[FunctionModel] = []
        properties: dict[str, tuple[ast.FunctionDef, ast.FunctionDef | None]] = {}
        has_close = False
        seen_methods: set[str] = set()
        seen_java_params: set[str] = set()
        try:
            for item in node.body:
                if isinstance(item, ast.AsyncFunctionDef):
                    if not item.name.startswith("_"):
                        raise self._error(module.path, item.lineno, "async methods are not supported in bindings")
                    continue
                if not isinstance(item, ast.FunctionDef):
                    continue
                if item.name == "__init__":
                    if item.decorator_list:
                        raise self._error(module.path, item.lineno, "decorators on __init__ are not supported")
                    if item.args.kwonlyargs or item.args.vararg or item.args.kwarg:
                        raise self._error(
                            module.path, item.lineno, "*args, **kwargs and keyword-only parameters are not supported"
                        )
                    init_params = self._parse_params(
                        item.args,
                        module,
                        line=item.lineno,
                        skip_self=True,
                        allow_callable=True,
                        owner_name=node.name,
                    )
                    continue
                decorators = [_decorator_name(d) for d in item.decorator_list]
                if item.name.startswith("_"):
                    continue
                if "property" in decorators:
                    if len(decorators) != 1:
                        raise self._error(module.path, item.lineno, "property getter cannot have other decorators")
                    if len(item.args.posonlyargs) + len(item.args.args) != 1:
                        raise self._error(module.path, item.lineno, "property getter must only take self")
                    if item.args.vararg or item.args.kwarg or item.args.kwonlyargs:
                        raise self._error(module.path, item.lineno, "property getter must only take self")
                    if item.returns is None:
                        raise self._error(module.path, item.lineno, f"missing return type annotation for property '{item.name}'")
                    prop_type = self._parse_type(
                        item.returns,
                        module,
                        item.lineno,
                        allow_callable=False,
                        allow_none=True,
                    )
                    if prop_type.kind == "none":
                        raise self._error(module.path, item.lineno, "property type cannot be None")
                    entry = properties.get(item.name)
                    properties[item.name] = (item, entry[1] if entry else None)
                    continue
                if decorators and decorators[-1] == "setter":
                    target = item.decorator_list[0]
                    if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name):
                        raise self._error(module.path, item.lineno, "unsupported property setter decorator")
                    prop_name = target.value.id
                    params = self._parse_params(
                        item.args,
                        module,
                        line=item.lineno,
                        skip_self=True,
                        allow_callable=False,
                        owner_name=prop_name,
                    )
                    if len(params) != 1:
                        raise self._error(module.path, item.lineno, "property setter must take exactly one value")
                    if item.returns is not None:
                        ret_text = ast.unparse(item.returns)
                        if ret_text not in ("None", "types.NoneType"):
                            raise self._error(module.path, item.lineno, "property setter must return None")
                    entry = properties.get(prop_name)
                    if entry is None:
                        raise self._error(module.path, item.lineno, f"property setter '{prop_name}' has no getter")
                    properties[prop_name] = (entry[0], item)
                    continue
                if decorators:
                    if any(d in ("staticmethod", "classmethod") for d in decorators):
                        raise self._error(
                            module.path, item.lineno, "staticmethod/classmethod is not supported on bound classes"
                        )
                    raise self._error(module.path, item.lineno, f"unsupported decorator on method '{item.name}'")
                if item.name == "close":
                    params = list(item.args.posonlyargs) + list(item.args.args)
                    if len(params) != 1 or item.args.vararg or item.args.kwarg or item.args.kwonlyargs:
                        raise self._error(module.path, item.lineno, "bound close() must take no arguments")
                    if item.returns is not None:
                        ret_text = ast.unparse(item.returns)
                        if ret_text not in ("None", "types.NoneType"):
                            raise self._error(module.path, item.lineno, "bound close() must return None")
                    has_close = True
                    continue
                params = self._parse_params(
                    item.args,
                    module,
                    line=item.lineno,
                    skip_self=True,
                    allow_callable=True,
                    owner_name=item.name,
                )
                try:
                    java_name = _method_name(item.name)
                except ValueError as exc:
                    raise self._error(module.path, item.lineno, f"method name '{item.name}' is not valid in Java") from exc
                if java_name in _OBJECT_METHODS or java_name in seen_methods:
                    raise self._error(module.path, item.lineno, f"method Java name '{java_name}' collides")
                seen_methods.add(java_name)
                returns = self._parse_return(
                    item.returns, module, item.lineno, pascal_case(item.name) + "Callback"
                )
                method = FunctionModel(
                    module=module_name,
                    python_name=item.name,
                    java_name=java_name,
                    params=params,
                    returns=returns,
                    location=where,
                )
                methods.append(method)
            prop_models: list[PropertyModel] = []
            for prop_name, (getter_node, setter_node) in properties.items():
                getter_type = self._parse_type(
                    getter_node.returns,
                    module,
                    getter_node.lineno,
                    allow_callable=False,
                    allow_none=True,
                )
                setter=None
                if setter_node is not None:
                    setter_params = self._parse_params(
                        setter_node.args,
                        module,
                        line=setter_node.lineno,
                        skip_self=True,
                        allow_callable=False,
                        owner_name=prop_name,
                    )
                    if setter_params[0].type != getter_type:
                        raise self._error(
                            module.path,
                            setter_node.lineno,
                            f"property setter type for '{prop_name}' does not match its getter",
                        )
                    setter = "set" + pascal_case(prop_name)
                getter_name = "get" + pascal_case(prop_name)
                if getter_name in _OBJECT_METHODS or getter_name in seen_methods or getter_name in seen_java_params:
                    raise self._error(module.path, getter_node.lineno, f"property Java name '{getter_name}' collides")
                seen_java_params.add(getter_name)
                if setter is not None and setter in seen_methods:
                    raise self._error(module.path, setter_node.lineno, f"property setter Java name '{setter}' collides")
                prop_models.append(
                    PropertyModel(
                        python_name=prop_name,
                        getter=getter_name,
                        setter=setter,
                        type=getter_type,
                        location=self._loc(module.path, getter_node.lineno),
                    )
                )
        finally:
            self._resolving_handles.discard(key)
        model = HandleModel(
            module=module_name,
            name=node.name,
            init_params=init_params,
            methods=tuple(methods),
            properties=tuple(prop_models),
            has_close=has_close,
            location=where,
        )
        self.handles[key] = model
        return model

    # -- exports --------------------------------------------------------
    def _parse_function(self, module: _ModuleInfo, node: ast.FunctionDef) -> FunctionModel:
        where = self._loc(module.path, node.lineno)
        if node.decorator_list:
            raise BindingError(f"{where}: decorated functions are not supported in bindings")
        key = (module.name, node.name)
        if key in self._exported_functions:
            for existing in self.functions:
                if existing.module == module.name and existing.python_name == node.name:
                    return existing
        if node.name.startswith("_"):
            raise self._error(module.path, node.lineno, "exported function name must not start with '_'")
        try:
            java_name = _method_name(node.name)
        except ValueError as exc:
            raise self._error(module.path, node.lineno, f"function name '{node.name}' is not valid in Java") from exc
        if java_name in _CLIENT_RESERVED:
            raise self._error(
                module.path, node.lineno, f"function Java name '{java_name}' collides with a client method"
            )
        params = self._parse_params(
            node.args,
            module,
            line=node.lineno,
            skip_self=False,
            allow_callable=True,
            owner_name=node.name,
        )
        returns = self._parse_return(node.returns, module, node.lineno, pascal_case(node.name) + "Callback")
        model = FunctionModel(
            module=module.name,
            python_name=node.name,
            java_name=java_name,
            params=params,
            returns=returns,
            location=where,
        )
        self._exported_functions.add(key)
        self.functions.append(model)
        return model

    def parse_exports(self, exports: tuple[str, ...]) -> BindingModel:
        for export in exports:
            if "." not in export:
                raise BindingError(
                    f"invalid [bind] export {export!r}: expected '<module>.<function-or-class>'"
                )
            module_path, symbol = export.rsplit(".", 1)
            module = self._find_module(module_path)
            if module is None:
                raise BindingError(
                    f"[bind] export {export!r}: module '{module_path}' not found under {self.python_root}"
                )
            if symbol in module.functions:
                self._parse_function(module, module.functions[symbol][0])
                continue
            if symbol in module.classes:
                node = module.classes[symbol][0]
                if _is_dataclass(node):
                    self._parse_pojo(module.name, node)
                elif _enum_base(node) is not None:
                    self._parse_enum(module.name, node)
                else:
                    self._parse_handle(module.name, node)
                continue
            raise BindingError(
                f"[bind] export {export!r}: '{symbol}' is not a top-level function or class in module '{module_path}'"
            )
        # Detect Java class name collisions across generated types.
        generated_names: dict[str, str] = {}
        client_class = self.config.bind_client_class
        generated_names[client_class] = "the generated client class"
        for collection, label in (
            (self.pojos.values(), "dataclass"),
            (self.enums.values(), "enum"),
            (self.handles.values(), "class"),
            (self.callbacks.values(), "callback"),
        ):
            for item in collection:
                name = item.name
                if name in generated_names:
                    raise BindingError(
                        f"{item.location}: generated Java class '{name}' for {label} collides with "
                        f"{generated_names[name]}"
                    )
                generated_names[name] = label
        java_methods: set[str] = set(_CLIENT_RESERVED)
        for function in self.functions:
            for name in (function.java_name, function.java_name + "Async"):
                if name in java_methods:
                    raise BindingError(
                        f"{function.location}: Java method '{name}' collides with another generated method"
                    )
                java_methods.add(name)
        return BindingModel(
            config=self.config,
            client_class=client_class,
            functions=tuple(self.functions),
            handles=tuple(sorted(self.handles.values(), key=lambda item: item.name)),
            pojos=tuple(sorted(self.pojos.values(), key=lambda item: item.name)),
            enums=tuple(sorted(self.enums.values(), key=lambda item: item.name)),
            callbacks=tuple(sorted(self.callbacks.values(), key=lambda item: item.name)),
        )


# ---------------------------------------------------------------------------
# Java code generation
# ---------------------------------------------------------------------------


class _Writer:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.level = 0
        self.counter = 0

    def line(self, text: str = "") -> None:
        if text:
            self.lines.append("    " * self.level + text)
        else:
            self.lines.append("")

    def begin(self, text: str) -> None:
        self.line(text)
        self.level += 1

    def end(self, text: str = "}") -> None:
        self.level -= 1
        self.line(text)

    def fresh(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}{self.counter}"

    def render(self) -> str:
        return "\n".join(self.lines) + "\n"


def _boxed_type(type_ref: TypeRef) -> str:
    return _java_type(type_ref, boxed=True)


def _java_type(type_ref: TypeRef, *, boxed: bool = False) -> str:
    kind = type_ref.kind
    if kind == "bool":
        return "Boolean" if boxed else "boolean"
    if kind == "int":
        return "Long" if boxed else "long"
    if kind == "float":
        return "Double" if boxed else "double"
    if kind == "str":
        return "String"
    if kind == "bytes":
        return "byte[]"
    if kind == "none":
        return "Void" if boxed else "void"
    if kind == "list":
        return f"List<{_java_type(type_ref.args[0], boxed=True)}>"
    if kind == "dict":
        return f"Map<String, {_java_type(type_ref.args[0], boxed=True)}>"
    if kind == "optional":
        return _java_type(type_ref.args[0], boxed=True)
    if kind in ("pojo", "enum", "handle", "callable"):
        assert type_ref.name is not None
        return type_ref.name
    raise BindingError(f"internal error: cannot render Java type for {kind}")


def _emit_py_to_java(
    writer: _Writer,
    expr: str,
    type_ref: TypeRef,
    name: str,
    *,
    boxed: bool = False,
    context: str,
) -> str:
    """Emit code converting PyObject ``expr`` into Java variable ``name``."""
    kind = type_ref.kind
    java_type = _java_type(type_ref, boxed=boxed)
    if kind == "none":
        writer.line(f"// {name}: nothing to convert")
        return name
    if kind == "optional":
        inner = type_ref.args[0]
        writer.line(f"{java_type} {name};")
        writer.begin(f"if (PymobileRuntime.isNone({expr})) {{")
        writer.line(f"{name} = null;")
        writer.end("} else {")
        writer.level += 1
        tmp = writer.fresh("value")
        _emit_py_to_java(writer, expr, inner, tmp, boxed=True, context=context)
        writer.line(f"{name} = {tmp};")
        writer.level -= 1
        writer.end("}")
        return name
    if kind == "bool":
        writer.line(f"{java_type} {name} = {expr}.toBoolean();")
    elif kind == "int":
        writer.line(f"{java_type} {name} = {expr}.toLong();")
    elif kind == "float":
        writer.line(f"{java_type} {name} = {expr}.toDouble();")
    elif kind == "str":
        writer.line(f"{java_type} {name} = {expr}.toString();")
    elif kind == "bytes":
        writer.line(f"{java_type} {name} = PymobileRuntime.fromPythonBytes({expr});")
    elif kind == "list":
        inner = type_ref.args[0]
        item_name = writer.fresh("item")
        inner_java = _java_type(inner, boxed=True)
        writer.line(f"{java_type} {name} = new ArrayList<>();")
        writer.begin(f"for (PyObject {item_name} : {expr}.asList()) {{")
        converted = writer.fresh("element")
        _emit_py_to_java(writer, item_name, inner, converted, boxed=True, context=context)
        writer.line(f"{name}.add({converted});")
        writer.end("}")
    elif kind == "dict":
        inner = type_ref.args[0]
        entry_name = writer.fresh("entry")
        writer.line(f"{java_type} {name} = new HashMap<>();")
        writer.begin(f"for (Map.Entry<PyObject, PyObject> {entry_name} : {expr}.asMap().entrySet()) {{")
        converted = writer.fresh("value")
        _emit_py_to_java(writer, f"{entry_name}.getValue()", inner, converted, boxed=True, context=context)
        writer.line(f"{name}.put({entry_name}.getKey().toString(), {converted});")
        writer.end("}")
    elif kind == "pojo":
        writer.line(f"{java_type} {name} = {java_type}.fromPython({expr});")
    elif kind == "enum":
        writer.line(f"{java_type} {name} = {java_type}.fromPython({expr});")
    elif kind == "handle":
        writer.line(f"{java_type} {name} = {java_type}.fromPython({expr});")
    elif kind == "callable":
        fn_name = writer.fresh("callback")
        writer.line(f"final PyObject {fn_name} = {expr};")
        assert type_ref.name is not None and type_ref.returns is not None
        writer.begin(f"{java_type} {name} = new {type_ref.name}() {{")
        arg_decls = []
        for index, param_type in enumerate(type_ref.args):
            arg_decls.append(f"{_java_type(param_type)} arg{index}")
        writer.begin(f"@Override public {_java_type(type_ref.returns)} call({', '.join(arg_decls)}) {{")
        if _ACTIVE_RUNTIME == "jni":
            writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
        writer.begin("try {")
        py_args: list[str] = []
        for index, param_type in enumerate(type_ref.args):
            py_name = writer.fresh("pyArg")
            _emit_java_to_py(writer, f"arg{index}", param_type, py_name, context=context)
            py_args.append(py_name)
        call_expr = f"{fn_name}.call({', '.join(py_args)})"
        if type_ref.returns.kind == "none":
            writer.line(call_expr + ";")
            writer.line("return;")
        else:
            out_name = writer.fresh("out")
            writer.line(f"PyObject {out_name} = {call_expr};")
            ret_var = writer.fresh("result")
            _emit_py_to_java(writer, out_name, type_ref.returns, ret_var, boxed=False, context=context)
            writer.line(f"return {ret_var};")
        writer.end("} catch (PyException e) {")
        writer.level += 1
        writer.line(f'throw PymobileException.from(e, "{context}$callback");')
        writer.level -= 1
        writer.end("}")
        if _ACTIVE_RUNTIME == "jni":
            writer.end("}")
        writer.end("}")
        writer.end("};")
    else:
        raise BindingError(f"internal error: cannot convert Python value for {kind}")
    return name


def _emit_java_to_py(
    writer: _Writer,
    expr: str,
    type_ref: TypeRef,
    name: str,
    *,
    context: str,
) -> str:
    """Emit code converting Java expression ``expr`` into an Object Python argument."""
    kind = type_ref.kind
    if kind == "optional":
        inner = type_ref.args[0]
        writer.line(f"Object {name};")
        writer.begin(f"if ({expr} == null) {{")
        writer.line(f"{name} = PymobileRuntime.none();")
        writer.end("} else {")
        writer.level += 1
        tmp = writer.fresh("value")
        _emit_java_to_py(writer, expr, inner, tmp, context=context)
        writer.line(f"{name} = {tmp};")
        writer.level -= 1
        writer.end("}")
        return name
    if kind in ("bool", "int", "float", "str"):
        writer.line(f"Object {name} = {expr};")
    elif kind == "bytes":
        writer.line(f"Object {name} = PymobileRuntime.toPythonBytes({expr});")
    elif kind == "list":
        inner = type_ref.args[0]
        inner_java = _java_type(inner, boxed=True)
        list_name = writer.fresh("list")
        item_name = writer.fresh("item")
        writer.line(f"PyObject {list_name} = PymobileRuntime.newList();")
        writer.begin(f"for ({inner_java} {item_name} : {expr}) {{")
        py_item = writer.fresh("pyItem")
        _emit_java_to_py(writer, item_name, inner, py_item, context=context)
        writer.line(f'{list_name}.callAttr("append", {py_item});')
        writer.end("}")
        writer.line(f"Object {name} = {list_name};")
    elif kind == "dict":
        inner = type_ref.args[0]
        inner_java = _java_type(inner, boxed=True)
        dict_name = writer.fresh("dict")
        entry_name = writer.fresh("entry")
        writer.line(f"PyObject {dict_name} = PymobileRuntime.newDict();")
        writer.begin(f"for (Map.Entry<String, {inner_java}> {entry_name} : {expr}.entrySet()) {{")
        py_value = writer.fresh("pyValue")
        _emit_java_to_py(writer, f"{entry_name}.getValue()", inner, py_value, context=context)
        writer.line(f'{dict_name}.callAttr("__setitem__", {entry_name}.getKey(), {py_value});')
        writer.end("}")
        writer.line(f"Object {name} = {dict_name};")
    elif kind == "pojo":
        writer.line(f"Object {name} = {expr}.toPython();")
    elif kind == "enum":
        writer.line(f"Object {name} = {expr}.toPython();")
    elif kind == "handle":
        writer.line(f"Object {name} = {expr}.pythonObject();")
    elif kind == "callable":
        writer.line(f'Object {name} = PymobileRuntime.wrapCallback({expr}, "call");')
    elif kind == "none":
        writer.line(f"Object {name} = PymobileRuntime.none();")
    else:
        raise BindingError(f"internal error: cannot convert Java value for {kind}")
    return name


def _render_runtime(
    namespace: str, client_class: str, shared_runtime: dict | None = None
) -> str:
    runtime_import = ""
    if shared_runtime is not None:
        runtime_import = "import io.github.intersetwq.pymobile.runtime.PymobileRuntimeHost;\n"
    if shared_runtime is not None:
        init_runtime = (
            "        PymobileRuntimeHost.ensureCore(\n"
            "                application,\n"
            f'                "{shared_runtime["core_id"]}",\n'
            f'                "{shared_runtime["asset_path"]}");'
        )
        platform_import = ""
    else:
        init_runtime = (
            "        if (!Python.isStarted()) {\n"
            "            Python.start(new AndroidPlatform(application));\n"
            "        }"
        )
        platform_import = "import com.chaquo.python.android.AndroidPlatform;\n"
    return f'''package {namespace};

import android.content.Context;
import android.content.pm.ApplicationInfo;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
{platform_import}{runtime_import}
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Supplier;

/** Generated by pymobile. Do not edit. */
final class PymobileRuntime {{
    private static final Map<String, PyObject> MODULES = new ConcurrentHashMap<>();
    private static final ExecutorService EXECUTOR = Executors.newCachedThreadPool(runnable -> {{
        Thread thread = new Thread(runnable, "pymobile-call");
        thread.setDaemon(true);
        return thread;
    }});
    private static volatile PyObject helper;
    private static volatile PyObject noneValue;

    private PymobileRuntime() {{}}

    static synchronized void initialize(Context context) {{
        if (context == null) {{
            throw new IllegalArgumentException("context is required");
        }}
        Context application = context.getApplicationContext();
{init_runtime}
        boolean debuggable =
                (application.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        PymobileHandles.setDebug(debuggable);
    }}

    static boolean isStarted() {{
        return Python.isStarted();
    }}

    static void ensureStarted() {{
        if (!Python.isStarted()) {{
            throw new IllegalStateException(
                    "Python runtime is not started; call {client_class}.initialize(context) "
                            + "or the service bridge start method first");
        }}
    }}

    private static PyObject helper() {{
        ensureStarted();
        PyObject value = helper;
        if (value == null) {{
            synchronized (PymobileRuntime.class) {{
                value = helper;
                if (value == null) {{
                    value = Python.getInstance().getModule("_pymobile_runtime");
                    helper = value;
                }}
            }}
        }}
        return value;
    }}

    static PyObject module(String name) {{
        ensureStarted();
        PyObject existing = MODULES.get(name);
        if (existing != null) {{
            return existing;
        }}
        PyObject loaded = Python.getInstance().getModule(name);
        PyObject raced = MODULES.putIfAbsent(name, loaded);
        return raced != null ? raced : loaded;
    }}

    static PyObject getAttr(PyObject target, String name) {{
        return helper().callAttr("get_attr", target, name);
    }}

    static void setAttr(PyObject target, String name, Object value) {{
        helper().callAttr("set_attr", target, name, value);
    }}

    static boolean hasAttr(PyObject target, String name) {{
        return helper().callAttr("has_attr", target, name).toBoolean();
    }}

    static boolean isNone(PyObject value) {{
        return helper().callAttr("is_none", value).toBoolean();
    }}

    static PyObject none() {{
        PyObject value = noneValue;
        if (value == null) {{
            synchronized (PymobileRuntime.class) {{
                value = noneValue;
                if (value == null) {{
                    value = helper().callAttr("none");
                    noneValue = value;
                }}
            }}
        }}
        return value;
    }}

    static PyObject newList() {{
        ensureStarted();
        return Python.getInstance().getBuiltins().callAttr("list");
    }}

    static PyObject newDict() {{
        ensureStarted();
        return Python.getInstance().getBuiltins().callAttr("dict");
    }}

    static PyObject getClass(String moduleName, String className) {{
        return getAttr(module(moduleName), className);
    }}

    static PyObject enumMember(String moduleName, String enumName, String member) {{
        return getAttr(getClass(moduleName, enumName), member);
    }}

    static PyObject wrapCallback(Object callback, String method) {{
        if (callback == null) {{
            return none();
        }}
        return helper().callAttr("wrap_callback", PyObject.fromJava(callback), method);
    }}

    static PyObject toPythonBytes(byte[] value) {{
        return helper().callAttr("to_bytes", value);
    }}

    static byte[] fromPythonBytes(PyObject value) {{
        return helper().callAttr("to_bytes", value).toJava(byte[].class);
    }}

    static <T> CompletableFuture<T> async(Supplier<T> supplier) {{
        CompletableFuture<T> future = new CompletableFuture<>();
        EXECUTOR.execute(() -> {{
            try {{
                future.complete(supplier.get());
            }} catch (Throwable error) {{
                future.completeExceptionally(error);
            }}
        }});
        return future;
    }}
}}
'''


def _render_handles(namespace: str) -> str:
    return f'''package {namespace};

import com.chaquo.python.PyObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/** Generated by pymobile. Do not edit. */
final class PymobileHandles {{
    private static final class Entry {{
        final PyObject object;
        final String typeName;
        final String allocation;

        Entry(PyObject object, String typeName, String allocation) {{
            this.object = object;
            this.typeName = typeName;
            this.allocation = allocation;
        }}
    }}

    private static final AtomicLong NEXT_ID = new AtomicLong();
    private static final Map<Long, Entry> LIVE = new ConcurrentHashMap<>();
    private static volatile boolean debugEnabled = false;

    private PymobileHandles() {{}}

    static void setDebug(boolean enabled) {{
        debugEnabled = enabled;
    }}

    static boolean isDebugEnabled() {{
        return debugEnabled;
    }}

    static long register(PyObject object, String typeName) {{
        long id = NEXT_ID.incrementAndGet();
        String allocation = debugEnabled ? captureAllocation() : null;
        LIVE.put(id, new Entry(object, typeName, allocation));
        return id;
    }}

    static PyObject acquire(long id) {{
        Entry entry = LIVE.get(id);
        if (entry == null) {{
            throw new IllegalStateException("pymobile handle " + id + " has already been closed");
        }}
        return entry.object;
    }}

    static void release(long id) {{
        Entry entry = LIVE.remove(id);
        if (entry == null) {{
            return;
        }}
        try {{
            entry.object.close();
        }} catch (RuntimeException ignored) {{
            // The Python object is being released; its close hook already ran.
        }}
    }}

    static int openCount() {{
        return LIVE.size();
    }}

    static String dumpLeaks() {{
        List<Long> ids = new ArrayList<>(LIVE.keySet());
        Collections.sort(ids);
        StringBuilder builder = new StringBuilder();
        builder.append("open handles: ").append(ids.size()).append('\\n');
        for (Long id : ids) {{
            Entry entry = LIVE.get(id);
            if (entry == null) {{
                continue;
            }}
            builder.append("handle ").append(id).append(' ').append(entry.typeName);
            if (entry.allocation != null && !entry.allocation.isEmpty()) {{
                builder.append('\\n').append(entry.allocation);
            }}
            builder.append('\\n');
        }}
        return builder.toString().trim();
    }}

    private static String captureAllocation() {{
        StackTraceElement[] frames = new Throwable().getStackTrace();
        StringBuilder builder = new StringBuilder();
        int limit = Math.min(frames.length, 12);
        for (int i = 2; i < limit; i++) {{
            if (i > 2) {{
                builder.append('\\n');
            }}
            builder.append("at ").append(frames[i]);
        }}
        return builder.toString();
    }}
}}
'''


def _render_exception(namespace: str) -> str:
    return f'''package {namespace};

import com.chaquo.python.PyException;

/** Generated by pymobile. Do not edit. */
public final class PymobileException extends RuntimeException {{
    private static final long serialVersionUID = 1L;
    private final String pythonType;
    private final String pythonMessage;
    private final String pythonTraceback;

    private PymobileException(
            String pythonType, String pythonMessage, String pythonTraceback, PyException cause) {{
        super(buildMessage(pythonType, pythonMessage, pythonTraceback), cause);
        this.pythonType = pythonType;
        this.pythonMessage = pythonMessage;
        this.pythonTraceback = pythonTraceback;
    }}

    public String getPythonType() {{
        return pythonType;
    }}

    public String getPythonMessage() {{
        return pythonMessage;
    }}

    public String getPythonTraceback() {{
        return pythonTraceback;
    }}

    static PymobileException from(PyException error, String context) {{
        String raw = error.getMessage() == null ? "" : error.getMessage();
        String normalized = raw.replace("\\r\\n", "\\n");
        String[] lines = normalized.split("\\n", -1);
        String last = "";
        for (int i = lines.length - 1; i >= 0; i--) {{
            if (!lines[i].trim().isEmpty()) {{
                last = lines[i].trim();
                break;
            }}
        }}
        String type = "PythonError";
        String message = last;
        int colon = last.indexOf(':');
        if (colon > 0) {{
            String candidate = last.substring(0, colon).trim();
            if (candidate.matches("[A-Za-z_][A-Za-z0-9_.]*")) {{
                type = candidate;
                message = last.substring(colon + 1).trim();
            }}
        }}
        int limit = Math.min(lines.length, 40);
        StringBuilder traceback = new StringBuilder();
        for (int i = 0; i < limit; i++) {{
            if (i > 0) {{
                traceback.append('\\n');
            }}
            traceback.append(lines[i]);
        }}
        if (lines.length > limit) {{
            traceback.append("\\n... (trimmed)");
        }}
        if (traceback.length() > 6000) {{
            traceback.setLength(6000);
            traceback.append("\\n... (trimmed)");
        }}
        String trimmed = traceback.toString().trim();
        if (trimmed.isEmpty()) {{
            trimmed = last;
        }}
        return new PymobileException(type, message, trimmed, error);
    }}

    private static String buildMessage(String type, String message, String traceback) {{
        String head = message == null || message.isEmpty() ? type : type + ": " + message;
        if (traceback == null || traceback.isEmpty() || traceback.equals(head)) {{
            return head;
        }}
        return head + "\\n" + traceback;
    }}
}}
'''


def _render_pojo(pojo: PojoModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace};")
    writer.line()
    writer.line("import com.chaquo.python.PyObject;")
    writer.line()
    writer.line("import java.util.ArrayList;")
    writer.line("import java.util.Arrays;")
    writer.line("import java.util.HashMap;")
    writer.line("import java.util.List;")
    writer.line("import java.util.Map;")
    writer.line("import java.util.Objects;")
    writer.line()
    writer.line("/** Generated by pymobile from dataclass %s.%s. Do not edit. */" % (pojo.module, pojo.name))
    writer.begin(f"public final class {pojo.name} {{")
    for field in pojo.fields:
        writer.line(f"private final {_java_type(field.type)} {field.java_name};")
    writer.line()
    ctor_params = ", ".join(f"{_java_type(field.type)} {field.java_name}" for field in pojo.fields)
    writer.begin(f"public {pojo.name}({ctor_params}) {{")
    for field in pojo.fields:
        writer.line(f"this.{field.java_name} = {field.java_name};")
    writer.end("}")
    for field in pojo.fields:
        writer.line()
        writer.begin(f"public {_java_type(field.type)} {field.getter}() {{")
        writer.line(f"return {field.java_name};")
        writer.end("}")
    writer.line()
    writer.begin("@Override public boolean equals(Object other) {")
    writer.line("if (this == other) {")
    writer.line("    return true;")
    writer.line("}")
    writer.line(f"if (!(other instanceof {pojo.name})) {{")
    writer.line("    return false;")
    writer.line("}")
    writer.line(f"{pojo.name} that = ({pojo.name}) other;")
    if pojo.fields:
        conditions = []
        for field in pojo.fields:
            name = field.java_name
            if field.type.kind == "bytes":
                conditions.append(f"Arrays.equals(this.{name}, that.{name})")
            elif field.type.kind in ("bool", "int", "float") and field.type.kind != "optional":
                conditions.append(f"this.{name} == that.{name}")
            else:
                conditions.append(f"Objects.equals(this.{name}, that.{name})")
        writer.line("return " + " && ".join(conditions) + ";")
    else:
        writer.line("return true;")
    writer.end("}")
    writer.line()
    writer.begin("@Override public int hashCode() {")
    if pojo.fields:
        args = []
        for field in pojo.fields:
            if field.type.kind == "bytes":
                args.append(f"Arrays.hashCode({field.java_name})")
            elif field.type.kind in ("bool", "int", "float") and field.type.kind != "optional":
                args.append(f"Long.hashCode({field.java_name})" if field.type.kind == "int" else (
                    f"Double.hashCode({field.java_name})" if field.type.kind == "float" else f"Boolean.hashCode({field.java_name})"
                ))
            else:
                args.append(f"Objects.hashCode({field.java_name})")
        if len(args) == 1:
            writer.line(f"return {args[0]};")
        else:
            writer.line("return Objects.hash(" + ", ".join(args) + ");")
    else:
        writer.line("return 0;")
    writer.end("}")
    writer.line()
    writer.begin("@Override public String toString() {")
    pieces = [f'"{pojo.name}{{"']
    for index, field in enumerate(pojo.fields):
        prefix = ("" if index == 0 else ", ") + f"{field.python_name}="
        pieces.append(f'"{prefix}" + {field.java_name}')
    pieces.append('"}"')
    writer.line("return " + " + ".join(pieces) + ";")
    writer.end("}")
    writer.line()
    writer.begin(f"static {pojo.name} fromPython(PyObject value) {{")
    args = []
    for field in pojo.fields:
        var = writer.fresh("field")
        _emit_py_to_java(
            writer,
            f'PymobileRuntime.getAttr(value, "{field.python_name}")',
            field.type,
            var,
            context=f"{pojo.module}.{pojo.name}.{field.python_name}",
        )
        args.append(var)
    writer.line(f"return new {pojo.name}({', '.join(args)});")
    writer.end("}")
    writer.line()
    writer.begin("PyObject toPython() {")
    writer.line(f'PyObject cls = PymobileRuntime.getClass("{pojo.module}", "{pojo.name}");')
    args = []
    for field in pojo.fields:
        var = writer.fresh("field")
        _emit_java_to_py(
            writer,
            field.java_name,
            field.type,
            var,
            context=f"{pojo.module}.{pojo.name}.{field.python_name}",
        )
        args.append(var)
    writer.line(f"return cls.call({', '.join(args)});")
    writer.end("}")
    writer.end("}")
    return writer.render()


def _render_enum(enum: EnumModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace};")
    writer.line()
    writer.line("import com.chaquo.python.PyObject;")
    writer.line()
    writer.line(f"/** Generated by pymobile from enum {enum.module}.{enum.name}. Do not edit. */")
    writer.begin(f"public enum {enum.name} {{")
    for index, member in enumerate(enum.members):
        suffix = ";" if index == len(enum.members) - 1 else ","
        writer.line(member + suffix)
    writer.line()
    writer.begin(f"static {enum.name} fromPython(PyObject value) {{")
    writer.line('String member = PymobileRuntime.getAttr(value, "name").toString();')
    writer.begin(f"for ({enum.name} candidate : values()) {{")
    writer.line("if (candidate.name().equals(member)) {")
    writer.line("    return candidate;")
    writer.line("}")
    writer.end("}")
    writer.line(f'throw new IllegalArgumentException("unknown {enum.name} member: " + member);')
    writer.end("}")
    writer.line()
    writer.begin("PyObject toPython() {")
    writer.line(f'return PymobileRuntime.enumMember("{enum.module}", "{enum.name}", name());')
    writer.end("}")
    writer.end("}")
    return writer.render()


def _render_callback(callback: CallbackModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace};")
    writer.line()
    writer.line("/** Generated by pymobile from a Python Callable annotation. Do not edit. */")
    writer.line("@FunctionalInterface")
    writer.begin(f"public interface {callback.name} {{")
    args = ", ".join(
        f"{_java_type(param)} arg{index}" for index, param in enumerate(callback.params)
    )
    writer.line(f"{_java_type(callback.returns)} call({args});")
    writer.end("}")
    return writer.render()


def _render_call(
    writer: _Writer,
    *,
    call_expr: str,
    returns: TypeRef,
    context: str,
) -> None:
    """Emit a Python call inside a try block and convert/return the result."""
    if returns.kind == "none":
        writer.line(call_expr + ";")
        writer.line("return;")
        return
    result = writer.fresh("result")
    writer.line(f"PyObject {result} = {call_expr};")
    converted = writer.fresh("value")
    _emit_py_to_java(writer, result, returns, converted, boxed=False, context=context)
    writer.line(f"return {converted};")


def _render_client_method(
    writer: _Writer, function: FunctionModel, namespace: str, runtime: str = "chaquopy"
) -> None:
    params = ", ".join(f"{_java_type(param.type)} {param.java_name}" for param in function.params)
    writer.begin(f"public static {_java_type(function.returns)} {function.java_name}({params}) {{")
    if runtime == "jni":
        writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
    writer.line("PymobileRuntime.ensureStarted();")
    writer.begin("try {")
    writer.line(
        f'PyObject function = PymobileRuntime.getAttr(PymobileRuntime.module("{function.module}"), '
        f'"{function.python_name}");'
    )
    py_args: list[str] = []
    for param in function.params:
        var = writer.fresh("pyArg")
        _emit_java_to_py(
            writer,
            param.java_name,
            param.type,
            var,
            context=f"{function.module}.{function.python_name}",
        )
        py_args.append(var)
    call_expr = f"function.call({', '.join(py_args)})"
    _render_call(
        writer,
        call_expr=call_expr,
        returns=function.returns,
        context=f"{function.module}.{function.python_name}",
    )
    writer.end("} catch (PyException e) {")
    writer.level += 1
    writer.line(f'throw PymobileException.from(e, "{function.module}.{function.python_name}");')
    writer.level -= 1
    writer.end("}")
    if runtime == "jni":
        writer.end("}")
    writer.end("}")
    writer.line()
    # CompletableFuture wrapper.
    async_return = _java_type(function.returns, boxed=True) if function.returns.kind != "none" else "Void"
    writer.begin(f"public static CompletableFuture<{async_return}> {function.java_name}Async({params}) {{")
    args = ", ".join(param.java_name for param in function.params)
    if function.returns.kind == "none":
        writer.line(
            f"return PymobileRuntime.<Void>async(() -> {{ {function.java_name}({args}); return null; }});"
        )
    else:
        writer.line(
            f"return PymobileRuntime.<{async_return}>async(() -> {function.java_name}({args}));"
        )
    writer.end("}")
    writer.line()


def _render_client(model: BindingModel, namespace: str, runtime: str = "chaquopy") -> str:
    writer = _Writer()
    writer.line(f"package {namespace};")
    writer.line()
    writer.line("import android.content.Context;")
    writer.line()
    writer.line("import com.chaquo.python.PyException;")
    writer.line("import com.chaquo.python.PyObject;")
    writer.line()
    writer.line("import java.util.ArrayList;")
    writer.line("import java.util.HashMap;")
    writer.line("import java.util.List;")
    writer.line("import java.util.Map;")
    writer.line("import java.util.concurrent.CompletableFuture;")
    writer.line()
    writer.line("/** Generated by pymobile typed bindings. Do not edit. */")
    writer.begin(f"public final class {model.client_class} {{")
    writer.line(f"private {model.client_class}() {{}}")
    writer.line()
    writer.begin("public static void initialize(Context context) {")
    writer.line("PymobileRuntime.initialize(context);")
    writer.end("}")
    writer.line()
    writer.begin("public static boolean isInitialized() {")
    writer.line("return PymobileRuntime.isStarted();")
    writer.end("}")
    writer.line()
    writer.begin("public static void setHandleDebug(boolean enabled) {")
    writer.line("PymobileHandles.setDebug(enabled);")
    writer.end("}")
    writer.line()
    writer.begin("public static int openHandleCount() {")
    writer.line("return PymobileHandles.openCount();")
    writer.end("}")
    writer.line()
    writer.begin("public static String dumpOpenHandles() {")
    writer.line("return PymobileHandles.dumpLeaks();")
    writer.end("}")
    writer.line()
    for function in model.functions:
        _render_client_method(writer, function, namespace, runtime)
    writer.end("}")
    return writer.render()


def _render_handle(handle: HandleModel, namespace: str, runtime: str = "chaquopy") -> str:
    writer = _Writer()
    writer.line(f"package {namespace};")
    writer.line()
    writer.line("import com.chaquo.python.PyException;")
    writer.line("import com.chaquo.python.PyObject;")
    writer.line()
    writer.line("import java.util.ArrayList;")
    writer.line("import java.util.HashMap;")
    writer.line("import java.util.List;")
    writer.line("import java.util.Map;")
    writer.line("import java.util.concurrent.CompletableFuture;")
    writer.line()
    writer.line(f"/** Generated by pymobile from class {handle.module}.{handle.name}. Do not edit. */")
    writer.begin(f"public final class {handle.name} implements AutoCloseable {{")
    writer.line("private final long handle;")
    writer.line("private volatile boolean closed;")
    writer.line()
    ctor_params = ", ".join(f"{_java_type(param.type)} {param.java_name}" for param in handle.init_params)
    writer.begin(f"public {handle.name}({ctor_params}) {{")
    if runtime == "jni":
        writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
    writer.line("PymobileRuntime.ensureStarted();")
    writer.begin("try {")
    writer.line(f'PyObject cls = PymobileRuntime.getClass("{handle.module}", "{handle.name}");')
    py_args: list[str] = []
    for param in handle.init_params:
        var = writer.fresh("pyArg")
        _emit_java_to_py(
            writer,
            param.java_name,
            param.type,
            var,
            context=f"{handle.module}.{handle.name}.__init__",
        )
        py_args.append(var)
    writer.line(f"PyObject instance = cls.call({', '.join(py_args)});")
    writer.line(f'this.handle = PymobileHandles.register(instance, "{handle.module}.{handle.name}");')
    writer.end("} catch (PyException e) {")
    writer.level += 1
    writer.line(f'throw PymobileException.from(e, "{handle.module}.{handle.name}.__init__");')
    writer.level -= 1
    writer.end("}")
    if runtime == "jni":
        writer.end("}")
    writer.end("}")
    writer.line()
    writer.begin(f"private {handle.name}(long handle) {{")
    writer.line("this.handle = handle;")
    writer.end("}")
    writer.line()
    writer.begin(f"static {handle.name} fromPython(PyObject value) {{")
    writer.line(
        f'return new {handle.name}(PymobileHandles.register(value, "{handle.module}.{handle.name}"));'
    )
    writer.end("}")
    writer.line()
    writer.begin("PyObject pythonObject() {")
    writer.begin("if (closed) {")
    writer.line(f'throw new IllegalStateException("{handle.name} is closed");')
    writer.end("}")
    writer.line("return PymobileHandles.acquire(handle);")
    writer.end("}")
    writer.line()
    for method in handle.methods:
        params = ", ".join(f"{_java_type(param.type)} {param.java_name}" for param in method.params)
        writer.begin(f"public {_java_type(method.returns)} {method.java_name}({params}) {{")
        if runtime == "jni":
            writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
        writer.line("PyObject target = pythonObject();")
        writer.begin("try {")
        py_args: list[str] = []
        for param in method.params:
            var = writer.fresh("pyArg")
            _emit_java_to_py(
                writer,
                param.java_name,
                param.type,
                var,
                context=f"{handle.module}.{handle.name}.{method.python_name}",
            )
            py_args.append(var)
        call_expr = f'target.callAttr("{method.python_name}"{", " if py_args else ""}{", ".join(py_args)})'
        _render_call(
            writer,
            call_expr=call_expr,
            returns=method.returns,
            context=f"{handle.module}.{handle.name}.{method.python_name}",
        )
        writer.end("} catch (PyException e) {")
        writer.level += 1
        writer.line(
            f'throw PymobileException.from(e, "{handle.module}.{handle.name}.{method.python_name}");'
        )
        writer.level -= 1
        writer.end("}")
        if runtime == "jni":
            writer.end("}")
        writer.end("}")
        writer.line()
        async_return = _java_type(method.returns, boxed=True) if method.returns.kind != "none" else "Void"
        writer.begin(f"public CompletableFuture<{async_return}> {method.java_name}Async({params}) {{")
        args = ", ".join(param.java_name for param in method.params)
        if method.returns.kind == "none":
            writer.line(
                f"return PymobileRuntime.<Void>async(() -> {{ {method.java_name}({args}); return null; }});"
            )
        else:
            writer.line(
                f"return PymobileRuntime.<{async_return}>async(() -> {method.java_name}({args}));"
            )
        writer.end("}")
        writer.line()
    for prop in handle.properties:
        writer.begin(f"public {_java_type(prop.type)} {prop.getter}() {{")
        if runtime == "jni":
            writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
        writer.line("PyObject target = pythonObject();")
        writer.begin("try {")
        writer.line(f'PyObject value = PymobileRuntime.getAttr(target, "{prop.python_name}");')
        converted = writer.fresh("value")
        _emit_py_to_java(
            writer,
            "value",
            prop.type,
            converted,
            context=f"{handle.module}.{handle.name}.{prop.python_name}",
        )
        writer.line(f"return {converted};")
        writer.end("} catch (PyException e) {")
        writer.level += 1
        writer.line(
            f'throw PymobileException.from(e, "{handle.module}.{handle.name}.{prop.python_name}");'
        )
        writer.level -= 1
        writer.end("}")
        if runtime == "jni":
            writer.end("}")
        writer.end("}")
        writer.line()
        if prop.setter is not None:
            writer.begin(f"public void {prop.setter}({_java_type(prop.type)} value) {{")
            if runtime == "jni":
                writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
            writer.line("PyObject target = pythonObject();")
            writer.begin("try {")
            py_value = writer.fresh("pyValue")
            _emit_java_to_py(
                writer,
                "value",
                prop.type,
                py_value,
                context=f"{handle.module}.{handle.name}.{prop.python_name}",
            )
            writer.line(f'PymobileRuntime.setAttr(target, "{prop.python_name}", {py_value});')
            writer.end("} catch (PyException e) {")
            writer.level += 1
            writer.line(
                f'throw PymobileException.from(e, "{handle.module}.{handle.name}.{prop.python_name}");'
            )
            writer.level -= 1
            writer.end("}")
            if runtime == "jni":
                writer.end("}")
            writer.end("}")
            writer.line()
    writer.begin("@Override public void close() {")
    if runtime == "jni":
        writer.begin("try (PymobileScope scope = PymobileScope.open()) {")
    writer.begin("if (closed) {")
    writer.line("return;")
    writer.end("}")
    writer.line("closed = true;")
    writer.begin("try {")
    if handle.has_close:
        writer.line("PyObject target = PymobileHandles.acquire(handle);")
        writer.begin('if (PymobileRuntime.hasAttr(target, "close")) {')
        writer.line('target.callAttr("close");')
        writer.end("}")
    writer.end("} catch (PyException e) {")
    writer.level += 1
    writer.line(
        f'throw PymobileException.from(e, "{handle.module}.{handle.name}.close");'
    )
    writer.level -= 1
    writer.end("} finally {")
    writer.level += 1
    writer.line("PymobileHandles.release(handle);")
    writer.level -= 1
    writer.end("}")
    if runtime == "jni":
        writer.end("}")
    writer.end("}")
    writer.end("}")
    return writer.render()


def _render_runtime_jni(namespace: str, client_class: str) -> str:
    return f"""package {namespace};

import android.content.Context;
import android.content.pm.ApplicationInfo;

import io.github.intersetwq.pymobile.runtime.PymobileBridge;
import io.github.intersetwq.pymobile.runtime.PymobileObject;

import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Supplier;

/** Generated by pymobile. Do not edit. */
final class PymobileRuntime {{
    private static final Map<String, PymobileObject> MODULES = new ConcurrentHashMap<>();
    private static final ExecutorService EXECUTOR = Executors.newCachedThreadPool(runnable -> {{
        Thread thread = new Thread(runnable, "pymobile-call");
        thread.setDaemon(true);
        return thread;
    }});
    private static volatile PymobileObject helper;
    private static volatile PymobileObject noneValue;

    private PymobileRuntime() {{}}

    static synchronized void initialize(Context context) {{
        if (context == null) {{
            throw new IllegalArgumentException("context is required");
        }}
        Context application = context.getApplicationContext();
        PymobileBridge.initialize(application);
        boolean debuggable =
                (application.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        PymobileHandles.setDebug(debuggable);
    }}

    static boolean isStarted() {{
        return PymobileBridge.isStarted();
    }}

    static void ensureStarted() {{
        PymobileBridge.ensureStarted();
    }}

    private static PymobileObject helper() {{
        ensureStarted();
        PymobileObject value = helper;
        if (value == null) {{
            synchronized (PymobileRuntime.class) {{
                value = helper;
                if (value == null) {{
                    value = module("_pymobile_runtime");
                    helper = value;
                }}
            }}
        }}
        return value;
    }}

    static PymobileObject module(String name) {{
        ensureStarted();
        PymobileObject existing = MODULES.get(name);
        if (existing != null) {{
            return existing;
        }}
        PymobileObject loaded = PymobileBridge.module(name).persist();
        PymobileObject raced = MODULES.putIfAbsent(name, loaded);
        return raced != null ? raced : loaded;
    }}

    static PymobileObject getAttr(PymobileObject target, String name) {{
        return helper().callAttr("get_attr", target, name);
    }}

    static void setAttr(PymobileObject target, String name, Object value) {{
        helper().callAttr("set_attr", target, name, value);
    }}

    static boolean hasAttr(PymobileObject target, String name) {{
        return helper().callAttr("has_attr", target, name).toBoolean();
    }}

    static boolean isNone(PymobileObject value) {{
        return value.isNone();
    }}

    static PymobileObject none() {{
        PymobileObject value = noneValue;
        if (value == null) {{
            synchronized (PymobileRuntime.class) {{
                value = noneValue;
                if (value == null) {{
                    value = PymobileBridge.none().persist();
                    noneValue = value;
                }}
            }}
        }}
        return value;
    }}

    static PymobileObject newList() {{
        return PymobileBridge.newList();
    }}

    static PymobileObject newDict() {{
        return PymobileBridge.newDict();
    }}

    static PymobileObject getClass(String moduleName, String className) {{
        return PymobileBridge.getClass(moduleName, className);
    }}

    static PymobileObject enumMember(String moduleName, String enumName, String member) {{
        return PymobileBridge.enumMember(moduleName, enumName, member);
    }}

    static PymobileObject wrapCallback(Object callback, String method) {{
        return PymobileBridge.wrapCallback(callback, method);
    }}

    static PymobileObject toPythonBytes(byte[] value) {{
        return PymobileBridge.fromBytes(value);
    }}

    static byte[] fromPythonBytes(PymobileObject value) {{
        return PymobileBridge.toBytes(value);
    }}

    static PymobileObject persist(PymobileObject value) {{
        return value.persist();
    }}

    static <T> CompletableFuture<T> async(Supplier<T> supplier) {{
        CompletableFuture<T> future = new CompletableFuture<>();
        EXECUTOR.execute(() -> {{
            try {{
                future.complete(supplier.get());
            }} catch (Throwable error) {{
                future.completeExceptionally(error);
            }}
        }});
        return future;
    }}
}}
"""


def generate_bindings(
    config: ProjectConfig,
    shared_runtime: dict | None = None,
    runtime: str = "chaquopy",
) -> dict[str, str]:
    """Parse ``[bind]`` exports and return generated Java files keyed by filename."""
    if runtime not in ("chaquopy", "jni"):
        raise ValueError(f"unsupported bindings runtime: {runtime}")
    if not config.bind.exports:
        return {}
    parser = _Parser(config)
    model = parser.parse_exports(config.bind.exports)
    namespace = config.android.namespace
    global _ACTIVE_RUNTIME
    previous_runtime = _ACTIVE_RUNTIME
    _ACTIVE_RUNTIME = runtime
    try:
        if runtime == "jni":
            runtime_source = _render_runtime_jni(namespace, model.client_class)
        else:
            runtime_source = _render_runtime(namespace, model.client_class, shared_runtime)
        files: dict[str, str] = {
            "PymobileRuntime.java": runtime_source,
            "PymobileHandles.java": _render_handles(namespace),
            "PymobileException.java": _render_exception(namespace),
            f"{model.client_class}.java": _render_client(model, namespace, runtime),
        }
        for pojo in model.pojos:
            files[f"{pojo.name}.java"] = _render_pojo(pojo, namespace)
        for enum in model.enums:
            files[f"{enum.name}.java"] = _render_enum(enum, namespace)
        for callback in model.callbacks:
            files[f"{callback.name}.java"] = _render_callback(callback, namespace)
        for handle in model.handles:
            files[f"{handle.name}.java"] = _render_handle(handle, namespace, runtime)
    finally:
        _ACTIVE_RUNTIME = previous_runtime
    if runtime == "jni":
        converted: dict[str, str] = {}
        for name, source in files.items():
            if name == "PymobileRuntime.java":
                converted[name] = source
                continue
            source = source.replace(
                "import com.chaquo.python.PyObject;",
                "import io.github.intersetwq.pymobile.runtime.PymobileObject;",
            )
            source = source.replace(
                "import com.chaquo.python.PyException;",
                "import io.github.intersetwq.pymobile.runtime.PyException;",
            )
            source = source.replace("PyObject", "PymobileObject")
            if "import io.github.intersetwq.pymobile.runtime.PymobileObject;" in source:
                source = source.replace(
                    "import io.github.intersetwq.pymobile.runtime.PymobileObject;",
                    "import io.github.intersetwq.pymobile.runtime.PymobileObject;\n"
                    "import io.github.intersetwq.pymobile.runtime.PymobileScope;",
                )
            source = re.sub(
                r"final PymobileObject (\w+) = (\w+);",
                r"final PymobileObject \1 = PymobileRuntime.persist(\2);",
                source,
            )
            source = source.replace(
                "static long register(PymobileObject object, String typeName) {\n"
                "        long id = NEXT_ID.incrementAndGet();",
                "static long register(PymobileObject object, String typeName) {\n"
                "        object.persist();\n"
                "        long id = NEXT_ID.incrementAndGet();",
            )
            converted[name] = source
        files = converted
    return files
