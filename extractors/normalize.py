"""Normalization helpers for scraped source records."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, urlencode, urlparse

from extractors.clean import clean_metadata, clean_text


def normalize_text(value: Optional[str]) -> Optional[str]:
    return clean_text(value)


def normalize_author(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    normalized = clean_text(value)
    return normalized.lower() if normalized else None


def normalize_url(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    try:
        parsed = urlparse(normalized)
        if parsed.query:
            qsl = parse_qsl(parsed.query)
            clean_qsl = [
                (k, v) for k, v in qsl 
                if not k.lower().startswith("utm_") 
                and k.lower() not in ("ref", "campaign", "fbclid", "gclid")
            ]
            if clean_qsl:
                query = urlencode(clean_qsl)
            else:
                query = ""
            parsed = parsed._replace(query=query)
        return parsed.geturl()
    except Exception:
        return normalized


def normalize_timestamp(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        # Try to parse standard ISO formats
        try:
            # Replace trailing Z with +00:00 to support ISO parsing across Python versions
            cleaned = stripped.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
        # Try parsing standard email format (HTTP header style, e.g. "Wed, 24 Aug 2026 18:41:09 GMT")
        try:
            import email.utils
            dt = email.utils.parsedate_to_datetime(stripped)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            pass
        return stripped
    return str(value)


def normalize_record(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        **record,
        "source": record.get("source"),
        "source_id": record.get("source_id"),
        "source_url": normalize_url(record.get("source_url")),
        "author": normalize_author(record.get("author")),
        "title": normalize_text(record.get("title")),
        "text": normalize_text(record.get("text")),
        "normalized_text": normalize_text(record.get("normalized_text")),
        "published_at": normalize_timestamp(record.get("published_at")),
        "metadata": clean_metadata(record.get("metadata")),
    }
