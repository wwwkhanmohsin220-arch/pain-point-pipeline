"""Freelancer projects scraper using Freelancer.com public REST API."""

from __future__ import annotations

import json
import urllib.request
import urllib.parse
import ssl
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class FreelancerScraper(BaseScraper):
    """Fetch Freelancer active projects using their public REST API."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="freelancer")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect project records for default or user-provided topics."""
        topics = kwargs.get("topics") or [
            "python",
            "web scraping",
            "automation",
        ]
        limit = int(kwargs.get("limit", 10))
        return self.scrape_topics(topics=topics, limit=limit)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Query Freelancer active projects matching each topic, retrieve and parse."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        for topic in topics:
            watermark_key = f"freelancer:{topic}"
            watermark = self._load_watermark(watermark_key)

            # Build request URL
            params = {
                "limit": limit,
                "job_details": "true",
                "full_description": "true",
                "query": topic,
            }
            query_string = urllib.parse.urlencode(params)
            url = f"https://www.freelancer.com/api/projects/0.1/projects/active/?{query_string}"
            
            print(f"Querying Freelancer active projects API for topic '{topic}': {url}")
            
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
                    }
                )
                with urllib.request.urlopen(req, context=ctx, timeout=15) as response:
                    data = json.loads(response.read().decode('utf-8'))
                    if data.get("status") != "success":
                        print(f"API returned unsuccessful status for topic '{topic}': {data}")
                        continue
                        
                    projects = data.get("result", {}).get("projects", [])
                    print(f"Found {len(projects)} active projects for topic '{topic}'")
                    
                    topic_records: List[Dict[str, Any]] = []
                    
                    for p in projects:
                        project_id = p.get("id")
                        if not project_id:
                            continue
                            
                        source_id = f"freelancer_{project_id}"
                        if source_id in seen_ids:
                            continue
                            
                        # Parse submitdate UNIX timestamp to ISO string
                        submitdate = p.get("submitdate")
                        published_at = None
                        if submitdate:
                            try:
                                published_at = datetime.fromtimestamp(int(submitdate), tz=timezone.utc).isoformat()
                            except Exception as e:
                                print(f"Error parsing submitdate {submitdate}: {e}")
                                
                        # Watermark filter
                        if watermark and published_at:
                            if published_at <= watermark:
                                continue
                                
                        seo_url = p.get("seo_url")
                        source_url = f"https://www.freelancer.com/projects/{seo_url}" if seo_url else f"https://www.freelancer.com/projects/view-project/{project_id}"
                        
                        title = p.get("title")
                        description = p.get("description") or p.get("preview_description")
                        
                        # Currency details
                        currency_info = p.get("currency") or {}
                        currency_code = currency_info.get("code")
                        
                        # Budget details
                        budget_info = p.get("budget") or {}
                        budget_min = budget_info.get("minimum")
                        budget_max = budget_info.get("maximum")
                        
                        # Skills/Jobs details
                        jobs_list = p.get("jobs") or []
                        skills = [job.get("name") for job in jobs_list if job.get("name")]
                        
                        metadata = {
                            "topic": topic,
                            "type": p.get("type"),  # fixed vs hourly
                            "budget_min": budget_min,
                            "budget_max": budget_max,
                            "currency": currency_code,
                            "skills": skills
                        }
                        
                        record = self.build_record(
                            source_id=source_id,
                            source_url=source_url,
                            author="Freelancer Client",
                            title=title,
                            text=description,
                            normalized_text=description,
                            published_at=published_at,
                            metadata=metadata
                        )
                        
                        # Normalize record through centralized cleaner & normalizer
                        normalized = normalize_record(record)
                        topic_records.append(normalized)
                        seen_ids.add(source_id)
                        
                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)
                        
            except Exception as e:
                print(f"Error scraping topic '{topic}' from Freelancer: {e}")
                
        return records
