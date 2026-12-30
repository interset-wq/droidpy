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


class PymobileNativeFinder:
    """Find extension modules stored flat in nativeLibraryDir."""

    def __init__(self, native_library_dir: str, suffix: str) -> None:
        self.native_library_dir = native_library_dir
        self.suffix = suffix
        self.loaded: list[str] = []

    def find_spec(self, fullname: str, path=None, target=None):
        candidate = os.path.join(self.native_library_dir, fullname + self.suffix)
        if not os.path.isfile(candidate):
            return None
        loader = importlib.machinery.ExtensionFileLoader(fullname, candidate)
        self.loaded.append(fullname)
        return importlib.util.spec_from_file_location(fullname, candidate, loader=loader)


def install(payload_dir: str, native_library_dir: str) -> str:
    import sysconfig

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

    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if not suffix:
        suffix = importlib.machinery.EXTENSION_SUFFIXES[0]
    wheels_dir = os.path.join(payload_dir, "wheels")
    wheel_paths = []
    if os.path.isdir(wheels_dir):
        for name in sorted(os.listdir(wheels_dir)):
            if name.endswith(".whl"):
                wheel_paths.append(os.path.join(wheels_dir, name))
    for wheel_path in wheel_paths:
        if wheel_path not in sys.path:
            sys.path.append(wheel_path)
    finder = PymobileNativeFinder(native_library_dir, suffix)
    sys.meta_path.insert(0, finder)
    sys.dont_write_bytecode = True
    return "suffix=%s wheels=%d native=%s" % (suffix, len(wheel_paths), native_library_dir)
