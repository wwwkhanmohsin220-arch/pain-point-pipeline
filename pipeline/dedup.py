"""Ingestion-side deduplication for the pain-point pipeline.

Filters out records that have already been processed in a previous run, using
a triple-key strategy:
  1. Source key    : ``{source}:{source_id}``  — exact identity per record.
  2. Text-only hash: SHA-256 of ``normalized_text`` (lowercased/stripped)
                     — catches cross-source syndication duplicates.
  3. Composite hash: SHA-256 of ``{source}:{source_id}:{normalized_text}``
                     — stored per-record to prevent collision on empty text.

The registry is persisted to a local JSON file between daily runs.  Entries
older than ``ttl_days`` are evicted automatically to keep the file bounded.

Writes are atomic (write-then-rename) so a crash mid-save cannot corrupt the
existing registry.

Usage
-----
    from pipeline.dedup import Deduplicator

    dedup = Deduplicator()
    new_records, skipped = dedup.filter_records(raw_records)
    print(f"Kept {len(new_records)}, skipped {skipped} duplicates.")
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple


_DEFAULT_REGISTRY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "db",
    "seen_records.json",
)


class Deduplicator:
    """Filter duplicate records before they reach the AI scoring pipeline."""

    def __init__(
        self,
        registry_path: Optional[str] = None,
        ttl_days: int = 30,
    ) -> None:
        self.registry_path = registry_path or _DEFAULT_REGISTRY
        self.ttl_days = ttl_days
        # In-memory registry: key -> ingestion ISO timestamp
        self._source_keys: Dict[str, str] = {}
        self._text_hashes: Dict[str, str] = {}   # text-only: cross-source dedup
        self._composite_hashes: Dict[str, str] = {}  # source+id+text: per-record fingerprint
        self._load_registry()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def filter_records(
        self,
        records: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Return only unseen records and the count of duplicates skipped.

        After filtering, the registry is evicted (TTL) and persisted atomically.
        """
        new_records: List[Dict[str, Any]] = []
        skipped = 0

        for record in records:
            if self._is_duplicate(record):
                skipped += 1
                continue
            self._register(record)
            new_records.append(record)

        self._evict_expired()
        self._save_registry()

        return new_records, skipped

    def reset(self) -> None:
        """Clear the in-memory and on-disk registry.  For testing / debug only."""
        self._source_keys = {}
        self._text_hashes = {}
        self._composite_hashes = {}
        self._save_registry()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_duplicate(self, record: Dict[str, Any]) -> bool:
        if self._source_key(record) in self._source_keys:
            return True
        text = (record.get("normalized_text") or "").lower().strip()
        if text and self._text_hash(text) in self._text_hashes:
            return True
        return False

    def _register(self, record: Dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._source_keys[self._source_key(record)] = now
        text = (record.get("normalized_text") or "").lower().strip()
        if text:
            self._text_hashes[self._text_hash(text)] = now
        self._composite_hashes[self._compute_content_hash(record)] = now

    @staticmethod
    def _source_key(record: Dict[str, Any]) -> str:
        source = record.get("source") or ""
        source_id = record.get("source_id") or ""
        return f"{source}:{source_id}"

    @staticmethod
    def _text_hash(text: str) -> str:
        """SHA-256 of normalized text only — for cross-source syndication dedup."""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _compute_content_hash(record: Dict[str, Any]) -> str:
        """SHA-256 of composite string (source+id+text) — prevents empty-text collisions."""
        source = record.get("source") or ""
        source_id = record.get("source_id") or ""
        text = (record.get("normalized_text") or "").lower().strip()
        raw = f"{source}:{source_id}:{text}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _evict_expired(self) -> None:
        """Remove registry entries older than self.ttl_days."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.ttl_days)

        def _keep(ts: str) -> bool:
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt >= cutoff
            except Exception:
                return True  # keep on parse error (safe default)

        self._source_keys = {k: v for k, v in self._source_keys.items() if _keep(v)}
        self._text_hashes = {k: v for k, v in self._text_hashes.items() if _keep(v)}
        self._composite_hashes = {k: v for k, v in self._composite_hashes.items() if _keep(v)}

    # ------------------------------------------------------------------
    # Registry persistence
    # ------------------------------------------------------------------

    def _load_registry(self) -> None:
        try:
            if os.path.exists(self.registry_path):
                with open(self.registry_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._source_keys = data.get("source_keys", {})
                self._text_hashes = data.get("text_hashes", {})
                self._composite_hashes = data.get("composite_hashes", {})
        except Exception:
            # Corrupted or missing — start fresh
            self._source_keys = {}
            self._text_hashes = {}
            self._composite_hashes = {}

    def _save_registry(self) -> None:
        """Atomically write the registry to disk (write-then-rename)."""
        os.makedirs(os.path.dirname(self.registry_path), exist_ok=True)
        data = {
            "source_keys": self._source_keys,
            "text_hashes": self._text_hashes,
            "composite_hashes": self._composite_hashes,
        }
        # Write to a temp file in the same directory, then atomically rename
        dir_name = os.path.dirname(self.registry_path)
        try:
            fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                os.replace(tmp_path, self.registry_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as exc:
            print(f"[Deduplicator] WARNING: Could not save registry: {exc}")
