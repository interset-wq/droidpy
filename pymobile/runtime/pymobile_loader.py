"""Runtime bootstrap loaded from the stdlib zip by ``PymobileBridge``. Adds pure-Python
wheel archives from the payload to ``sys.path`` and installs a meta-path
finder that loads native extension modules from Android's nativeLibraryDir
(Android 10+ blocks dlopen from writable app data).
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys


NATIVE_PREFIX = "libpymobile_ext_"


class PymobileNativeFinder:
    """Find extension modules stored flat in nativeLibraryDir.

    On release installs Android extracts only files under lib/<abi>/ whose
    names start with "lib" and end with ".so"; pymobile therefore stores
    extension modules as libpymobile_ext_<module><EXT_SUFFIX>. Build a lookup
    table from the directory once instead of relying on importlib's default
    filename patterns.
    """

    def __init__(self, native_library_dir: str) -> None:
        self.native_library_dir = native_library_dir
        self.suffix = ""
        self.loaded: list[str] = []
        self._modules: dict[str, str] = {}
        try:
            names = os.listdir(native_library_dir)
        except OSError:
            names = []
        for name in names:
            if not (name.startswith(NATIVE_PREFIX) and name.endswith(".so")):
                continue
            rest = name[len(NATIVE_PREFIX):-3]
            marker = rest.find(".cpython-")
            if marker <= 0:
                continue
            module = rest[:marker]
            self._modules[module] = os.path.join(native_library_dir, name)
            if not self.suffix:
                self.suffix = name[len(NATIVE_PREFIX) + len(module):]

    def find_spec(self, fullname: str, path=None, target=None):
        candidate = self._modules.get(fullname)
        if candidate is None:
            return None
        loader = importlib.machinery.ExtensionFileLoader(fullname, candidate)
        self.loaded.append(fullname)
        return importlib.util.spec_from_file_location(fullname, candidate, loader=loader)


def install(payload_dir: str, native_library_dir: str) -> str:
    # Register the native finder before importing sysconfig/tempfile and the
    # rest of the stdlib: some pure-Python modules import extension modules
    # such as math, which only exist under their lib-prefixed filenames.
    finder = PymobileNativeFinder(native_library_dir)
    sys.meta_path.insert(0, finder)

    # Android has no writable /tmp. Point tempfile at a private directory under
    # the app files dir (payload_dir is <filesDir>/pymobile/payloads/<id>).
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
    for wheel_path in wheel_paths:
        if wheel_path not in sys.path:
            sys.path.append(wheel_path)
    sys.dont_write_bytecode = True
    return "suffix=%s wheels=%d native=%s" % (finder.suffix, len(wheel_paths), native_library_dir)
