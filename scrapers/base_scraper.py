"""Shared scraper base utilities for source collectors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import json
import os
from typing import Any, Dict, Iterable, List, Optional


class BaseScraper(ABC):
    """Common helpers for source-specific scrapers."""

    source_name: str
    ignore_watermarks: bool

    def __init__(self, source_name: str, ignore_watermarks: bool = False) -> None:
        self.source_name = source_name
        self.ignore_watermarks = ignore_watermarks
        # base_scraper.py is in scrapers/, .env and watermarks.json are in parent directory
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.watermarks_path = os.path.join(base_dir, "watermarks.json")

        # Load environment variables from local .env if it exists
        try:
            env_path = os.path.join(base_dir, ".env")
            if os.path.exists(env_path):
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip()
                        if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                            v = v[1:-1]
                        # Set env var if not already present in environment
                        if k and k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass

    @abstractmethod
    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect raw or normalized records from the source."""

    def build_record(
        self,
        *,
        source_id: str,
        source_url: str,
        author: Optional[str],
        title: Optional[str],
        text: Optional[str],
        normalized_text: Optional[str],
        published_at: Optional[str],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Return the shared record shape used by downstream processing."""
        return {
            "source": self.source_name,
            "source_id": source_id,
            "source_url": source_url,
            "author": author,
            "title": title,
            "text": text,
            "normalized_text": normalized_text,
            "published_at": published_at,
            "metadata": metadata or {},
        }

    def _load_watermark(self, key: str) -> Optional[str]:
        """Read a watermark timestamp from the local watermarks.json file."""
        if getattr(self, "ignore_watermarks", False):
            return None
        try:
            if os.path.exists(self.watermarks_path):
                with open(self.watermarks_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data.get(key)
        except Exception:
            pass
        return None

    def _save_watermark(self, key: str, timestamp: str) -> None:
        """Update and write a watermark timestamp to the local watermarks.json file."""
        try:
            data = {}
            if os.path.exists(self.watermarks_path):
                try:
                    with open(self.watermarks_path, "r", encoding="utf-8") as f:
                        existing = json.load(f)
                        if isinstance(existing, dict):
                            data = existing
                except Exception:
                    pass
            data[key] = timestamp
            with open(self.watermarks_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _update_watermark_from_records(self, key: str, records: List[Dict[str, Any]]) -> None:
        """Extract the newest record timestamp and advance the watermark forward."""
        if not records:
            return
        timestamps = []
        for r in records:
            published_at = r.get("published_at")
            if published_at:
                timestamps.append(published_at)
        if timestamps:
            newest = max(timestamps)
            current = self._load_watermark(key)
            if not current or newest > current:
                self._save_watermark(key, newest)

    @staticmethod
    def utc_now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()
