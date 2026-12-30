from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Article:
    """Main article text and metadata extracted from an HTML page."""

    url: str
    title: str
    author: str | None
    date: str | None
    sitename: str | None
    excerpt: str | None
    language: str | None
    tags: list[str]
    text: str
