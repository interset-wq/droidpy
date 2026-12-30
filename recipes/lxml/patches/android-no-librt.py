"""Drop lxml's -lrt link flag for Android (Bionic has no librt)."""

from __future__ import annotations

import sys
from pathlib import Path

OLD = """    if 'linux' in sys.platform:
        standard_libs.append('rt')
"""

NEW = """    if 'linux' in sys.platform and not os.environ.get('PYMOBILE_TARGET_PLATFORM'):
        standard_libs.append('rt')
"""


def main() -> int:
    source = Path(sys.argv[1])
    setupinfo = source / "setupinfo.py"
    text = setupinfo.read_text(encoding="utf-8")
    if NEW in text:
        return 0
    if OLD not in text:
        print(f"unexpected setupinfo.py contents in {source}", file=sys.stderr)
        return 1
    text = text.replace(OLD, NEW, 1)
    setupinfo.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
