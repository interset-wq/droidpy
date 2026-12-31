"""Build, verify and index Android Python wheels (``droidpy wheel``)."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .android import BuildError, find_android_sdk
from .config import SUPPORTED_ABIS
from .elf import ELF_MACHINE, ElfError, inspect_elf
from .wheel_recipes import Recipe, RecipeError, find_recipe

PYPI_JSON = "https://pypi.org/pypi/"
PYPI_SIMPLE_DEFAULT = "https://pypi.org/simple"
DEFAULT_PYTHON_MIRROR = "https://mirrors.ustc.edu.cn/python"

#: CPython Android embeddable release per major.minor. The official tarball
#: contains headers, libpython and rewritten per-ABI sysconfig data.
PYTHON_RELEASES = {
    "3.14": "3.14.8",
}

_TRIPLETS = {
    "arm64-v8a": "aarch64-linux-android",
    "x86_64": "x86_64-linux-android",
}
_RUST_TARGETS = {
    "arm64-v8a": "aarch64-linux-android",
    "x86_64": "x86_64-linux-android",
}
_PLATFORM_ABI = {
    "arm64-v8a": "arm64_v8a",
    "x86_64": "x86_64",
}
_PLATFORM_TAG_RE = re.compile(r"^android_(\d+)_(arm64_v8a|x86_64)$")
_WHEEL_RE = re.compile(
    r"^(?P<name>[^-]+)-(?P<version>[^-]+)(?:-(?P<build>\d[^-]*))?"
    r"-(?P<py>[^-]+)-(?P<abi>[^-]+)-(?P<plat>[^-]+)\.whl$"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_SITECUSTOMIZE = '''\
"""droidpy cross-build sysconfig shim (generated)."""
import os
import sysconfig

_prefix = os.environ.get("DROIDPY_TARGET_PREFIX")
if _prefix:
    _pyver = os.environ["DROIDPY_TARGET_PYVER"]
    _platform = os.environ["DROIDPY_TARGET_PLATFORM"]
    _orig_get_paths = sysconfig.get_paths

    def _get_paths(scheme=None, vars=None, expand=True):
        if scheme is None:
            scheme = sysconfig.get_default_scheme()
        paths = _orig_get_paths(scheme, vars, expand)
        include = os.path.join(_prefix, "include", "python" + _pyver)
        stdlib = os.path.join(_prefix, "lib", "python" + _pyver)
        site = os.path.join(stdlib, "site-packages")
        paths["include"] = include
        paths["platinclude"] = include
        paths["stdlib"] = stdlib
        paths["platstdlib"] = stdlib
        paths["purelib"] = site
        paths["platlib"] = site
        paths["scripts"] = os.path.join(_prefix, "bin")
        paths["data"] = _prefix
        paths["headers"] = os.path.join(_prefix, "include")
        return paths

    def _get_path(name, scheme=None, vars=None, expand=True):
        return _get_paths(scheme, vars, expand)[name]

    sysconfig.get_paths = _get_paths
    sysconfig.get_path = _get_path
    sysconfig.get_platform = lambda: _platform
'''


@dataclass(frozen=True)
class Toolchain:
    ndk: Path
    bin_dir: Path
    sdk: Path | None

    def clang(self, abi: str, api: int = 24) -> Path:
        triple = _TRIPLETS[abi]
        return self.bin_dir / f"{triple}{api}-clang"

    def clangxx(self, abi: str, api: int = 24) -> Path:
        return self.clang(abi, api).with_name(self.clang(abi, api).name + "++")

    def tool(self, name: str) -> Path:
        return self.bin_dir / name


def _version_key(path: Path) -> tuple:
    parts = re.findall(r"\d+", path.name)
    return tuple(int(part) for part in parts)


def find_ndk() -> Path:
    override = os.environ.get("ANDROID_NDK_HOME")
    if override:
        ndk = Path(override).expanduser()
        if not ndk.is_dir():
            raise BuildError(f"ANDROID_NDK_HOME does not exist: {ndk}")
        return ndk.resolve()
    sdk = find_android_sdk()
    candidates: list[Path] = []
    if sdk is not None and (sdk / "ndk").is_dir():
        candidates = [p for p in (sdk / "ndk").iterdir() if p.is_dir()]
    if not candidates:
        raise BuildError(
            "Android NDK not found; set ANDROID_NDK_HOME or install an NDK under ANDROID_HOME/ndk"
        )
    return sorted(candidates, key=_version_key)[-1].resolve()


def find_toolchain(abis: tuple[str, ...] | list[str], api: int = 24) -> Toolchain:
    ndk = find_ndk()
    candidates = sorted(ndk.glob("toolchains/llvm/prebuilt/*"))
    if not candidates:
        raise BuildError(f"no prebuilt LLVM toolchain under {ndk}/toolchains/llvm/prebuilt")
    bin_dir = candidates[0] / "bin"
    toolchain = Toolchain(ndk=ndk, bin_dir=bin_dir, sdk=find_android_sdk())
    for abi in abis:
        clang = toolchain.clang(abi, api)
        if not clang.is_file():
            raise BuildError(f"NDK clang wrapper not found: {clang}")
    return toolchain


def _log(message: str) -> None:
    print(message, flush=True)


def _download(url: str, dest: Path, sha256: str | None = None, *, retries: int = 3) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and (not sha256 or _sha256_file(dest) == sha256):
        return dest
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        tmp = dest.with_name(dest.name + f".part{attempt}")
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "droidpy-wheel-builder"})
            with urllib.request.urlopen(request, timeout=180) as response, tmp.open("wb") as handle:
                shutil.copyfileobj(response, handle, length=1 << 16)
            if sha256:
                actual = _sha256_file(tmp)
                if actual != sha256:
                    raise BuildError(
                        f"sha256 mismatch for {url}: expected {sha256}, got {actual}"
                    )
            tmp.replace(dest)
            return dest
        except Exception as error:  # noqa: BLE001 - retry network errors
            last_error = error
            try:
                tmp.unlink()
            except OSError:
                pass
            if attempt < retries:
                time.sleep(attempt)
    raise BuildError(f"failed to download {url}: {last_error}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_archive(archive: Path, destination: Path) -> Path:
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    name = archive.name.lower()
    if name.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar")):
        with tarfile.open(archive) as handle:
            try:
                handle.extractall(destination, filter="data")
            except TypeError:
                handle.extractall(destination)
    elif name.endswith(".zip"):
        with zipfile.ZipFile(archive) as handle:
            handle.extractall(destination)
    else:
        raise BuildError(f"unsupported source archive type: {archive.name}")
    entries = sorted(destination.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return destination


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    verbose: bool = False,
    description: str | None = None,
) -> subprocess.CompletedProcess[str]:
    if description:
        _log(f"==> {description}")
    if verbose:
        _log("    " + " ".join(command))
    completed = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        stdout=None if verbose else subprocess.PIPE,
        stderr=None if verbose else subprocess.STDOUT,
    )
    if completed.returncode != 0:
        output = completed.stdout or ""
        if not verbose and output:
            tail = "\n".join(output.splitlines()[-40:])
            _log(tail)
        raise BuildError(f"command failed ({completed.returncode}): {' '.join(command)}")
    return completed


# ---------------------------------------------------------------------------
# CPython Android prefix and sysconfig shim


def _external_python_prefix(work: Path, version: str, triple: str) -> Path | None:
    env_key = "DROIDPY_PYTHON_PREFIX_" + version.replace(".", "_")
    candidates: list[Path] = []
    if os.environ.get(env_key):
        candidates.append(Path(os.environ[env_key]).expanduser())
    candidates.append(work / "pythons" / f"cpython-{version}-{triple}" / "prefix")
    for candidate in candidates:
        if (candidate / "lib" / f"libpython{version}.so").is_file() and (
            candidate / "include" / f"python{version}" / "Python.h"
        ).is_file():
            return candidate.resolve()
    return None


def ensure_python_prefix(work: Path, version: str, abi: str) -> Path:
    triple = _TRIPLETS[abi]
    external = _external_python_prefix(work, version, triple)
    if external is not None:
        return external
    release = PYTHON_RELEASES.get(version)
    if release is None:
        env_key = "DROIDPY_PYTHON_PREFIX_" + version.replace(".", "_")
        raise BuildError(
            f"no CPython {version} Android prefix is configured. Provide headers and "
            f"libpython{version}.so via {env_key}, or place a prefix at "
            f"{work / 'pythons' / f'cpython-{version}-{triple}' / 'prefix'} "
            "(see docs/wheel-recipes.md for building CPython for Android)."
        )
    base = work / "pythons" / f"python-{release}-{triple}"
    prefix = base / "prefix"
    libpython = prefix / "lib" / f"libpython{version}.so"
    include = prefix / "include" / f"python{version}" / "Python.h"
    if libpython.is_file() and include.is_file():
        return prefix
    mirror = os.environ.get("DROIDPY_PYTHON_MIRROR", DEFAULT_PYTHON_MIRROR).rstrip("/")
    url = f"{mirror}/{release}/python-{release}-{triple}.tar.gz"
    archive = work / "downloads" / f"python-{release}-{triple}.tar.gz"
    _log(f"==> Downloading CPython {release} Android prefix ({triple})")
    _download(url, archive)
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    with tarfile.open(archive) as handle:
        try:
            handle.extractall(base, filter="data")
        except TypeError:
            handle.extractall(base)
    if not libpython.is_file() or not include.is_file():
        raise BuildError(f"unexpected CPython Android tarball layout under {base}")
    return prefix


def prepare_target_shim(
    work: Path,
    recipe: Recipe,
    python_version: str,
    abi: str,
    prefix: Path,
    toolchain: Toolchain,
) -> tuple[Path, str, dict[str, str]]:
    triple = _TRIPLETS[abi]
    module = f"_sysconfigdata__android_{triple}"
    source = prefix / "lib" / f"python{python_version}" / f"{module}.py"
    if not source.is_file():
        raise BuildError(f"target sysconfig data not found: {source}")
    shim = work / "shims" / f"py{python_version}-{abi}-api{recipe.min_sdk}"
    if shim.exists():
        shutil.rmtree(shim)
    shim.mkdir(parents=True)
    text = source.read_text(encoding="utf-8")
    old_build_prefix = f"/home/runner/work/release-tools/release-tools/cross-build/{triple}/prefix"
    text = text.replace(old_build_prefix, str(prefix))
    cc_match = re.search(r"'CC':\s*'([^']*/toolchains/llvm/prebuilt/[^']+)/bin/", text)
    if cc_match and cc_match.group(1) != str(toolchain.ndk):
        text = text.replace(cc_match.group(1), str(toolchain.ndk))
    include_match = re.search(r"'INCLUDEPY':\s*'([^']+)/include/python\d+\.\d+'", text)
    old_prefix = include_match.group(1) if include_match else "/usr/local"
    if old_prefix and old_prefix != str(prefix):
        text = text.replace(old_prefix, str(prefix))
    text = re.sub(r"-android\d+-clang", f"-android{recipe.min_sdk}-clang", text)
    (shim / f"{module}.py").write_text(text, encoding="utf-8")
    (shim / "sitecustomize.py").write_text(_SITECUSTOMIZE, encoding="utf-8")
    platform_tag = f"android_{recipe.min_sdk}_{_PLATFORM_ABI[abi]}"
    env = {
        "PYTHONPATH": str(shim) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
        "_PYTHON_SYSCONFIGDATA_NAME": module,
        "DROIDPY_TARGET_PREFIX": str(prefix),
        "DROIDPY_TARGET_PYVER": python_version,
        "DROIDPY_TARGET_PLATFORM": platform_tag,
    }
    return shim, module, env


# ---------------------------------------------------------------------------
# Sources


def _pypi_json(name: str, version: str) -> dict:
    url = f"{PYPI_JSON}{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json"
    request = urllib.request.Request(url, headers={"User-Agent": "droidpy-wheel-builder"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001
        raise BuildError(f"cannot fetch PyPI metadata for {name}=={version}: {error}") from error


def _rewrite_mirror(url: str) -> str:
    mirror = os.environ.get("DROIDPY_PYPI_PACKAGES_MIRROR", "").rstrip("/")
    if mirror and url.startswith("https://files.pythonhosted.org/"):
        return mirror + "/" + url[len("https://files.pythonhosted.org/") :]
    return url


def prepare_source(recipe: Recipe, work: Path) -> Path:
    if recipe.source == "pypi":
        data = _pypi_json(recipe.name, recipe.version)
        urls = data.get("urls") or []
        candidates = [item for item in urls if str(item.get("filename", "")).endswith((".tar.gz", ".zip"))]
        candidates.sort(key=lambda item: 0 if item["filename"].endswith(".tar.gz") else 1)
        if not candidates:
            raise BuildError(f"no sdist found on PyPI for {recipe.name}=={recipe.version}")
        entry = candidates[0]
        filename = entry["filename"]
        url = entry["url"]
        sha256 = (entry.get("digests") or {}).get("sha256") or recipe.sha256
    elif recipe.source.startswith(("http://", "https://")):
        filename = urllib.parse.urlsplit(recipe.source).path.rsplit("/", 1)[-1]
        if not filename.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar", ".zip")):
            for marker, suffix in (
                ("/tar.gz/", ".tar.gz"),
                ("/tar.xz/", ".tar.xz"),
                ("/zip/", ".zip"),
                ("/tarball/", ".tar.gz"),
            ):
                if marker in recipe.source:
                    filename = f"{recipe.slug}{suffix}"
                    break
            else:
                filename = f"{recipe.slug}.tar.gz"
        url = recipe.source
        sha256 = recipe.sha256
    else:
        local = (recipe.root / recipe.source).resolve()
        if local.is_dir():
            filename = local.name + ".dir"
            url = f"file://{local}"
            sha256 = None
        elif local.is_file():
            filename = local.name
            url = f"file://{local}"
            sha256 = recipe.sha256
        else:
            raise BuildError(f"recipe source not found: {local}")

    cache_root = work / "sources" / recipe.slug
    marker = cache_root / ".droidpy-source"
    root_dir = cache_root / "src"
    if marker.is_file() and root_dir.is_dir():
        recorded = marker.read_text(encoding="utf-8").splitlines()[0]
        if recorded == url:
            return root_dir
    if cache_root.exists():
        shutil.rmtree(cache_root)
    cache_root.mkdir(parents=True)
    marker.write_text(url + "\n", encoding="utf-8")
    _log(f"==> Fetching source {recipe.slug}")
    if url.startswith("file://"):
        local = Path(urllib.parse.unquote(url[len("file://") :]))
        if local.is_dir():
            shutil.copytree(local, root_dir, symlinks=True)
        else:
            root_dir = _extract_archive(local, cache_root / "extract")
            if root_dir != cache_root / "src":
                source_dir = root_dir
                root_dir = cache_root / "src"
                if source_dir.resolve() != root_dir.resolve():
                    shutil.move(str(source_dir), str(root_dir))
        return root_dir
    archive = work / "downloads" / filename
    _download(_rewrite_mirror(url), archive, sha256)
    extracted = _extract_archive(archive, cache_root / "extract")
    if extracted == cache_root / "extract":
        extracted = cache_root / "extract"
    if extracted.resolve() != root_dir.resolve():
        shutil.move(str(extracted), str(root_dir))
    return root_dir


def _apply_patches(recipe: Recipe, source: Path) -> None:
    for patch in recipe.patches:
        _log(f"==> Applying patch {patch.name}")
        _run([sys.executable, str(patch), str(source)], description=None)


# ---------------------------------------------------------------------------
# System library recipes


def _sysroot_prefix(work: Path, recipe: Recipe, abi: str) -> Path:
    return work / "sysroots" / f"{abi}-api{recipe.min_sdk}" / recipe.slug


def _library_env(recipe: Recipe, prefixes: list[Path], abi: str, toolchain: Toolchain) -> dict[str, str]:
    env = os.environ.copy()
    env.update(recipe.env)
    clang = str(toolchain.clang(abi, recipe.min_sdk))
    cxx = str(toolchain.clangxx(abi, recipe.min_sdk))
    env.update(
        {
            "CC": clang,
            "CXX": cxx,
            "AR": str(toolchain.tool("llvm-ar")),
            "RANLIB": str(toolchain.tool("llvm-ranlib")),
            "NM": str(toolchain.tool("llvm-nm")),
            "STRIP": str(toolchain.tool("llvm-strip")),
            "PKG_CONFIG_PATH": os.pathsep.join(
                str(prefix / directory) for prefix in prefixes for directory in ("lib/pkgconfig", "lib64/pkgconfig")
            ),
            "CMAKE_PREFIX_PATH": os.pathsep.join(str(prefix) for prefix in prefixes),
        }
    )
    cflags: list[str] = []
    ldflags: list[str] = []
    for prefix in prefixes:
        cflags.extend(["-I" + str(prefix / "include"), "-L" + str(prefix / "lib")])
        ldflags.append("-L" + str(prefix / "lib"))
    env["CFLAGS"] = " ".join([env.get("CFLAGS", ""), *cflags]).strip()
    env["CPPFLAGS"] = env["CFLAGS"]
    env["LDFLAGS"] = " ".join([env.get("LDFLAGS", ""), *ldflags]).strip()
    return env


def _expand(value: str, prefix: Path, deps: dict[str, Path]) -> str:
    """Expand ``{prefix}`` and ``{dep:name}`` placeholders in recipe arguments."""
    result = value.replace("{prefix}", str(prefix))
    for name, path in deps.items():
        result = result.replace("{dep:" + name + "}", str(path))
    return result


def _merge_recipe_env(
    env: dict[str, str], recipe: Recipe, prefix: Path, deps: dict[str, Path]
) -> None:
    for key, value in recipe.env.items():
        env[_expand(key, prefix, deps)] = _expand(value, prefix, deps)


def _prune_shared_libraries(prefix: Path) -> None:
    """Keep only static archives under ``lib/`` so wheels link libraries in."""
    lib_dir = prefix / "lib"
    if not lib_dir.is_dir():
        return
    for pattern in ("*.so", "*.so.*", "*.dylib"):
        for path in lib_dir.glob(pattern):
            if path.is_file() or path.is_symlink():
                path.unlink()


def build_library(
    recipe: Recipe,
    abi: str,
    work: Path,
    *,
    force: bool = False,
    verbose: bool = False,
) -> Path:
    if recipe.kind != "library":
        raise BuildError(f"{recipe.name} is not a library recipe")
    if abi not in recipe.abis:
        raise BuildError(f"{recipe.name} recipe does not support ABI {abi}")
    toolchain = find_toolchain([abi], recipe.min_sdk)
    prefix = _sysroot_prefix(work, recipe, abi)
    marker = prefix / ".droidpy-built"
    if marker.is_file() and not force:
        return prefix
    dep_prefixes: dict[str, Path] = {}
    for dep in recipe.deps:
        dep_prefixes[dep] = _resolve_library(dep, recipe, abi, work, force=force, verbose=verbose)
    source_cache = prepare_source(recipe, work)
    build_root = work / "build" / "libs" / recipe.slug / abi
    if build_root.exists():
        shutil.rmtree(build_root)
    build_root.mkdir(parents=True)
    source = build_root / "src"
    shutil.copytree(source_cache, source, symlinks=True)
    _apply_patches(recipe, source)
    build_dir = build_root / "build"
    env = _library_env(recipe, list(dep_prefixes.values()), abi, toolchain)
    env.update(
        {
            _expand(key, prefix, dep_prefixes): _expand(value, prefix, dep_prefixes)
            for key, value in recipe.env.items()
        }
    )

    def expand_arg(value: str) -> str:
        return _expand(value, prefix, dep_prefixes)

    if prefix.exists():
        shutil.rmtree(prefix)
    prefix.mkdir(parents=True)
    if recipe.build_backend == "cmake":
        cmake = shutil.which("cmake")
        ninja = shutil.which("ninja")
        if not cmake:
            raise BuildError("cmake is required for library recipes")
        configure = [
            cmake,
            "-S",
            str(source),
            "-B",
            str(build_dir),
            "-DCMAKE_TOOLCHAIN_FILE=" + str(toolchain.ndk / "build/cmake/android.toolchain.cmake"),
            "-DANDROID_ABI=" + abi,
            "-DANDROID_PLATFORM=android-" + str(recipe.min_sdk),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_INSTALL_PREFIX=" + str(prefix),
            "-DCMAKE_INSTALL_LIBDIR=lib",
            "-DCMAKE_POSITION_INDEPENDENT_CODE=ON",
            "-DBUILD_SHARED_LIBS=OFF",
        ]
        if ninja:
            configure.extend(["-G", "Ninja"])
        configure.extend(expand_arg(item) for item in recipe.cmake_args)
        _run(configure, env=env, verbose=verbose, description=f"Configuring {recipe.name} ({abi})")
        _run(
            [cmake, "--build", str(build_dir), "--parallel", "2", "--target", "install"],
            env=env,
            verbose=verbose,
            description=f"Building {recipe.name} ({abi})",
        )
        _prune_shared_libraries(prefix)
    elif recipe.build_backend == "openssl":
        openssl_target = {"arm64-v8a": "android-arm64", "x86_64": "android-x86_64"}.get(abi)
        if openssl_target is None:
            raise BuildError(f"unsupported OpenSSL target ABI: {abi}")
        env["ANDROID_NDK_ROOT"] = str(toolchain.ndk)
        env["PATH"] = str(toolchain.bin_dir) + os.pathsep + env.get("PATH", "")
        api_define = f"-D__ANDROID_API__={recipe.min_sdk}"
        env["CPPFLAGS"] = " ".join([env.get("CPPFLAGS", ""), api_define]).strip()
        build_dir.mkdir(parents=True, exist_ok=True)
        configure_cmd = [
            "perl",
            str(source / "Configure"),
            openssl_target,
            f"--prefix={prefix}",
            "--libdir=lib",
            "--openssldir=" + str(prefix / "ssl"),
            "no-shared",
            "no-tests",
            "no-apps",
            "no-docs",
            *[expand_arg(item) for item in recipe.build_args],
        ]
        _run(
            configure_cmd,
            cwd=build_dir,
            env=env,
            verbose=verbose,
            description=f"Configuring {recipe.name} ({abi})",
        )
        _run(
            ["make", "-j2"],
            cwd=build_dir,
            env=env,
            verbose=verbose,
            description=f"Building {recipe.name} ({abi})",
        )
        _run(
            ["make", "install_sw"],
            cwd=build_dir,
            env=env,
            verbose=verbose,
            description=f"Installing {recipe.name} ({abi})",
        )
        _prune_shared_libraries(prefix)
    elif recipe.build_backend == "autotools":
        configure_script = source / "configure"
        if not configure_script.is_file():
            raise BuildError(
                f"{recipe.name} has no configure script; autotools recipes need a release tarball"
            )
        triple = _TRIPLETS[abi]
        configure_cmd = [
            str(configure_script),
            f"--host={triple}",
            f"--prefix={prefix}",
            f"--libdir={prefix / 'lib'}",
            "--enable-static",
            "--disable-shared",
            *[expand_arg(item) for item in recipe.build_args],
        ]
        _run(
            configure_cmd,
            cwd=build_dir if build_dir.exists() else source,
            env=env,
            verbose=verbose,
            description=f"Configuring {recipe.name} ({abi})",
        )
        _run(
            ["make", "-j2", "install"],
            cwd=build_dir if build_dir.exists() else source,
            env=env,
            verbose=verbose,
            description=f"Building {recipe.name} ({abi})",
        )
    else:
        raise BuildError(f"unsupported library backend: {recipe.build_backend}")
    marker.write_text(f"{recipe.name} {recipe.version} {abi}\n", encoding="utf-8")
    return prefix


def _resolve_library(name: str, parent_recipe: Recipe, abi: str, work: Path, *, force: bool, verbose: bool) -> Path:
    candidates = [
        parent_recipe.root.parent / name,
        parent_recipe.root.parent / f"{name}-{parent_recipe.version}",
    ]
    recipe: Recipe | None = None
    for candidate in candidates:
        if (candidate / "recipe.toml").is_file():
            recipe = find_recipe(str(candidate))
            break
    if recipe is None:
        recipe = find_recipe(name, recipes_root=parent_recipe.root.parent)
    if recipe.kind != "library":
        raise BuildError(f"dependency {name!r} is not a library recipe")
    return build_library(recipe, abi, work, force=force, verbose=verbose)


# ---------------------------------------------------------------------------
# Python wheel backends


def _host_python(version: str) -> str:
    uv = shutil.which("uv")
    if uv:
        completed = subprocess.run(
            [uv, "python", "find", version], capture_output=True, text=True
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    major_minor = version.replace(".", "")
    for name in (f"python{version}", f"python{major_minor}"):
        found = shutil.which(name)
        if found:
            return found
    if f"{sys.version_info.major}.{sys.version_info.minor}" == version:
        return sys.executable
    raise BuildError(f"host Python {version} not found (install it with: uv python install {version})")


def _ensure_setuptools_venv(work: Path, version: str, build_requires: tuple[str, ...]) -> Path:
    venv = work / "venvs" / f"py{version}"
    python = venv / "bin" / "python"
    uv = shutil.which("uv")
    if not python.is_file():
        if venv.exists():
            shutil.rmtree(venv)
        venv.parent.mkdir(parents=True, exist_ok=True)
        host = _host_python(version)
        if uv:
            _run(
                [uv, "venv", "--seed", "--python", host, str(venv)],
                description=f"Creating build environment for Python {version}",
            )
        else:
            _run([host, "-m", "venv", str(venv)], description=f"Creating build environment for Python {version}")
    packages = ["setuptools>=68", "wheel", *build_requires]
    index = os.environ.get("DROIDPY_PYPI_INDEX", PYPI_SIMPLE_DEFAULT)
    env = os.environ.copy()
    env.setdefault("UV_DEFAULT_INDEX", index)
    if uv:
        _run(
            [uv, "pip", "install", "--python", str(python), "--quiet", *packages],
            env=env,
            description=f"Installing build requirements ({', '.join(sorted(set(packages)))})",
        )
    else:
        _run([str(python), "-m", "pip", "install", "--quiet", *packages], env=env)
    return python


def _write_cargo_config(source: Path, ndk: Path, abi: str, api: int) -> None:
    config_dir = source / ".cargo"
    config_dir.mkdir(exist_ok=True)
    existing = config_dir / "config.toml"
    if existing.is_file() and "rsproxy-sparse" in existing.read_text(encoding="utf-8", errors="replace"):
        return
    triple = _RUST_TARGETS[abi]
    clang = ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin" / f"{triple}{api}-clang"
    lines = [
        "[source.crates-io]",
        'replace-with = "rsproxy-sparse"',
        "",
        "[source.rsproxy-sparse]",
        'registry = "sparse+https://rsproxy.cn/index/"',
        "",
        "[net]",
        "git-fetch-with-cli = true",
        "",
        f"[target.{triple}]",
        f'linker = "{clang}"',
        "",
    ]
    existing.write_text("\n".join(lines), encoding="utf-8")


def _ensure_rust_target(triple: str) -> None:
    rustup = shutil.which("rustup")
    if not rustup:
        return
    listed = subprocess.run([rustup, "target", "list", "--installed"], capture_output=True, text=True)
    if listed.returncode == 0 and triple in listed.stdout.split():
        return
    env = os.environ.copy()
    env.setdefault("RUSTUP_DIST_SERVER", "https://rsproxy.cn")
    env.setdefault("RUSTUP_UPDATE_ROOT", "https://rsproxy.cn/rustup")
    _run([rustup, "target", "add", triple], env=env, description=f"Installing Rust target {triple}")


def _build_maturin(
    recipe: Recipe,
    python_version: str,
    abi: str,
    source: Path,
    prefix: Path,
    toolchain: Toolchain,
    out_dir: Path,
    dep_prefixes: list[Path],
    dep_map: dict[str, Path],
    work: Path,
    *,
    verbose: bool,
) -> Path:
    triple = _RUST_TARGETS[abi]
    _ensure_rust_target(triple)
    _write_cargo_config(source, toolchain.ndk, abi, recipe.min_sdk)
    host_python = _ensure_setuptools_venv(work, python_version, recipe.build_requires)
    target_env = triple.replace("-", "_")
    clang = str(toolchain.clang(abi, recipe.min_sdk))
    clangxx = str(toolchain.clangxx(abi, recipe.min_sdk))
    env = os.environ.copy()
    _merge_recipe_env(env, recipe, prefix, dep_map)
    env.update(
        {
            "PYO3_PYTHON": str(host_python),
            "PYO3_CROSS": "1",
            "PYO3_CROSS_PYTHON_VERSION": python_version,
            "PYO3_CROSS_PYTHON_IMPLEMENTATION": "CPython",
            "PYO3_CROSS_LIB_DIR": str(prefix / "lib"),
            "CARGO_BUILD_JOBS": env.get("CARGO_BUILD_JOBS", "2"),
            "CARGO_PROFILE_RELEASE_LTO": env.get("CARGO_PROFILE_RELEASE_LTO", "thin"),
            "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": env.get("CARGO_PROFILE_RELEASE_CODEGEN_UNITS", "4"),
            "UV_DEFAULT_INDEX": env.get("UV_DEFAULT_INDEX", os.environ.get("DROIDPY_PYPI_INDEX", PYPI_SIMPLE_DEFAULT)),
            f"CC_{target_env}": clang,
            f"CXX_{target_env}": clangxx,
            f"AR_{target_env}": str(toolchain.tool("llvm-ar")),
        }
    )
    includes = [f"-I{p / 'include'}" for p in dep_prefixes]
    libs = [f"-L{p / 'lib'}" for p in dep_prefixes]
    pkgconfig_dirs = [str(p / "lib" / "pkgconfig") for p in dep_prefixes if (p / "lib" / "pkgconfig").is_dir()]
    if pkgconfig_dirs:
        env["PKG_CONFIG_PATH"] = os.pathsep.join(pkgconfig_dirs)
    if includes:
        env["CFLAGS"] = " ".join([env.get("CFLAGS", ""), *includes]).strip()
        env["BINDGEN_EXTRA_CLANG_ARGS"] = " ".join(includes)
    if libs:
        env["LDFLAGS"] = " ".join([env.get("LDFLAGS", ""), *libs]).strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.whl"):
        old.unlink()
    maturin = shutil.which("maturin")
    if maturin:
        command = [maturin]
    elif shutil.which("uvx"):
        command = ["uvx", "maturin"]
    else:
        raise BuildError("maturin is required for maturin recipes (install it or install uv)")
    command += [
        "build",
        "--release",
        "--target",
        triple,
        "--interpreter",
        str(host_python),
        "--out",
        str(out_dir),
        "--strip",
        *recipe.build_args,
    ]
    _run(
        command,
        cwd=source,
        env=env,
        verbose=verbose,
        description=f"Building {recipe.name} {recipe.version} ({python_version}, {abi}) with maturin",
    )
    wheels = sorted(out_dir.glob("*.whl"))
    if not wheels:
        raise BuildError(f"maturin did not produce a wheel in {out_dir}")
    return wheels[-1]


def _build_setuptools(
    recipe: Recipe,
    python_version: str,
    abi: str,
    source: Path,
    prefix: Path,
    toolchain: Toolchain,
    out_dir: Path,
    dep_prefixes: list[Path],
    dep_map: dict[str, Path],
    work: Path,
    *,
    verbose: bool,
) -> Path:
    venv_python = _ensure_setuptools_venv(work, python_version, recipe.build_requires)
    _, _, shim_env = prepare_target_shim(work, recipe, python_version, abi, prefix, toolchain)
    clang = str(toolchain.clang(abi, recipe.min_sdk))
    clangxx = str(toolchain.clangxx(abi, recipe.min_sdk))
    env = os.environ.copy()
    merged_recipe_env: dict[str, str] = {}
    _merge_recipe_env(merged_recipe_env, recipe, prefix, dep_map)
    env.update(merged_recipe_env)
    env.update(shim_env)
    env.update(
        {
            "CC": clang,
            "CXX": clangxx,
            "AR": str(toolchain.tool("llvm-ar")),
            "RANLIB": str(toolchain.tool("llvm-ranlib")),
            "NM": str(toolchain.tool("llvm-nm")),
            "STRIP": str(toolchain.tool("llvm-strip")),
            "OBJCOPY": str(toolchain.tool("llvm-objcopy")),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1",
            "PIP_NO_INPUT": "1",
        }
    )
    cflags = ["-fPIC", "-O2"]
    ldflags: list[str] = []
    for dep in dep_prefixes:
        cflags.append(f"-I{dep / 'include'}")
        cflags.append(f"-L{dep / 'lib'}")
        ldflags.append(f"-L{dep / 'lib'}")
    cflags.extend(os.environ.get("CFLAGS", "").split())
    if merged_recipe_env.get("CFLAGS"):
        cflags.extend(merged_recipe_env["CFLAGS"].split())
    env["CFLAGS"] = " ".join(cflags)
    env["CPPFLAGS"] = env["CFLAGS"]
    lds = [clang, "-shared", "-Wl,-z,max-page-size=16384", "-Wl,--no-undefined", "-lm", "-ldl"]
    lds.extend(f"-L{dep / 'lib'}" for dep in dep_prefixes)
    lds.append(f"-L{prefix / 'lib'}")
    lds.append(f"-Wl,--no-as-needed")
    lds.append(f"-lpython{python_version}")
    existing_ldshared = os.environ.get("LDSHARED")
    if existing_ldshared:
        lds = existing_ldshared.split()
    env["LDSHARED"] = " ".join(lds)
    env["LDCXXSHARED"] = " ".join(lds)
    env["LDFLAGS"] = " ".join(ldflags)
    env["PKG_CONFIG_PATH"] = os.pathsep.join(
        str(dep / "lib" / "pkgconfig") for dep in dep_prefixes if (dep / "lib" / "pkgconfig").is_dir()
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.whl"):
        old.unlink()
    command = [
        str(venv_python),
        "-m",
        "pip",
        "wheel",
        "--no-build-isolation",
        "--no-deps",
        "--wheel-dir",
        str(out_dir),
        *recipe.build_args,
        str(source),
    ]
    _run(
        command,
        cwd=source,
        env=env,
        verbose=verbose,
        description=f"Building {recipe.name} {recipe.version} ({python_version}, {abi}) with setuptools",
    )
    wheels = sorted(out_dir.glob("*.whl"))
    if not wheels:
        raise BuildError(f"pip wheel did not produce a wheel in {out_dir}")
    return wheels[-1]


def build_python_recipe(
    recipe: Recipe,
    python_version: str,
    abi: str,
    work: Path,
    output_dir: Path,
    *,
    force: bool = False,
    verbose: bool = False,
) -> Path:
    if recipe.kind != "python":
        raise BuildError(f"{recipe.name} is not a Python wheel recipe")
    if python_version not in recipe.python_versions:
        raise BuildError(
            f"{recipe.name} recipe does not target Python {python_version} "
            f"(supported: {', '.join(recipe.python_versions)})"
        )
    if abi not in recipe.abis:
        raise BuildError(f"{recipe.name} recipe does not target ABI {abi}")
    toolchain = find_toolchain([abi], recipe.min_sdk)
    prefix = ensure_python_prefix(work, python_version, abi)
    dep_prefixes = [
        _resolve_library(dep, recipe, abi, work, force=force, verbose=verbose) for dep in recipe.deps
    ]
    dep_map = dict(zip(recipe.deps, dep_prefixes))
    source_cache = prepare_source(recipe, work)
    target_work = work / "build" / "python" / recipe.slug / f"py{python_version}-{abi}"
    if target_work.exists():
        shutil.rmtree(target_work)
    target_work.mkdir(parents=True)
    source = target_work / "src"
    shutil.copytree(source_cache, source, symlinks=True)
    _apply_patches(recipe, source)
    out_dir = target_work / "out"
    out_dir.mkdir()
    if recipe.build_backend == "maturin":
        wheel = _build_maturin(
            recipe,
            python_version,
            abi,
            source,
            prefix,
            toolchain,
            out_dir,
            dep_prefixes,
            dep_map,
            work,
            verbose=verbose,
        )
    elif recipe.build_backend == "setuptools":
        wheel = _build_setuptools(
            recipe, python_version, abi, source, prefix, toolchain, out_dir, dep_prefixes, dep_map, work, verbose=verbose
        )
    else:
        raise BuildError(f"unsupported Python recipe backend: {recipe.build_backend}")
    report = verify_wheel(wheel, python_version=python_version, abis=[abi], min_sdk=recipe.min_sdk)
    if not report["ok"]:
        raise BuildError(
            f"built wheel failed verification: {wheel.name}: " + "; ".join(report["errors"])
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / wheel.name
    shutil.copy2(wheel, destination)
    return destination


@dataclass
class WheelBuildSummary:
    wheels: list[Path]
    skipped: list[str]


def build_recipe(
    recipe: Recipe,
    *,
    python_versions: list[str] | None = None,
    abis: list[str] | None = None,
    output_dir: Path,
    work_dir: Path | None = None,
    force: bool = False,
    verbose: bool = False,
) -> list[Path]:
    if recipe.kind == "library":
        abis_to_build = [abi for abi in (abis or list(recipe.abis)) if abi in recipe.abis]
        if not abis_to_build:
            raise BuildError("no requested ABI is supported by this recipe")
        work = work_dir or Path(os.environ.get("DROIDPY_WHEEL_WORK", Path.home() / ".cache" / "droidpy" / "wheel-build"))
        return [build_library(recipe, abi, work, force=force, verbose=verbose) for abi in abis_to_build]
    versions = python_versions or list(recipe.python_versions)
    for version in versions:
        if version not in recipe.python_versions:
            raise BuildError(
                f"{recipe.name} recipe does not target Python {version} "
                f"(supported: {', '.join(recipe.python_versions)})"
            )
    abis_to_build = abis or list(recipe.abis)
    for abi in abis_to_build:
        if abi not in recipe.abis:
            raise BuildError(f"{recipe.name} recipe does not target ABI {abi}")
    work = work_dir or Path(os.environ.get("DROIDPY_WHEEL_WORK", Path.home() / ".cache" / "droidpy" / "wheel-build"))
    built: list[Path] = []
    for python_version in versions:
        for abi in abis_to_build:
            built.append(
                build_python_recipe(
                    recipe,
                    python_version,
                    abi,
                    work,
                    output_dir,
                    force=force,
                    verbose=verbose,
                )
            )
    return built


# ---------------------------------------------------------------------------
# Wheel verification


def normalize_project_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_wheel_filename(filename: str) -> dict | None:
    match = _WHEEL_RE.match(filename)
    if not match:
        return None
    return {
        "name": match.group("name"),
        "version": match.group("version"),
        "build": match.group("build"),
        "py": match.group("py").split("."),
        "abi": match.group("abi").split("."),
        "plat": match.group("plat").split("."),
    }


_ALLOWED_NEEDED_PREFIXES = ("libc.so", "libm.so", "libdl.so", "liblog.so", "libandroid.so", "libz.so")
_ALLOWED_NEEDED_EXACT = {"libc++_shared.so"}


def _needed_allowed(name: str, python_version: str | None) -> bool:
    if name in _ALLOWED_NEEDED_EXACT or name.startswith(_ALLOWED_NEEDED_PREFIXES):
        return True
    if name == "libpython3.so":
        return True
    if name.startswith("libpython3.") and name.endswith(".so"):
        if python_version is None:
            return True
        return name == f"libpython{python_version}.so"
    return False


def verify_wheel(
    wheel_path: str | Path,
    *,
    python_version: str | None = None,
    abis: list[str] | tuple[str, ...] | None = None,
    min_sdk: int | None = None,
) -> dict:
    path = Path(wheel_path)
    errors: list[str] = []
    warnings: list[str] = []
    so_files: list[dict] = []
    parsed = parse_wheel_filename(path.name)
    if parsed is None:
        return {"ok": False, "path": str(path), "errors": [f"invalid wheel filename: {path.name}"], "warnings": [], "files": []}
    if not path.is_file():
        return {"ok": False, "path": str(path), "errors": [f"wheel not found: {path}"], "warnings": [], "files": []}
    if not zipfile.is_zipfile(path):
        return {"ok": False, "path": str(path), "errors": ["not a zip archive"], "warnings": [], "files": []}

    pure = parsed["plat"] == ["any"] and parsed["abi"] == ["none"]
    platform_only = parsed["abi"] == ["none"] and not pure
    if python_version and not pure:
        major, minor = python_version.split(".")
        expected_py = f"cp{major}{minor}"
        if platform_only:
            pure_tags = {f"py{major}", f"py{major}{minor}", "py3"}
            if not any(tag in pure_tags for tag in parsed["py"]):
                errors.append(
                    f"wheel tags {'.'.join(parsed['py'])}-none do not match Python {major}.{minor}"
                )
        else:
            abi3_ok = (
                parsed["abi"] == ["abi3"]
                and len(parsed["py"]) == 1
                and re.fullmatch(r"cp3\d+", parsed["py"][0]) is not None
                and int(parsed["py"][0][3:]) <= int(minor)
            )
            if not abi3_ok and (parsed["py"] != [expected_py] or parsed["abi"] != [expected_py]):
                errors.append(
                    f"wheel tags {'.'.join(parsed['py'])}-{'.'.join(parsed['abi'])} do not match {expected_py}-{expected_py}"
                )
    expected_platforms: list[str] = []
    if abis:
        for abi in abis:
            if abi not in _PLATFORM_ABI:
                errors.append(f"unsupported ABI: {abi}")
                continue
            api = 24 if min_sdk is None else min_sdk
            expected_platforms.append(f"android_{api}_{_PLATFORM_ABI[abi]}")
            if not pure:
                match = _PLATFORM_TAG_RE.match(parsed["plat"][0]) if len(parsed["plat"]) == 1 else None
                if match is None:
                    errors.append(f"platform tag {'.'.join(parsed['plat'])} is not an Android tag")
                elif match.group(2) != _PLATFORM_ABI[abi]:
                    errors.append(f"platform tag {parsed['plat'][0]} does not match ABI {abi}")
                elif match.group(1) != str(api):
                    errors.append(
                        f"platform tag {parsed['plat'][0]} does not match minSdk {api}"
                    )

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        dist_info = [name for name in names if ".dist-info/" in name and name.split("/")[0].endswith(".dist-info")]
        if not dist_info:
            errors.append("wheel has no .dist-info directory")
        wheel_meta = [name for name in dist_info if name.endswith(".dist-info/WHEEL")]
        root_is_purelib: bool | None = None
        if wheel_meta:
            text = archive.read(wheel_meta[0]).decode("utf-8", errors="replace")
            for line in text.splitlines():
                if line.lower().startswith("root-is-purelib:"):
                    root_is_purelib = line.split(":", 1)[1].strip().lower() == "true"
        if not any(name.endswith(".dist-info/RECORD") for name in dist_info):
            errors.append("wheel has no RECORD file")
        if pure and root_is_purelib is False:
            warnings.append("pure wheel declares Root-Is-Purelib: false")
        if not pure and root_is_purelib is True:
            errors.append("native wheel declares Root-Is-Purelib: true")
        native_members = [name for name in names if name.endswith(".so")]
        extension_members = [
            name
            for name in native_members
            if re.search(r"(?:\.cpython-\d+-[^/]+|\.abi3)\.so$", name) is not None
        ]
        if not pure and not native_members:
            errors.append("native wheel contains no .so modules")
        if platform_only and not native_members:
            errors.append("platform wheel contains no shared libraries")
        bundled_libraries = {
            name.rsplit("/", 1)[-1]
            for name in native_members
            if re.search(r"(?:\.cpython-\d+-[^/]+|\.abi3)\.so$", name) is None
        }
        for member in native_members:
            data = archive.read(member)
            entry = {"path": member, "ok": True, "problems": []}
            try:
                info = inspect_elf(data)
            except ElfError as error:
                entry["ok"] = False
                entry["problems"].append(f"invalid ELF: {error}")
                errors.append(f"{member}: invalid ELF: {error}")
                so_files.append(entry)
                continue
            entry["machine"] = info.machine_name
            entry["pages_16kb"] = info.align_16kb
            entry["needed"] = info.needed
            entry["pyinit_symbols"] = info.pyinit_symbols
            if info.e_type != 3:
                entry["problems"].append("not a shared object (ET_DYN)")
            if abis:
                allowed_machines = {ELF_MACHINE[abi] for abi in abis if abi in ELF_MACHINE}
                if info.machine not in allowed_machines:
                    entry["problems"].append(
                        f"machine {info.machine_name} does not match requested ABI(s) {', '.join(abis)}"
                    )
            if not info.align_16kb:
                entry["problems"].append(
                    "PT_LOAD segments are not 16 KB aligned (" + ", ".join(hex(a) for a in info.load_aligns) + ")"
                )
            for needed in info.needed:
                if needed in bundled_libraries:
                    continue
                if not _needed_allowed(needed, python_version):
                    entry["problems"].append(f"unexpected shared dependency: {needed}")
            if entry["problems"]:
                entry["ok"] = False
                for problem in entry["problems"]:
                    errors.append(f"{member}: {problem}")
            so_files.append(entry)
        if extension_members and not any(entry.get("pyinit_symbols") for entry in so_files):
            errors.append("no .so exports a PyInit_* symbol")
    return {
        "ok": not errors,
        "path": str(path),
        "name": parsed["name"],
        "version": parsed["version"],
        "pure": pure,
        "errors": errors,
        "warnings": warnings,
        "files": so_files,
    }


# ---------------------------------------------------------------------------
# PEP 503 simple index


def _index_wheel_license(wheel: Path, name: str) -> tuple[str, list[str]]:
    from .payload import PayloadError, _reject_forbidden_license, _wheel_metadata

    license_text, classifiers = _wheel_metadata(wheel)
    try:
        _reject_forbidden_license(name, license_text, classifiers)
    except PayloadError as error:
        raise BuildError(str(error)) from error
    return license_text or "UNKNOWN", list(classifiers)


def build_index(wheels_dir: str | Path, output_dir: str | Path, base_url: str | None = None) -> Path:
    source = Path(wheels_dir).expanduser().resolve()
    target = Path(output_dir).expanduser().resolve()
    wheels = sorted(path for path in source.glob("*.whl") if path.is_file()) if source.is_dir() else []
    if not wheels and not source.is_dir():
        raise BuildError(f"wheels directory not found: {source}")
    projects: dict[str, list[Path]] = {}
    license_rows: dict[tuple[str, str], dict] = {}
    for wheel in wheels:
        parsed = parse_wheel_filename(wheel.name)
        if parsed is None:
            continue
        projects.setdefault(normalize_project_name(parsed["name"]), []).append(wheel)
        license_text, classifiers = _index_wheel_license(wheel, parsed["name"])
        key = (normalize_project_name(parsed["name"]), parsed["version"])
        row = license_rows.setdefault(
            key,
            {
                "name": parsed["name"],
                "version": parsed["version"],
                "license": license_text,
                "classifiers": classifiers,
                "wheels": [],
            },
        )
        row["wheels"].append(wheel.name)
    target.mkdir(parents=True, exist_ok=True)
    copied: set[str] = set()
    for project, project_wheels in sorted(projects.items()):
        project_dir = target / project
        project_dir.mkdir(exist_ok=True)
        links: list[str] = []
        for wheel in sorted(project_wheels, key=lambda item: item.name):
            digest = _sha256_file(wheel)
            if wheel.name not in copied:
                destination = target / wheel.name
                if destination.resolve() != wheel.resolve():
                    shutil.copy2(wheel, destination)
                copied.add(wheel.name)
            if base_url:
                href = base_url.rstrip("/") + "/" + urllib.parse.quote(wheel.name)
            else:
                href = "../" + urllib.parse.quote(wheel.name)
            links.append(
                f'<a href="{html.escape(href)}#sha256={digest}">{html.escape(wheel.name)}</a>'
            )
        (project_dir / "index.html").write_text(
            "<!DOCTYPE html>\n<html>\n<head><meta name=\"pypi:repository-version\" content=\"1.0\">"
            f"<title>Links for {html.escape(project)}</title></head>\n<body>\n<h1>Links for {html.escape(project)}</h1>\n"
            + "\n".join(links)
            + "\n</body>\n</html>\n",
            encoding="utf-8",
        )
    project_links = [
        (
            f'<a href="{html.escape((base_url.rstrip("/") + "/" if base_url else "") + project + "/")}">'
            f"{html.escape(project)}</a>"
        )
        for project in sorted(projects)
    ]
    (target / "index.html").write_text(
        "<!DOCTYPE html>\n<html>\n<head><meta name=\"pypi:repository-version\" content=\"1.0\">"
        "<title>Simple index</title></head>\n<body>\n<h1>Simple index</h1>\n"
        + "\n".join(project_links)
        + "\n</body>\n</html>\n",
        encoding="utf-8",
    )
    rows = sorted(
        license_rows.values(),
        key=lambda row: (row["name"].lower(), row["version"], row["wheels"]),
    )
    for row in rows:
        row["wheels"] = sorted(row["wheels"])
    (target / "licenses.json").write_text(
        json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    notice = [
        "droidpy wheel index license summary",
        "====================================",
        "",
        "Generated from wheel METADATA. GPL/AGPL wheels are rejected by build_index.",
        "",
    ]
    for row in rows:
        notice.append(f"{row['name']} {row['version']}: {row['license']}")
        if row["classifiers"]:
            for classifier in row["classifiers"]:
                notice.append(f"  classifier: {classifier}")
        for wheel_name in row["wheels"]:
            notice.append(f"  wheel: {wheel_name}")
    (target / "NOTICE").write_text("\n".join(notice) + "\n", encoding="utf-8")
    return target
