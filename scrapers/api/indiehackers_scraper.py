"""Indie Hackers scraper using their public Algolia endpoint."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper

IH_APP_ID = "N86T1R3OWZ"
IH_API_KEY = "5140dac5e87f47346abbda1a34ee70c3"


class IndieHackersScraper(BaseScraper):
    """Fetch raw Indie Hackers discussions using their public Algolia search API."""

    def __init__(self, app_id: str = IH_APP_ID, api_key: str = IH_API_KEY) -> None:
        super().__init__(source_name="indiehackers")
        self.app_id = app_id
        self.api_key = api_key
        self.search_url = f"https://{self.app_id}-dsn.algolia.net/1/indexes/*/queries"

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect records for default or user-provided topic queries."""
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
        return self.scrape_topics(topics=topics, limit=limit, pages=pages)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 20,
        pages: int = 3,
    ) -> List[Dict[str, Any]]:
        """Query each topic sequentially, applying watermarks and deduplicating."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        for topic in topics:
            watermark_key = f"indiehackers:{topic}"
            watermark = self._load_watermark(watermark_key)
            watermark_ms = None
            if watermark:
                try:
                    # watermark is ISO-8601 string: e.g., 2026-08-19T01:21:35+00:00
                    cleaned = watermark.replace("Z", "+00:00")
                    dt = datetime.fromisoformat(cleaned)
                    watermark_ms = int(dt.timestamp() * 1000)
                except Exception:
                    pass

            topic_records: List[Dict[str, Any]] = []
            for page in range(pages):
                payload = self._search(
                    topic=topic,
                    limit=limit,
                    page=page,
                    watermark_ms=watermark_ms
                )
                if not payload:
                    break

                hits = payload.get("hits", [])
                if not isinstance(hits, list) or not hits:
                    break

                for hit in hits:
                    item_id = hit.get("itemId")
                    if not item_id or item_id in seen_ids:
                        continue
                    seen_ids.add(item_id)
                    topic_records.append(self._build_record(hit, topic))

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
        page: int,
        watermark_ms: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Construct the search request body and query the Algolia endpoint."""
        params_dict = {
            "query": topic,
            "hitsPerPage": limit,
            "page": page,
        }
        if watermark_ms is not None:
            # Algolia filter on publishedTimestamp in milliseconds
            params_dict["numericFilters"] = f"publishedTimestamp>{watermark_ms}"

        params_str = urlencode(params_dict)

        body = {
            "requests": [
                {
                    "indexName": "discussions_createdTimestamp_desc",
                    "params": params_str
                }
            ]
        }

        headers = {
            "Content-Type": "application/json",
            "x-algolia-application-id": self.app_id,
            "x-algolia-api-key": self.api_key,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            )
        }

        req = Request(
            self.search_url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST"
        )

        retries = 3
        backoff = 1.0
        for attempt in range(retries):
            try:
                with urlopen(req, timeout=20) as response:
                    res_data = json.loads(response.read().decode("utf-8"))
                    results = res_data.get("results", [])
                    if results and isinstance(results[0], dict):
                        return results[0]
            except Exception:
                if attempt < retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                else:
                    return None
        return None

    def _build_record(self, hit: Dict[str, Any], topic: str) -> Dict[str, Any]:
        """Convert an Algolia search hit to a standardized pipeline record."""
        item_id = hit.get("itemId", "")
        discussion_url = f"https://www.indiehackers.com/post/{item_id}"

        # Get author
        usernames = hit.get("usernames")
        author = (
            usernames[0]
            if isinstance(usernames, list) and usernames
            else hit.get("username")
        )

        # Parse publishedTimestamp (ms) into ISO-8601 string
        published_at_iso = None
        pub_ts = hit.get("publishedTimestamp") or hit.get("createdTimestamp")
        if pub_ts is not None:
            try:
                dt = datetime.fromtimestamp(pub_ts / 1000.0, tz=timezone.utc)
                published_at_iso = dt.isoformat()
            except Exception:
                pass

        record = self.build_record(
            source_id=str(item_id),
            source_url=discussion_url,
            author=author,
            title=hit.get("title"),
            text=hit.get("body"),
            normalized_text=hit.get("body"),
            published_at=published_at_iso,
            metadata={
                "num_comments": hit.get("numComments") or hit.get("numReplies"),
                "num_likes": hit.get("numLikes") or hit.get("numUpvotes"),
                "num_views": hit.get("numViews"),
                "item_type": hit.get("itemType"),
                "topic_match": topic,
                "discussion_url": discussion_url,
            },
        )
        return normalize_record(record)
