"""Cleaning helpers for raw source content."""

from __future__ import annotations

import html
import re
from typing import Any, Dict, Iterable, Optional

_WHITESPACE_RE = re.compile(r"\s+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = html.unescape(value)
    text = _HTML_TAG_RE.sub(" ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def clean_html_formatting(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    # 1. Unescape HTML entities (e.g. &#x27; -> ') and replace non-breaking spaces
    text = html.unescape(value)
    text = text.replace("\u00a0", " ")
    # 2. Map block level elements (like <p>, <br>, <li>) to formatting/newlines
    text = re.sub(r"<(?:p|div|h\d)[^>]*>", "\n\n", text)
    text = re.sub(r"<br[^>]*>", "\n", text)
    text = re.sub(r"<li[^>]*>", "\n- ", text)
    # 3. Strip all other HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # 4. Collapse multiple consecutive newlines (more than 2) into exactly 2 newlines
    text = re.sub(r"\n{3,}", "\n\n", text)
    # 5. Collapse multiple horizontal spaces into a single space
    text = re.sub(r"[ \t]+", " ", text)
    # 6. Strip leading and trailing whitespace per line, but keep block breaks
    lines = [line.strip() for line in text.splitlines()]
    reconstructed = []
    for line in lines:
        if line:
            reconstructed.append(line)
        elif not reconstructed or reconstructed[-1] != "":
            reconstructed.append("")
    return "\n".join(reconstructed).strip() or None


def clean_text(value: Optional[str]) -> Optional[str]:
    return clean_html_formatting(value)


def merge_text_parts(*parts: Optional[str]) -> Optional[str]:
    merged = [clean_text(part) for part in parts if clean_text(part)]
    if not merged:
        return None
    return "\n\n".join(merged)


def clean_metadata(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not metadata:
        return {}
    cleaned = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, str):
            cleaned[key] = html.unescape(value)
        elif isinstance(value, dict):
            cleaned[key] = clean_metadata(value)
        elif isinstance(value, list):
            cleaned[key] = [html.unescape(v) if isinstance(v, str) else v for v in value]
        else:
            cleaned[key] = value
    return cleaned
