"""Load and validate ``droidpy.toml`` project files."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

CONFIG_FILENAME = "droidpy.toml"
#: Default PEP 503 index consulted when ``[python] bundled_index = true``.
DEFAULT_BUNDLED_INDEX_URL = "https://interset-wq.github.io/droidpy/simple/"
SUPPORTED_PYTHON_VERSIONS = ("3.10", "3.11", "3.12", "3.13", "3.14", "3.15")
#: droidpy ships 64-bit CPython runtimes only.
SUPPORTED_ABIS = ("arm64-v8a", "x86_64")
MIN_SDK_FLOOR = 24

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_CLASS_RE = re.compile(r"^[A-Z][A-Za-z0-9]*$")


class ConfigError(Exception):
    """Raised when a project file is missing or invalid."""


@dataclass(frozen=True)
class ServiceConfig:
    start: str = "start"
    stop: str | None = "stop"
    version: str | None = "version"


@dataclass(frozen=True)
class BindConfig:
    exports: tuple[str, ...] = ()
    client_class: str | None = None
    language: str = "java"


@dataclass(frozen=True)
class ExtrasConfig:
    files: bool = False
    media_store: bool = False
    permissions: bool = False
    foreground_service: bool = False
    recovery: bool = False
    documents: bool = False
    clipboard: bool = False
    notifications: bool = False
    device: bool = False

    @property
    def enabled(self) -> bool:
        return any(
            (
                self.files,
                self.media_store,
                self.permissions,
                self.foreground_service,
                self.recovery,
                self.documents,
                self.clipboard,
                self.notifications,
                self.device,
            )
        )


@dataclass(frozen=True)
class AndroidConfig:
    namespace: str
    java_class: str
    abis: tuple[str, ...] = SUPPORTED_ABIS
    min_sdk: int = MIN_SDK_FLOOR
    compile_sdk: int = 36
    python_version: str = "3.14"
    runtime: str = "droidpy"
    build_python: str | None = None
    extras: ExtrasConfig = field(default_factory=ExtrasConfig)


@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    name: str
    version: str
    module: str
    description: str
    requirements: tuple[str, ...]
    requirements_file: str | None
    wheelhouse: str | None
    service: ServiceConfig
    android: AndroidConfig
    index_url: str | None = None
    extra_index_urls: tuple[str, ...] = ()
    bundled_index: bool = False
    wheel_files: str = "zip"
    stdlib_exclude: tuple[str, ...] = ()
    bind: BindConfig = field(default_factory=BindConfig)

    @property
    def python_root(self) -> Path:
        return self.root / "src"

    @property
    def bind_client_class(self) -> str:
        return self.bind.client_class or (self.android.java_class + "Client")

    @property
    def module_dir(self) -> Path:
        return self.python_root / self.module

    @property
    def class_file(self) -> str:
        """Path of the generated Java class inside ``classes.jar``."""
        return self.android.namespace.replace(".", "/") + "/" + self.android.java_class + ".class"

    @property
    def local_wheels(self) -> tuple[Path, ...]:
        """Absolute paths of local ``.whl`` files listed in requirements."""
        wheels: list[Path] = []
        for requirement in self.requirements:
            if not requirement.endswith(".whl"):
                continue
            path = Path(requirement).expanduser()
            if not path.is_absolute():
                path = self.root / path
            wheels.append(path.resolve())
        return tuple(wheels)

    @property
    def index_requirements(self) -> tuple[str, ...]:
        """Requirements that should be resolved from package indexes."""
        return tuple(item for item in self.requirements if not item.endswith(".whl"))

    @property
    def wheelhouse_dir(self) -> Path | None:
        """Absolute path of the optional local wheelhouse directory."""
        if not self.wheelhouse:
            return None
        path = Path(self.wheelhouse).expanduser()
        if not path.is_absolute():
            path = self.root / path
        return path.resolve()

    @property
    def index_urls(self) -> tuple[str, ...]:
        """PEP 503 indexes consulted before PyPI (URLs or local paths)."""
        urls: list[str] = []
        if self.index_url:
            urls.append(self.index_url)
        for url in self.extra_index_urls:
            if url not in urls:
                urls.append(url)
        if self.bundled_index:
            import os

            bundled = os.environ.get("DROIDPY_BUNDLED_INDEX_URL", DEFAULT_BUNDLED_INDEX_URL)
            if bundled and bundled not in urls:
                urls.append(bundled)
        return tuple(urls)

    def with_abis(self, abis: tuple[str, ...] | None) -> "ProjectConfig":
        if not abis:
            return self
        return replace(self, android=replace(self.android, abis=abis))


def pascal_case(name: str) -> str:
    """Turn ``hello_core`` or ``hello-core`` into ``HelloCore``."""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", name) if part]
    if not parts:
        raise ConfigError(f"cannot derive a Java class name from {name!r}")
    return "".join(part[:1].upper() + part[1:] for part in parts)


def parse_abis(value: str) -> tuple[str, ...]:
    """Parse a comma-separated ABI list from the command line."""
    abis: list[str] = []
    for raw in value.split(","):
        abi = raw.strip()
        if not abi:
            continue
        if abi not in SUPPORTED_ABIS:
            raise ConfigError(
                f"unsupported ABI {abi!r}; supported ABIs are: {', '.join(SUPPORTED_ABIS)}"
            )
        if abi not in abis:
            abis.append(abi)
    if not abis:
        raise ConfigError("at least one ABI is required")
    return tuple(abis)


def _require_table(data: dict, name: str, *, optional: bool = False) -> dict:
    value = data.get(name)
    if value is None:
        if optional:
            return {}
        raise ConfigError(f"missing [{name}] section in {CONFIG_FILENAME}")
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _require_string(table: dict, key: str, table_name: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[{table_name}] {key} must be a non-empty string")
    return value.strip()


def _optional_identifier(table: dict, key: str, table_name: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not _IDENTIFIER_RE.match(value):
        raise ConfigError(f"[{table_name}] {key} must be a valid Python identifier")
    return value


def load_config(project_dir: str | Path) -> ProjectConfig:
    root = Path(project_dir).expanduser().resolve()
    config_path = root / CONFIG_FILENAME
    if not config_path.is_file():
        raise ConfigError(
            f"{config_path} not found; run droidpy from a project directory containing {CONFIG_FILENAME}"
        )
    try:
        with config_path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{config_path}: invalid TOML: {exc}") from exc

    package = _require_table(data, "package")
    name = _require_string(package, "name", "package")
    if not _NAME_RE.match(name):
        raise ConfigError("[package] name may only contain letters, digits, '_', '-' and '.'")
    version = _require_string(package, "version", "package")
    module = _require_string(package, "module", "package")
    if not _IDENTIFIER_RE.match(module):
        raise ConfigError("[package] module must be a valid Python identifier")
    description = str(package.get("description", "")).strip()

    python_table = _require_table(data, "python", optional=True)
    raw_requirements = python_table.get("requirements", [])
    if not isinstance(raw_requirements, list) or not all(
        isinstance(item, str) and item.strip() for item in raw_requirements
    ):
        raise ConfigError("[python] requirements must be a list of non-empty strings")
    requirements = tuple(item.strip() for item in raw_requirements)
    requirements_file = python_table.get("requirements_file")
    if requirements_file is not None:
        if not isinstance(requirements_file, str) or not requirements_file.strip():
            raise ConfigError("[python] requirements_file must be a non-empty string")
        requirements_file = requirements_file.strip()
        if not (root / requirements_file).is_file():
            raise ConfigError(f"[python] requirements_file not found: {root / requirements_file}")
    wheelhouse = python_table.get("wheelhouse")
    if wheelhouse is not None:
        if not isinstance(wheelhouse, str) or not wheelhouse.strip():
            raise ConfigError("[python] wheelhouse must be a non-empty directory path")
        wheelhouse = wheelhouse.strip()
        wheelhouse_path = Path(wheelhouse).expanduser()
        if not wheelhouse_path.is_absolute():
            wheelhouse_path = root / wheelhouse_path
        if not wheelhouse_path.is_dir():
            raise ConfigError(f"[python] wheelhouse directory not found: {wheelhouse_path}")

    def _index_value(value: object, key: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"[python] {key} must be a non-empty string")
        item = value.strip()
        if item.startswith(("http://", "https://")):
            return item.rstrip("/")
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if not path.is_dir():
            raise ConfigError(f"[python] {key} directory not found: {path}")
        return str(path)

    raw_index_url = python_table.get("index_url")
    index_url = _index_value(raw_index_url, "index_url") if raw_index_url is not None else None
    raw_extra_indexes = python_table.get("extra_index_urls", [])
    if not isinstance(raw_extra_indexes, list):
        raise ConfigError("[python] extra_index_urls must be a list of strings")
    extra_index_urls = tuple(
        _index_value(item, "extra_index_urls") for item in raw_extra_indexes
    )
    bundled_index = python_table.get("bundled_index", False)
    if not isinstance(bundled_index, bool):
        raise ConfigError("[python] bundled_index must be a boolean")
    wheel_files = python_table.get("wheel_files", "zip")
    if wheel_files not in ("zip", "extract"):
        raise ConfigError('[python] wheel_files must be "zip" or "extract"')
    raw_stdlib_exclude = python_table.get("stdlib_exclude", [])
    if not isinstance(raw_stdlib_exclude, list) or not all(
        isinstance(item, str) and item.strip() for item in raw_stdlib_exclude
    ):
        raise ConfigError("[python] stdlib_exclude must be a list of relative module paths")
    reserved_stdlib = {"droidpy_loader.py", "_droidpy_runtime.py"}
    stdlib_exclude: list[str] = []
    for raw in raw_stdlib_exclude:
        stripped = raw.strip()
        if stripped.startswith("/") or "\\" in stripped:
            raise ConfigError(
                f"[python] stdlib_exclude entry {raw!r} must be a safe relative path"
            )
        entry = stripped.rstrip("/")
        parts = entry.split("/")
        if not entry or any(part in ("", ".", "..") for part in parts):
            raise ConfigError(
                f"[python] stdlib_exclude entry {raw!r} must be a safe relative path"
            )
        if entry in reserved_stdlib:
            raise ConfigError(f"[python] stdlib_exclude cannot remove {entry}")
        if entry not in stdlib_exclude:
            stdlib_exclude.append(entry)

    bind_table = _require_table(data, "bind", optional=True)
    raw_exports = bind_table.get("exports", [])
    if not isinstance(raw_exports, list) or not all(
        isinstance(item, str) and item.strip() for item in raw_exports
    ):
        raise ConfigError("[bind] exports must be a list of non-empty strings")
    exports: list[str] = []
    for raw in raw_exports:
        export = raw.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$", export):
            raise ConfigError(
                f"[bind] export {export!r} must be a dotted <module>.<function-or-class> name"
            )
        if export in exports:
            raise ConfigError(f"[bind] duplicate export {export!r}")
        exports.append(export)
    bind_client_class = bind_table.get("client_class")
    if bind_client_class is not None and (
        not isinstance(bind_client_class, str) or not _CLASS_RE.match(bind_client_class)
    ):
        raise ConfigError("[bind] client_class must be an UpperCamelCase Java class name")
    bind_language = bind_table.get("language", "java")
    if bind_language not in ("java", "kotlin", "both"):
        raise ConfigError('[bind] language must be "java", "kotlin" or "both"')

    service_table = _require_table(data, "service", optional=True)
    service = ServiceConfig(
        start=_optional_identifier(service_table, "start", "service") or "start",
        stop=_optional_identifier(service_table, "stop", "service")
        if "stop" in service_table
        else "stop",
        version=_optional_identifier(service_table, "version", "service")
        if "version" in service_table
        else "version",
    )

    android_table = _require_table(data, "android", optional=True)
    namespace = android_table.get("namespace")
    if namespace is None:
        namespace = "io.droidpy." + re.sub(r"[^a-z0-9]", "", name.lower())
    if not isinstance(namespace, str) or not _NAMESPACE_RE.match(namespace):
        raise ConfigError(
            "[android] namespace must be a lower-case Java package with at least two segments"
        )
    java_class = android_table.get("java_class", pascal_case(name))
    if not isinstance(java_class, str) or not _CLASS_RE.match(java_class):
        raise ConfigError("[android] java_class must be an UpperCamelCase Java class name")

    raw_abis = android_table.get("abis", list(SUPPORTED_ABIS))
    if not isinstance(raw_abis, list) or not raw_abis:
        raise ConfigError("[android] abis must be a non-empty list")
    abis: list[str] = []
    for abi in raw_abis:
        if not isinstance(abi, str) or abi not in SUPPORTED_ABIS:
            raise ConfigError(
                f"[android] unsupported ABI {abi!r}; supported ABIs are: {', '.join(SUPPORTED_ABIS)}"
            )
        if abi not in abis:
            abis.append(abi)

    min_sdk = android_table.get("min_sdk", MIN_SDK_FLOOR)
    if not isinstance(min_sdk, int) or isinstance(min_sdk, bool) or min_sdk < MIN_SDK_FLOOR:
        raise ConfigError(f"[android] min_sdk must be an integer >= {MIN_SDK_FLOOR}")
    compile_sdk = android_table.get("compile_sdk", 36)
    if not isinstance(compile_sdk, int) or isinstance(compile_sdk, bool) or compile_sdk < 34:
        raise ConfigError("[android] compile_sdk must be an integer >= 34")
    python_version = android_table.get("python_version", "3.14")
    if python_version not in SUPPORTED_PYTHON_VERSIONS:
        raise ConfigError(
            f"[android] python_version must be one of: {', '.join(SUPPORTED_PYTHON_VERSIONS)}"
        )
    runtime = android_table.get("runtime", "droidpy")
    if runtime != "droidpy":
        raise ConfigError(f'[android] runtime must be "droidpy" (got {runtime!r})')
    build_python = android_table.get("build_python")
    if build_python is not None and (not isinstance(build_python, str) or not build_python.strip()):
        raise ConfigError("[android] build_python must be a non-empty path")
    raw_extras = android_table.get("extras", {})
    if not isinstance(raw_extras, dict):
        raise ConfigError("[android.extras] must be a table")
    allowed_extras = (
        "files",
        "media_store",
        "permissions",
        "foreground_service",
        "recovery",
        "documents",
        "clipboard",
        "notifications",
        "device",
    )
    unknown_extras = sorted(set(raw_extras) - set(allowed_extras))
    if unknown_extras:
        raise ConfigError(
            "[android.extras] unknown key(s): "
            + ", ".join(unknown_extras)
            + "; allowed: "
            + ", ".join(allowed_extras)
        )
    extras: dict[str, bool] = {}
    for key in allowed_extras:
        value = raw_extras.get(key, False)
        if not isinstance(value, bool):
            raise ConfigError(f"[android.extras] {key} must be a boolean")
        extras[key] = value
    extras_config = ExtrasConfig(**extras)

    config = ProjectConfig(
        root=root,
        name=name,
        version=version,
        module=module,
        description=description,
        requirements=requirements,
        requirements_file=requirements_file,
        wheelhouse=wheelhouse,
        service=service,
        index_url=index_url,
        extra_index_urls=extra_index_urls,
        bundled_index=bundled_index,
        wheel_files=wheel_files,
        stdlib_exclude=tuple(stdlib_exclude),
        bind=BindConfig(
            exports=tuple(exports),
            client_class=bind_client_class,
            language=bind_language,
        ),
        android=AndroidConfig(
            namespace=namespace,
            java_class=java_class,
            abis=tuple(abis),
            min_sdk=min_sdk,
            compile_sdk=compile_sdk,
            python_version=python_version,
            runtime=runtime,
            build_python=build_python.strip() if build_python else None,
            extras=extras_config,
        ),
    )
    _validate_sources(config)
    _validate_wheels(config)
    return config


def _validate_wheels(config: ProjectConfig) -> None:
    for wheel in config.local_wheels:
        if not wheel.is_file():
            raise ConfigError(f"[python] local wheel not found: {wheel}")


def _defined_functions(module_dir: Path) -> set[str]:
    import ast

    names: set[str] = set()
    for path in module_dir.rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.add(node.name)
    return names


def _validate_sources(config: ProjectConfig) -> None:
    if not config.module_dir.is_dir():
        raise ConfigError(
            f"Python package directory not found: {config.module_dir} "
            f"(expected src/{config.module}/__init__.py)"
        )
    if not (config.module_dir / "__init__.py").is_file():
        raise ConfigError(f"missing {config.module_dir / '__init__.py'}")
    defined = _defined_functions(config.module_dir)
    required = [("service.start", config.service.start)]
    if config.service.stop is not None:
        required.append(("service.stop", config.service.stop))
    if config.service.version is not None:
        required.append(("service.version", config.service.version))
    missing = [f"{label} '{name}'" for label, name in required if name not in defined]
    if missing:
        raise ConfigError(
            f"missing service functions in src/{config.module}: {', '.join(missing)}. "
            "Define them as top-level functions, or point [service] at the functions you export."
        )
