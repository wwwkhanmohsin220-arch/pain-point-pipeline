"""Simple Hacker News scraper using the public Algolia search API."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
from urllib.request import urlopen

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper

HN_SEARCH_BASE = "https://hn.algolia.com/api/v1/search_by_date"


class HackerNewsScraper(BaseScraper):
    """Fetch raw HN posts for a list of topic queries."""

    def __init__(self, search_base: str = HN_SEARCH_BASE) -> None:
        super().__init__(source_name="hackernews")
        self.search_base = search_base.rstrip("/")

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        topics = kwargs.get("topics") or [
            "frustrated with",
            "worst part of",
            "alternative to",
            "is there a tool",
            "hate using",
            "missing feature",
        ]
        limit = int(kwargs.get("limit", 20))
        pages = int(kwargs.get("pages", 3))
        tags = kwargs.get("tags", "story,ask_hn")
        return self.scrape_topics(topics=topics, limit=limit, pages=pages, tags=tags)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 20,
        pages: int = 3,
        tags: str = "story,ask_hn",
    ) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        for topic in topics:
            watermark_key = f"hackernews:{topic}"
            watermark = self._load_watermark(watermark_key)
            watermark_epoch = None
            if watermark:
                try:
                    from datetime import datetime
                    cleaned = watermark.replace("Z", "+00:00")
                    dt = datetime.fromisoformat(cleaned)
                    watermark_epoch = int(dt.timestamp())
                except Exception:
                    pass

            topic_records: List[Dict[str, Any]] = []
            for page in range(pages):
                payload = self._search(topic=topic, limit=limit, tags=tags, page=page, watermark_epoch=watermark_epoch)
                if not payload:
                    break
                
                hits = payload.get("hits", [])
                if not isinstance(hits, list) or not hits:
                    break
                
                for hit in hits:
                    object_id = hit.get("objectID")
                    if not object_id or object_id in seen_ids:
                        continue
                    seen_ids.add(object_id)
                    topic_records.append(self._build_record(hit))

                # Respect rate limits between page requests
                time.sleep(0.5)

                # Dynamic pagination check: nbPages indicates total available pages
                nb_pages = payload.get("nbPages", 0)
                if page >= nb_pages - 1:
                    break

            if topic_records:
                self._update_watermark_from_records(watermark_key, topic_records)
                records.extend(topic_records)

        return records

    def _search(
        self,
        *,
        topic: str,
        limit: int,
        tags: str,
        page: int,
        watermark_epoch: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        query_params = {
            "query": topic,
            "tags": tags,
            "hitsPerPage": limit,
            "page": page,
        }
        if watermark_epoch is not None:
            query_params["numericFilters"] = f"created_at_i>{watermark_epoch}"

        params = urlencode(query_params)
        url = f"{self.search_base}?{params}"
        payload = self._fetch_json(url)
        return payload if isinstance(payload, dict) else None

    def _build_record(self, hit: Dict[str, Any]) -> Dict[str, Any]:
        object_id = hit.get("objectID")
        discussion_url = f"https://news.ycombinator.com/item?id={object_id}"
        raw_text = hit.get("story_text") or hit.get("comment_text") or hit.get("title")

        record = self.build_record(
            source_id=str(object_id) if object_id is not None else "",
            source_url=discussion_url,
            author=hit.get("author"),
            title=hit.get("title"),
            text=raw_text,
            normalized_text=raw_text,
            published_at=hit.get("created_at"),
            metadata={
                "points": hit.get("points"),
                "num_comments": hit.get("num_comments"),
                "story_url": hit.get("url"),
                "story_text": hit.get("story_text"),
                "comment_text": hit.get("comment_text"),
                "tags": hit.get("_tags"),
                "topic_match": hit.get("query"),
                "discussion_url": discussion_url,
            },
        )
        return normalize_record(record)

    @staticmethod
    def _fetch_json(url: str) -> Any:
        retries = 3
        backoff = 1.0
        for attempt in range(retries):
            try:
                with urlopen(url, timeout=20) as response:
                    return json.loads(response.read().decode("utf-8"))
            except Exception:
                if attempt < retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                else:
                    return None
