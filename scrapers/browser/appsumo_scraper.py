"""AppSumo reviews and Q&As scraper using Playwright and Next.js __NEXT_DATA__."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class AppSumoScraper(BaseScraper):
    """Fetch AppSumo product reviews, questions, and replies using Playwright automation."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="appsumo")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect review and Q&A records for default or user-provided topics."""
        topics = kwargs.get("topics") or [
            "email marketing",
            "crm",
            "ai writing",
        ]
        limit = int(kwargs.get("limit", 5))
        headless = kwargs.get("headless", self.headless)

        return self.scrape_topics(topics=topics, limit=limit, headless=headless)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 5,
        headless: bool = False,
    ) -> List[Dict[str, Any]]:
        """Query AppSumo product pages matching each topic, retrieve and parse reviews/Q&As."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=headless,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-blink-features=AutomationControlled",
                    ]
                )
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/122.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080}
                )
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                """)
                page = context.new_page()

                for topic in topics:
                    watermark_key = f"appsumo:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # Discover AppSumo product URLs via DuckDuckGo HTML search
                    query = f"site:appsumo.com/products/ {topic}"
                    search_url = f"https://html.duckduckgo.com/html/?{urllib.parse.urlencode({'q': query})}"
                    
                    print(f"Discovering AppSumo product URLs via DDG: {search_url}")
                    product_urls: List[str] = []
                    try:
                        req = urllib.request.Request(
                            search_url,
                            headers={
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                                               "Chrome/122.0.0.0 Safari/537.36"
                            }
                        )
                        with urllib.request.urlopen(req, timeout=15) as response:
                            html = response.read().decode("utf-8")
                            soup = BeautifulSoup(html, "html.parser")
                            results = soup.find_all("div", class_="result")
                            
                            for r in results:
                                title_el = r.find("a", class_="result__url")
                                if title_el:
                                    href = title_el.get("href", "")
                                    target_url = ""
                                    if "uddg=" in href:
                                        parsed_href = urllib.parse.urlparse(href)
                                        query_params = urllib.parse.parse_qs(parsed_href.query)
                                        if "uddg" in query_params:
                                            target_url = query_params["uddg"][0]
                                    elif "appsumo.com/products/" in href:
                                        target_url = href
                                        
                                    if target_url and "appsumo.com/products/" in target_url:
                                        target_url = target_url.split("?")[0].split("#")[0]
                                        if target_url not in product_urls:
                                            product_urls.append(target_url)
                    except Exception as e:
                        print(f"Error discovering products via DuckDuckGo: {e}")
                        continue

                    print(f"Found {len(product_urls)} product URLs for topic '{topic}'")
                    
                    topic_records: List[Dict[str, Any]] = []

                    # Process each product detail page up to the specified limit
                    for url in product_urls[:limit]:
                        print(f"Navigating to product page: {url}")
                        
                        loaded_successfully = False
                        for navigate_attempt in range(3):
                            try:
                                page.goto(url, timeout=30000)
                                # Wait for dynamic loading structure of NEXT_DATA to attach to the DOM
                                page.wait_for_selector("script#__NEXT_DATA__", state="attached", timeout=10000)
                                loaded_successfully = True
                                break
                            except Exception as e:
                                print(f"Error loading product page {url} (attempt {navigate_attempt + 1}): {e}")
                                page.wait_for_timeout(2000)
                                
                        if not loaded_successfully:
                            print(f"Failed to load product page {url} after 3 attempts.")
                            continue

                        # Extract Next.js pre-rendered hydration data
                        html = page.content()
                        soup = BeautifulSoup(html, "html.parser")
                        next_data_el = soup.find("script", id="__NEXT_DATA__")
                        if not next_data_el:
                            print(f"No __NEXT_DATA__ tag found on page: {url}")
                            continue

                        try:
                            data = json.loads(next_data_el.string or "")
                            page_props = data.get("props", {}).get("pageProps", {})
                            deal_slug = page_props.get("dealSlug") or url.rstrip("/").split("/")[-1]
                            
                            questions_data = page_props.get("questions", {})
                            reviews_data = page_props.get("reviews", {})
                            
                            q_comments = questions_data.get("comments", [])
                            r_comments = reviews_data.get("comments", [])
                            
                            print(f"Parsing {len(q_comments)} questions and {len(r_comments)} reviews for '{deal_slug}'")
                            
                            # Parse Questions recursively
                            for comment in q_comments:
                                records_extracted = self._parse_comment(
                                    comment_node=comment,
                                    post_type="question",
                                    deal_slug=deal_slug,
                                    url=url,
                                    watermark=watermark,
                                    seen_ids=seen_ids,
                                    topic=topic
                                )
                                topic_records.extend(records_extracted)
                                
                            # Parse Reviews recursively
                            for comment in r_comments:
                                records_extracted = self._parse_comment(
                                    comment_node=comment,
                                    post_type="review",
                                    deal_slug=deal_slug,
                                    url=url,
                                    watermark=watermark,
                                    seen_ids=seen_ids,
                                    topic=topic
                                )
                                topic_records.extend(records_extracted)
                                
                        except Exception as parse_err:
                            print(f"Error parsing hydrated Next.js state for {url}: {parse_err}")
                            continue

                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)

                    time.sleep(2)

                browser.close()

        except Exception as e:
            print(f"Playwright error during AppSumo scrape: {e}")

        return records

    def _parse_comment(
        self,
        *,
        comment_node: Dict[str, Any],
        post_type: str,
        deal_slug: str,
        url: str,
        watermark: Optional[str],
        seen_ids: set,
        topic: str
    ) -> List[Dict[str, Any]]:
        """Recursively ingest comment details and all children replies."""
        records: List[Dict[str, Any]] = []

        comment_id = comment_node.get("id")
        created_str = comment_node.get("created")

        # Watermark delta filtering
        if watermark and created_str:
            if created_str <= watermark:
                # If this comment is older than or equal to the watermark, skip it
                # Note: replies (children) could theoretically be newer, but if the parent
                # comment was already scraped, we also skip processing replies to keep it clean.
                return records

        body_text = comment_node.get("comment", "")
        title_text = comment_node.get("title") or f"Comment on {deal_slug}"
        
        user_node = comment_node.get("user") or {}
        author_name = (
            user_node.get("display_name")
            or user_node.get("username")
            or user_node.get("first_name")
            or "AppSumo User"
        )
        
        rating = comment_node.get("rating")
        source_id = f"appsumo_{post_type}_{comment_id}"

        if source_id not in seen_ids and len(body_text.strip()) > 10:
            seen_ids.add(source_id)
            record = self.build_record(
                source_id=source_id,
                source_url=f"{url}#comment-{comment_id}" if comment_id else url,
                author=author_name,
                title=title_text,
                text=body_text,
                normalized_text=body_text,
                published_at=created_str,
                metadata={
                    "topic": topic,
                    "deal_slug": deal_slug,
                    "post_type": post_type,
                    "rating": rating,
                    "up_votes": comment_node.get("up_votes", 0),
                    "parent_id": comment_node.get("parent_id")
                }
            )
            records.append(normalize_record(record))

        # Recurse children (replies)
        children = comment_node.get("children")
        if children and isinstance(children, list):
            for child in children:
                child_records = self._parse_comment(
                    comment_node=child,
                    post_type="reply",
                    deal_slug=deal_slug,
                    url=url,
                    watermark=watermark,
                    seen_ids=seen_ids,
                    topic=topic
                )
                records.extend(child_records)

        return records
