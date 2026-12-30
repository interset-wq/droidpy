"""Typed entry points exported to Java/Kotlin as ReadClient."""

from __future__ import annotations

from .models import Article
from .service import extract as _extract
from .service import extract_html as _extract_html


def extract(url: str) -> Article:
    """Download an article URL and extract its main text and metadata."""
    return _extract(url)


def extract_html(html: str, url: str) -> Article:
    """Extract an article from HTML already held by the caller."""
    return _extract_html(html, url)
