"""Typed direct-call API for the hello_core example."""

from __future__ import annotations


def greet(name: str) -> str:
    """Return a greeting for a non-empty name."""
    value = name.strip()
    if not value:
        raise ValueError("name is required")
    return f"Hello, {value}!"


def echo_bytes(data: bytes) -> bytes:
    """Return the input bytes reversed."""
    return data[::-1]


def fail_demo(kind: str) -> None:
    """Raise a Python exception to demonstrate error mapping."""
    if kind == "value":
        raise ValueError("bad value")
    if kind == "type":
        raise TypeError("bad type")
    raise RuntimeError("boom")
