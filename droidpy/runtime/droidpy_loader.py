"""Runtime bootstrap loaded from the stdlib zip by ``DroidpyBridge``. Adds pure-Python
wheel archives (zip mode) or an extracted site-packages directory (extract
mode) from the payload to ``sys.path`` and installs a meta-path finder that
loads native extension modules from Android's nativeLibraryDir (Android 10+
blocks dlopen from writable app data).
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys


NATIVE_PREFIX = "libdroidpy_ext_"
NATIVE_LIBRARY_PREFIX = "libdroidpy_dep_"
WHEEL_MODE_MARKER = ".wheel_files"
SITE_PACKAGES_DIR = "site-packages"
SITE_PACKAGES_STAMP = ".droidpy-extracted"

_FINDER = None
_STATE: dict = {}


class DroidpyNativeFinder:
    """Find extension modules stored flat in nativeLibraryDir.

    On release installs Android extracts only files under lib/<abi>/ whose
    names start with "lib" and end with ".so"; droidpy therefore stores
    extension modules as libdroidpy_ext_<module><EXT_SUFFIX>. Build a lookup
    table from the directory once instead of relying on importlib's default
    filename patterns.
    """

    def __init__(self, native_library_dir: str) -> None:
        self.native_library_dir = native_library_dir
        self.suffix = ""
        self.loaded: list[str] = []
        self.loaded_libraries: list[str] = []
        self.dependencies: list[tuple[str, str]] = []
        self._dependency_namespaces: dict[str, str] = {}
        self._dependency_handles: list[object] = []
        self._modules: dict[str, str] = {}
        try:
            names = os.listdir(native_library_dir)
        except OSError:
            names = []
        for name in sorted(names):
            if name.startswith(NATIVE_LIBRARY_PREFIX) and name.endswith(".so"):
                rest = name[len(NATIVE_LIBRARY_PREFIX):]
                namespace, separator, original = rest.partition("__")
                if not separator or not namespace or not original.endswith(".so"):
                    raise RuntimeError("invalid bundled shared library name %r" % name)
                previous = self._dependency_namespaces.get(original)
                if previous is not None and previous != namespace:
                    raise RuntimeError(
                        "native shared library collision: %s is bundled by both %s and %s"
                        % (original, previous, namespace)
                    )
                self._dependency_namespaces[original] = namespace
                self.dependencies.append(
                    (original, os.path.join(native_library_dir, name))
                )
                continue
            if not (name.startswith(NATIVE_PREFIX) and name.endswith(".so")):
                continue
            rest = name[len(NATIVE_PREFIX):-3]
            marker = rest.find(".cpython-")
            if marker > 0:
                module = rest[:marker]
                suffix = rest[marker:] + ".so"
            elif rest.endswith(".abi3"):
                module = rest[: -len(".abi3")]
                suffix = ".abi3.so"
            else:
                continue
            self._modules[module] = os.path.join(native_library_dir, name)
            if not self.suffix:
                self.suffix = suffix

    def preload_dependencies(self) -> int:
        """dlopen bundled shared libraries globally before extensions load.

        Each library is copied into the APK with a per-feature namespaced
        filename. ELF DT_SONAME still matches the extension's DT_NEEDED
        entry, so loading the namespaced file first with RTLD_GLOBAL lets the
        dynamic linker resolve the dependency. Libraries that depend on other
        bundled libraries are retried until no progress is made.
        """
        if not self.dependencies:
            return 0
        import ctypes

        mode = getattr(ctypes, "RTLD_GLOBAL", 0)
        pending = list(self.dependencies)
        errors: dict[str, str] = {}
        while pending:
            remaining = []
            progress = False
            for original, path in pending:
                try:
                    handle = ctypes.CDLL(path, mode=mode)
                except OSError as error:
                    remaining.append((original, path))
                    errors[original] = str(error)
                    continue
                self._dependency_handles.append(handle)
                self.loaded_libraries.append(original)
                progress = True
            if not progress:
                details = "; ".join(
                    "%s: %s" % (name, errors.get(name, "dlopen failed"))
                    for name, _path in remaining
                )
                raise RuntimeError(
                    "cannot preload bundled native shared libraries: " + details
                )
            pending = remaining
        return len(self._dependency_handles)

    def find_spec(self, fullname: str, path=None, target=None):
        candidate = self._modules.get(fullname)
        if candidate is None:
            return None
        loader = importlib.machinery.ExtensionFileLoader(fullname, candidate)
        self.loaded.append(fullname)
        return importlib.util.spec_from_file_location(fullname, candidate, loader=loader)


def _wheel_mode(payload_dir: str) -> str:
    marker = os.path.join(payload_dir, WHEEL_MODE_MARKER)
    try:
        with open(marker, "r", encoding="utf-8") as handle:
            mode = handle.read().strip()
    except FileNotFoundError:
        return "zip"
    except OSError as error:
        raise RuntimeError("cannot read wheel mode marker %s: %s" % (marker, error))
    if mode not in ("zip", "extract"):
        raise RuntimeError("unsupported wheel_files mode %r in %s" % (mode, marker))
    return mode


def _remove_path(path: str) -> None:
    import shutil

    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def prepare_site_packages(payload_dir: str, wheel_paths: list[str]) -> tuple[str, bool, int]:
    """Extract pure-wheel files into ``<payload_dir>/site-packages`` atomically.

    Returns ``(path, reused, size_bytes)``. A complete tree is reused when its
    marker exists; an interrupted temp tree is removed and rebuilt. Native
    extension modules are skipped because they are loaded from
    nativeLibraryDir, not from writable app storage.
    """
    target = os.path.join(payload_dir, SITE_PACKAGES_DIR)
    marker = os.path.join(target, SITE_PACKAGES_STAMP)
    temp = target + ".tmp"
    if os.path.isdir(target) and os.path.isfile(marker):
        if os.path.lexists(temp):
            _remove_path(temp)
        size = None
        try:
            with open(marker, "r", encoding="utf-8") as stamp:
                for line in stamp:
                    if line.startswith("bytes="):
                        size = int(line[6:].strip())
                        break
        except (OSError, ValueError):
            size = None
        if size is None:
            size = 0
            for root, _dirs, files in os.walk(target):
                for name in files:
                    try:
                        size += os.path.getsize(os.path.join(root, name))
                    except OSError:
                        pass
        return target, True, size

    import zipfile

    if os.path.lexists(temp):
        _remove_path(temp)
    os.makedirs(temp)
    size = 0
    created_dirs: set[str] = set()
    try:
        for wheel_path in wheel_paths:
            try:
                archive = zipfile.ZipFile(wheel_path)
            except (OSError, zipfile.BadZipFile) as error:
                raise RuntimeError("cannot open wheel %s: %s" % (wheel_path, error))
            with archive:
                for info in archive.infolist():
                    name = info.filename
                    if name.endswith("/") or name.endswith(".so"):
                        continue
                    parts = name.split("/")
                    if name.startswith("/") or any(part in ("", ".", "..") for part in parts):
                        raise RuntimeError(
                            "unsafe wheel entry %r in %s" % (name, wheel_path)
                        )
                    if "__pycache__" in parts or name.endswith((".pyc", ".pyo")):
                        continue
                    destination = os.path.join(temp, *parts)
                    parent = os.path.dirname(destination)
                    if parent not in created_dirs:
                        os.makedirs(parent, exist_ok=True)
                        created_dirs.add(parent)
                    data = archive.read(info)
                    with open(destination, "wb") as output:
                        output.write(data)
                    size += len(data)
        with open(os.path.join(temp, SITE_PACKAGES_STAMP), "w", encoding="utf-8") as stamp:
            stamp.write(
                "format=1\nwheels=%d\nbytes=%d\n" % (len(wheel_paths), size)
            )
    except Exception:
        if os.path.lexists(temp):
            _remove_path(temp)
        raise

    if os.path.lexists(target):
        _remove_path(target)
    os.replace(temp, target)
    return target, False, size


def install(payload_dir: str, native_library_dir: str) -> str:
    global _FINDER
    # Register the native finder before importing sysconfig/tempfile and the
    # rest of the stdlib: some pure-Python modules import extension modules
    # such as math, which only exist under their lib-prefixed filenames.
    finder = DroidpyNativeFinder(native_library_dir)
    _FINDER = finder
    sys.meta_path.insert(0, finder)
    preloaded = finder.preload_dependencies()

    # Android has no writable /tmp. Point tempfile at a private directory under
    # the app files dir (payload_dir is <filesDir>/droidpy/payloads/<id>).
    temp_dir = os.path.abspath(os.path.join(payload_dir, "..", "..", "..", "tmp"))
    try:
        os.makedirs(temp_dir, exist_ok=True)
        probe = os.path.join(temp_dir, ".probe")
        with open(probe, "wb"):
            pass
        os.unlink(probe)
    except OSError:
        temp_dir = os.path.join(payload_dir, "tmp")
        os.makedirs(temp_dir, exist_ok=True)
    for key in ("TMPDIR", "TEMP", "TMP"):
        os.environ[key] = temp_dir
    import tempfile

    tempfile.tempdir = temp_dir

    wheels_dir = os.path.join(payload_dir, "wheels")
    wheel_paths = []
    if os.path.isdir(wheels_dir):
        for name in sorted(os.listdir(wheels_dir)):
            if name.endswith(".whl"):
                wheel_paths.append(os.path.join(wheels_dir, name))

    mode = _wheel_mode(payload_dir)
    extra = ""
    site_packages = ""
    reused = False
    extract_ms = 0
    extracted_bytes = 0
    if mode == "extract":
        import time

        start = time.monotonic()
        site_packages, reused, extracted_bytes = prepare_site_packages(payload_dir, wheel_paths)
        extract_ms = int((time.monotonic() - start) * 1000)
        if site_packages not in sys.path:
            sys.path.append(site_packages)
        extra = " site_packages=%s reused=%s extract_ms=%d bytes=%d" % (
            site_packages,
            reused,
            extract_ms,
            extracted_bytes,
        )
    else:
        for wheel_path in wheel_paths:
            if wheel_path not in sys.path:
                sys.path.append(wheel_path)
    sys.dont_write_bytecode = True

    _STATE.clear()
    _STATE.update(
        {
            "payload_dir": payload_dir,
            "native_library_dir": native_library_dir,
            "wheel_files": mode,
            "wheels": [os.path.basename(path) for path in wheel_paths],
            "wheel_count": len(wheel_paths),
            "native_modules_available": sorted(finder._modules),
            "native_libraries_available": [
                original for original, _path in finder.dependencies
            ],
            "native_libraries_preloaded": list(finder.loaded_libraries),
            "native_dependencies_preloaded": preloaded,
            "site_packages": site_packages,
            "extract_reused": reused,
            "extract_ms": extract_ms,
            "extracted_bytes": extracted_bytes,
        }
    )
    return "suffix=%s wheel_files=%s wheels=%d native=%s preloaded=%d%s" % (
        finder.suffix,
        mode,
        len(wheel_paths),
        native_library_dir,
        preloaded,
        extra,
    )


def diagnostics() -> dict:
    """Return a JSON-serializable snapshot of the installed runtime payload."""
    finder = _FINDER
    state = dict(_STATE)
    if finder is not None:
        state["suffix"] = finder.suffix
        state["native_modules_available"] = sorted(finder._modules)
        state["native_modules_loaded"] = sorted(set(finder.loaded))
        state["native_libraries_available"] = [
            original for original, _path in finder.dependencies
        ]
        state["native_libraries_preloaded"] = list(finder.loaded_libraries)
        state["native_dependencies_preloaded"] = len(finder.loaded_libraries)
    else:
        state.setdefault("native_modules_available", [])
        state["native_modules_loaded"] = []
        state.setdefault("native_libraries_preloaded", [])
    state["python_version"] = "%d.%d.%d" % sys.version_info[:3]
    state["python_full_version"] = sys.version.split()[0]
    state["python_implementation"] = getattr(sys.implementation, "name", "cpython")
    state["python_executable"] = sys.executable
    state["temp_dir"] = os.environ.get("TMPDIR", "")
    state["sys_path"] = list(sys.path)
    return state
