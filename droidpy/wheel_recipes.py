"""Recipe loading and validation for ``droidpy wheel``.

A recipe is a ``recipe.toml`` file inside a directory, usually
``recipes/<name>/recipe.toml``.  Two kinds of recipes exist:

* ``kind = "python"`` builds a Python wheel for one or more CPython
  major.minor versions and Android ABIs.
* ``kind = "library"`` builds a native static library (plus headers) from
  source into a per-ABI sysroot used as a dependency of Python recipes.

The loader is pure stdlib so it also works under the host Python used for
unit tests and under build-machine Pythons.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_ABIS = ("arm64-v8a", "x86_64")
#: Python major.minor versions the wheel builder knows how to target.
SUPPORTED_PYTHON_VERSIONS = ("3.13", "3.14")
PYTHON_BACKENDS = ("maturin", "setuptools")
LIBRARY_BACKENDS = ("cmake", "autotools", "openssl")
RECIPE_FILENAME = "recipe.toml"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+!_-]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class RecipeError(Exception):
    """Raised when a recipe file is missing or invalid."""


@dataclass(frozen=True)
class Recipe:
    root: Path
    name: str
    version: str
    kind: str = "python"
    source: str = "pypi"
    sha256: str | None = None
    build_backend: str = "setuptools"
    python_versions: tuple[str, ...] = ("3.14",)
    abis: tuple[str, ...] = SUPPORTED_ABIS
    min_sdk: int = 24
    deps: tuple[str, ...] = ()
    patches: tuple[Path, ...] = ()
    build_requires: tuple[str, ...] = ("setuptools>=68", "wheel")
    build_args: tuple[str, ...] = ()
    cmake_args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    test_import: str | None = None

    @property
    def slug(self) -> str:
        return f"{self.name}-{self.version}"

    @property
    def path(self) -> Path:
        return self.root / RECIPE_FILENAME


def _require_string(table: dict, key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RecipeError(f"{where}: {key} must be a non-empty string")
    return value.strip()


def _optional_string(table: dict, key: str, where: str) -> str | None:
    value = table.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RecipeError(f"{where}: {key} must be a non-empty string")
    return value.strip()


def _string_list(table: dict, key: str, where: str) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise RecipeError(f"{where}: {key} must be a list of non-empty strings")
    return tuple(item.strip() for item in value)


def _patch_list(recipe_root: Path, table: dict, where: str) -> tuple[Path, ...]:
    raw = table.get("patches", [])
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not all(isinstance(item, str) and item.strip() for item in raw):
        raise RecipeError(f"{where}: patches must be a list of relative file paths")
    patches: list[Path] = []
    for item in raw:
        path = (recipe_root / item).resolve()
        if not path.is_file():
            raise RecipeError(f"{where}: patch script not found: {path}")
        patches.append(path)
    return tuple(patches)


def load_recipe(path: str | Path) -> Recipe:
    """Load a recipe from a directory containing ``recipe.toml`` or the file itself."""
    source = Path(path).expanduser()
    if source.is_dir():
        recipe_root = source.resolve()
        recipe_file = recipe_root / RECIPE_FILENAME
    else:
        recipe_file = source.resolve()
        recipe_root = recipe_file.parent
    if not recipe_file.is_file():
        raise RecipeError(f"recipe file not found: {recipe_file}")
    where = str(recipe_file)
    try:
        with recipe_file.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise RecipeError(f"{where}: invalid TOML: {exc}") from exc
    table = data.get("recipe")
    if not isinstance(table, dict):
        raise RecipeError(f"{where}: missing [recipe] table")
    name = _require_string(table, "name", where)
    if not _NAME_RE.match(name):
        raise RecipeError(f"{where}: invalid recipe name {name!r}")
    version = _require_string(table, "version", where)
    if not _VERSION_RE.match(version):
        raise RecipeError(f"{where}: invalid recipe version {version!r}")
    kind = _optional_string(table, "kind", where) or "python"
    if kind not in ("python", "library"):
        raise RecipeError(f"{where}: kind must be 'python' or 'library'")

    source_value = _optional_string(table, "source", where) or "pypi"
    if kind == "library" and source_value == "pypi":
        raise RecipeError(f"{where}: library recipes need a source URL or path")
    if source_value != "pypi" and not (
        source_value.startswith(("http://", "https://"))
        or (recipe_root / source_value).exists()
    ):
        raise RecipeError(
            f"{where}: source must be 'pypi', an http(s) URL, or an existing local path"
        )
    sha256 = _optional_string(table, "sha256", where)
    if sha256 is not None and not _SHA256_RE.match(sha256.lower()):
        raise RecipeError(f"{where}: sha256 must be 64 hex characters")
    if sha256:
        sha256 = sha256.lower()

    backend = _optional_string(table, "build-backend", where)
    if backend is None:
        backend = "setuptools" if kind == "python" else "cmake"
    allowed = PYTHON_BACKENDS if kind == "python" else LIBRARY_BACKENDS
    if backend not in allowed:
        raise RecipeError(
            f"{where}: build-backend for {kind} recipes must be one of: {', '.join(allowed)}"
        )

    raw_py = table.get("python-versions")
    if kind == "python":
        if raw_py is None:
            raw_py = ["3.14"]
    elif raw_py is None:
        raw_py = []
    if not isinstance(raw_py, list) or not all(isinstance(item, str) for item in raw_py):
        raise RecipeError(f"{where}: python-versions must be a list of strings")
    python_versions: list[str] = []
    for item in raw_py:
        if item not in SUPPORTED_PYTHON_VERSIONS:
            raise RecipeError(
                f"{where}: unsupported Python version {item!r}; "
                f"supported: {', '.join(SUPPORTED_PYTHON_VERSIONS)}"
            )
        if item not in python_versions:
            python_versions.append(item)
    if kind == "python" and not python_versions:
        raise RecipeError(f"{where}: python recipes need at least one python-versions entry")

    raw_abis = table.get("abis", list(SUPPORTED_ABIS))
    if not isinstance(raw_abis, list) or not raw_abis:
        raise RecipeError(f"{where}: abis must be a non-empty list")
    abis: list[str] = []
    for abi in raw_abis:
        if not isinstance(abi, str) or abi not in SUPPORTED_ABIS:
            raise RecipeError(
                f"{where}: unsupported ABI {abi!r}; supported: {', '.join(SUPPORTED_ABIS)}"
            )
        if abi not in abis:
            abis.append(abi)

    min_sdk = table.get("min-sdk", 24)
    if not isinstance(min_sdk, int) or isinstance(min_sdk, bool) or min_sdk < 24:
        raise RecipeError(f"{where}: min-sdk must be an integer >= 24")

    deps = _string_list(table, "deps", where)
    for dep in deps:
        if not _NAME_RE.match(dep):
            raise RecipeError(f"{where}: invalid dependency recipe name {dep!r}")

    patches = _patch_list(recipe_root, table, where)
    build_requires = _string_list(table, "build-requires", where) or (
        "setuptools>=68",
        "wheel",
    )
    build_args = _string_list(table, "build-args", where)
    cmake_args = _string_list(table, "cmake-args", where)
    env_table = data.get("env", {})
    if not isinstance(env_table, dict):
        raise RecipeError(f"{where}: [env] must be a table")
    env: dict[str, str] = {}
    for key, value in env_table.items():
        if not isinstance(key, str) or not _ENV_KEY_RE.match(key):
            raise RecipeError(f"{where}: invalid [env] key {key!r}")
        if not isinstance(value, str):
            raise RecipeError(f"{where}: [env] {key} must be a string")
        env[key] = value

    test_import = _optional_string(table, "test-import", where)
    if test_import is not None and not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", test_import):
        raise RecipeError(f"{where}: test-import must be a dotted Python module name")

    return Recipe(
        root=recipe_root,
        name=name,
        version=version,
        kind=kind,
        source=source_value,
        sha256=sha256,
        build_backend=backend,
        python_versions=tuple(python_versions),
        abis=tuple(abis),
        min_sdk=min_sdk,
        deps=deps,
        patches=patches,
        build_requires=build_requires,
        build_args=build_args,
        cmake_args=cmake_args,
        env=env,
        test_import=test_import,
    )


def recipes_dir(start: str | Path | None = None) -> Path:
    """Return the recipe directory to resolve names against.

    ``DROIDPY_RECIPES_DIR`` wins, then ``recipes/`` under the current
    directory, then the repository root next to the ``droidpy`` package.
    """
    import os

    override = os.environ.get("DROIDPY_RECIPES_DIR")
    if override:
        return Path(override).expanduser().resolve()
    cwd = Path.cwd() if start is None else Path(start)
    candidate = (cwd / "recipes").resolve()
    if candidate.is_dir():
        return candidate
    return (Path(__file__).resolve().parents[1] / "recipes").resolve()


def find_recipe(name_or_path: str, *, recipes_root: str | Path | None = None) -> Recipe:
    """Resolve a recipe by directory name or by explicit recipe path."""
    candidate = Path(name_or_path).expanduser()
    if candidate.exists() or candidate.suffix == ".toml" or "/" in name_or_path:
        return load_recipe(candidate)
    root = Path(recipes_root).resolve() if recipes_root else recipes_dir()
    for directory in (root / name_or_path, root / name_or_path.split("-")[0]):
        if (directory / RECIPE_FILENAME).is_file():
            return load_recipe(directory)
    raise RecipeError(
        f"recipe {name_or_path!r} not found under {root}; "
        "pass a path to a recipe directory or recipe.toml"
    )
