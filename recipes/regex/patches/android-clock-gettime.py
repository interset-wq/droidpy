"""Use clock_gettime() instead of timespec_get() on Android API 24."""

from pathlib import Path
import sys

root = Path(sys.argv[1])
path = root / "src" / "_regex.c"
text = path.read_text(encoding="utf-8")
old = "    if (timespec_get(&ts, TIME_UTC) == 0)\n        return 0;\n"
new = "    if (clock_gettime(CLOCK_REALTIME, &ts) != 0)\n        return 0;\n"
if old not in text:
    raise SystemExit("regex _regex.c: timespec_get block not found")
path.write_text(text.replace(old, new, 1), encoding="utf-8")
