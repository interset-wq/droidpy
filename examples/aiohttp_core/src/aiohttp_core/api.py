"""Typed direct-call API for the aiohttp_core example."""

from __future__ import annotations

from .service import probe as _probe


def probe() -> str:
    """Exercise aiohttp, its native dependencies and zstandard in-process."""
    return _probe()
