"""SHA-256 checksum lists for release artifacts."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Iterable

_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")


class ChecksumError(Exception):
    """Raised when a checksum file cannot be written or verified."""


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _display_path(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()


def write_sha256sums(
    files: Iterable[str | Path],
    output: str | Path,
    *,
    base: str | Path | None = None,
) -> Path:
    """Write sorted ``<sha256>  <relative-path>`` lines and return the output path."""
    output_path = Path(output)
    base_path = Path(base) if base is not None else output_path.parent
    entries: list[tuple[str, str]] = []
    for item in files:
        path = Path(item)
        if not path.is_file():
            raise ChecksumError(f"file not found: {path}")
        entries.append((_display_path(path, base_path), sha256_file(path)))
    if not entries:
        raise ChecksumError("no files to checksum")
    entries.sort(key=lambda pair: pair[0])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        "".join(f"{digest}  {name}\n" for name, digest in entries),
        encoding="ascii",
    )
    return output_path


def verify_sha256sums(
    checksum_file: str | Path,
    *,
    base: str | Path | None = None,
) -> list[str]:
    """Verify a SHA256SUMS file and return human-readable failure messages."""
    path = Path(checksum_file)
    if not path.is_file():
        raise ChecksumError(f"checksum file not found: {path}")
    base_path = Path(base) if base is not None else path.parent
    failures: list[str] = []
    count = 0
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        match = _LINE_RE.match(raw)
        if match is None:
            raise ChecksumError(f"{path}:{line_number}: malformed checksum line")
        expected = match.group(1).lower()
        name = match.group(2)
        target = base_path / name
        count += 1
        if not target.is_file():
            failures.append(f"{name}: missing")
            continue
        actual = sha256_file(target)
        if actual != expected:
            failures.append(
                f"{name}: sha256 mismatch (expected {expected}, got {actual})"
            )
    if count == 0:
        raise ChecksumError(f"{path}: no checksum entries")
    return failures


__all__ = [
    "ChecksumError",
    "sha256_file",
    "verify_sha256sums",
    "write_sha256sums",
]
