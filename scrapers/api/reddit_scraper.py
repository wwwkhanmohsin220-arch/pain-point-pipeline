"""Credential-free Reddit scraper using public JSON and RSS feeds."""

from __future__ import annotations

import json
import os
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen

from extractors.clean import merge_text_parts
from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class RedditScraper(BaseScraper):
    """Collect posts from Reddit via public JSON or RSS endpoints."""

    def __init__(self) -> None:
        super().__init__(source_name="reddit")
        # Follow Reddit's guidelines for distinct User-Agents
        self.user_agent = os.getenv(
            "REDDIT_USER_AGENT", 
            "windows:universal-pain-point-mining-scraper:v0.1 (by /u/mohsin_dev)"
        )

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        subreddits = kwargs.get("subreddits") or kwargs.get("topics")
        subreddit_name = kwargs.get("subreddit_name")
        limit = int(kwargs.get("limit", 25))
        sort = kwargs.get("sort", "hot")

        if subreddit_name and not subreddits:
            subreddits = [subreddit_name]
        elif not subreddits:
            subreddits = ["SaaS", "Entrepreneur", "smallbusiness"]

        if isinstance(subreddits, str):
            subreddits = [subreddits]

        all_records: List[Dict[str, Any]] = []
        for sub in subreddits:
            records = self.scrape_subreddit(subreddit_name=sub, limit=limit, sort=sort)
            all_records.extend(records)
        return all_records

    def scrape_subreddit(
        self,
        *,
        subreddit_name: str,
        limit: int = 25,
        sort: str = "hot",
    ) -> List[Dict[str, Any]]:
        watermark_key = f"reddit:{subreddit_name}"
        watermark = self._load_watermark(watermark_key)

        # 1. Try JSON first for richer metadata (score, comments)
        url = f"https://www.reddit.com/r/{subreddit_name}/{sort}.json?limit={limit}"
        payload = self._fetch_json(url)
        if isinstance(payload, dict):
            data_block = payload.get("data", {})
            children = data_block.get("children", [])
            if isinstance(children, list) and children:
                records: List[Dict[str, Any]] = []
                for child in children:
                    child_data = child.get("data")
                    if isinstance(child_data, dict):
                        record = self._child_to_record(child_data, subreddit_name)
                        # Break early if post is older than or equal to the watermark
                        if watermark and record.get("published_at") and record.get("published_at") <= watermark:
                            break
                        records.append(record)
                
                if records:
                    self._update_watermark_from_records(watermark_key, records)
                return records

        # 2. Fallback to public RSS if JSON fails or is rate limited
        rss_records = self.scrape_subreddit_rss(subreddit_name, limit, watermark)
        if rss_records:
            self._update_watermark_from_records(watermark_key, rss_records)
        return rss_records

    def scrape_subreddit_rss(
        self, 
        subreddit_name: str, 
        limit: int = 25, 
        watermark: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        url = f"https://www.reddit.com/r/{subreddit_name}/hot.rss"
        xml_content = self._fetch_url(url)
        if not xml_content:
            return []

        try:
            root = ET.fromstring(xml_content)
        except Exception:
            return []

        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall("atom:entry", ns)
        
        records: List[Dict[str, Any]] = []
        for entry in entries:
            record = self._rss_entry_to_record(entry, subreddit_name, ns)
            if record:
                # Break early if post is older than or equal to the watermark
                if watermark and record.get("published_at") and record.get("published_at") <= watermark:
                    break
                records.append(record)
                if len(records) >= limit:
                    break
        return records

    def _child_to_record(self, data: Dict[str, Any], subreddit_name: str) -> Dict[str, Any]:
        title = data.get("title")
        raw_text = data.get("selftext")
        normalized_text = merge_text_parts(title, raw_text)

        permalink = data.get("permalink", "")
        source_url = f"https://www.reddit.com{permalink}" if permalink else ""

        record = self.build_record(
            source_id=str(data.get("id", "")),
            source_url=source_url,
            author=data.get("author"),
            title=title,
            text=raw_text,
            normalized_text=normalized_text,
            published_at=data.get("created_utc"),
            metadata={
                "subreddit": subreddit_name,
                "score": data.get("score"),
                "num_comments": data.get("num_comments"),
                "permalink": permalink,
                "over_18": data.get("over_18"),
                "url": data.get("url"),
            },
        )
        return normalize_record(record)

    def _rss_entry_to_record(self, entry: Any, subreddit_name: str, ns: Dict[str, str]) -> Optional[Dict[str, Any]]:
        title_el = entry.find("atom:title", ns)
        title = title_el.text if title_el is not None else ""

        content_el = entry.find("atom:content", ns)
        raw_text = content_el.text if content_el is not None else ""

        link_el = entry.find("atom:link", ns)
        source_url = link_el.attrib.get("href") if link_el is not None else ""

        author_el = entry.find("atom:author", ns)
        author = None
        if author_el is not None:
            name_el = author_el.find("atom:name", ns)
            if name_el is not None:
                author = name_el.text
                if author.startswith("/u/"):
                    author = author[3:]

        id_el = entry.find("atom:id", ns)
        source_id = ""
        if id_el is not None and id_el.text:
            source_id = id_el.text.split("_")[-1]

        published_el = entry.find("atom:updated", ns)
        published_at = published_el.text if published_el is not None else None

        normalized_text = merge_text_parts(title, raw_text)

        record = self.build_record(
            source_id=source_id,
            source_url=source_url,
            author=author,
            title=title,
            text=raw_text,
            normalized_text=normalized_text,
            published_at=published_at,
            metadata={
                "subreddit": subreddit_name,
                "score": None,
                "num_comments": None,
                "over_18": None,
                "url": source_url,
            },
        )
        return normalize_record(record)

    def _fetch_url(self, url: str) -> Optional[bytes]:
        retries = 3
        backoff = 1.0
        req = Request(url, headers={"User-Agent": self.user_agent})
        for attempt in range(retries):
            try:
                with urlopen(req, timeout=20) as response:
                    return response.read()
            except Exception:
                if attempt < retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                else:
                    return None

    def _fetch_json(self, url: str) -> Any:
        content = self._fetch_url(url)
        if content:
            try:
                return json.loads(content.decode("utf-8"))
            except Exception:
                pass
        return None
