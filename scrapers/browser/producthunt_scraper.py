"""Product Hunt reviews and discussions scraper using Playwright and BeautifulSoup."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class ProductHuntScraper(BaseScraper):
    """Fetch Product Hunt product comments and discussions using Playwright automation."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="producthunt")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect comment records for default or user-provided topics."""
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
        """Query Product Hunt post pages matching each topic, retrieve and parse comments."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        profile_dir = os.path.join(base_dir, "scratch", "producthunt_profile")

        try:
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=profile_dir,
                    headless=headless,
                    viewport={"width": 1920, "height": 1080},
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-blink-features=AutomationControlled",
                    ]
                )
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                """)
                page = context.pages[0] if context.pages else context.new_page()

                for topic in topics:
                    watermark_key = f"producthunt:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # Discover Product Hunt post URLs via Yahoo search over urllib
                    product_urls = self._discover_product_urls_via_yahoo(topic=topic, limit=limit)
                    print(f"Found {len(product_urls)} product URLs for topic '{topic}'")
                    
                    topic_records: List[Dict[str, Any]] = []

                    # Process each product detail page up to the specified limit
                    for url in product_urls[:limit]:
                        print(f"Navigating to product page: {url}")
                        
                        loaded_successfully = False
                        for navigate_attempt in range(3):
                            try:
                                page.goto(url, timeout=30000)
                                page.wait_for_timeout(3000)

                                # Check for Cloudflare Turnstile block and skip if blocked
                                title = (page.title() or "").lower()
                                if "just a moment" in title or "attention required" in title or "checking your browser" in title or "cloudflare" in title:
                                    print(f"Cloudflare Turnstile block detected on Product Hunt for: {url}. Skipping.")
                                    break
                                
                                # Scroll down to trigger lazy loading of comments
                                for _ in range(4):
                                    page.evaluate("window.scrollBy(0, 800)")
                                    page.wait_for_timeout(500)
                                    
                                # Wait for comment divs to render
                                try:
                                    page.wait_for_selector('div[id^="comment-"]', timeout=8000)
                                except Exception:
                                    pass
                                    
                                loaded_successfully = True
                                break
                            except Exception as e:
                                print(f"Error loading product page {url} (attempt {navigate_attempt + 1}): {e}")
                                page.wait_for_timeout(2000)
                                
                        if not loaded_successfully:
                            print(f"Failed to load product page {url} after 3 attempts.")
                            continue

                        # Extract Product Hunt comments
                        html = page.content()
                        soup = BeautifulSoup(html, "html.parser")
                        
                        product_name = url.rstrip("/").split("/")[-1]
                        title_tag = soup.find("h1")
                        if title_tag:
                            # Clean "Product Name - Subtitle..." -> "Product Name"
                            product_name = title_tag.text.strip().split("-")[0].split("—")[0].strip()

                        comment_divs = soup.find_all("div", id=re.compile(r"^comment-\d+$"))
                        print(f"Parsing {len(comment_divs)} comment cards for '{product_name}'")

                        for idx, div in enumerate(comment_divs):
                            try:
                                comment_id = div.get("id")
                                
                                # 1. Author Name
                                author_btn = div.find("button", id=lambda val: val and val.endswith("-author-trigger"))
                                author_name = author_btn.text.strip() if author_btn else "Product Hunt User"
                                
                                # 2. Text Body
                                text_div = div.find("div", class_="prose")
                                text_body = text_div.text.strip() if text_div else ""
                                
                                if len(text_body.strip()) < 10:
                                    continue

                                # 3. Upvotes / Score
                                votes = 0
                                vote_btn = div.find(attrs={"data-test": "action-bar-vote-button"})
                                if vote_btn:
                                    vote_text = vote_btn.text.strip()
                                    match = re.search(r'\((\d+)\)', vote_text)
                                    if match:
                                        votes = int(match.group(1))

                                # 4. Relative Date & Normalized Date
                                time_el = div.find("time")
                                relative_time = time_el.text.strip() if time_el else "just now"
                                published_at_iso = self._parse_relative_time(relative_time)

                                # Filter using watermark
                                if watermark and published_at_iso:
                                    if published_at_iso <= watermark:
                                        continue

                                source_id = f"producthunt_{comment_id}"

                                if source_id not in seen_ids:
                                    seen_ids.add(source_id)
                                    record = self.build_record(
                                        source_id=source_id,
                                        source_url=f"{url}#{comment_id}",
                                        author=author_name,
                                        title=f"Comment on {product_name}",
                                        text=text_body,
                                        normalized_text=text_body,
                                        published_at=published_at_iso,
                                        metadata={
                                            "topic": topic,
                                            "product_name": product_name,
                                            "up_votes": votes,
                                            "relative_time": relative_time
                                        }
                                    )
                                    topic_records.append(normalize_record(record))
                            except Exception as card_err:
                                print(f"Error parsing comment card index {idx} on {url}: {card_err}")
                                continue

                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)

                    time.sleep(2)

                context.close()

        except Exception as e:
            print(f"Playwright error during Product Hunt scrape: {e}")

        return records

    def _parse_relative_time(self, time_str: str) -> str:
        """Convert Product Hunt relative time strings (e.g. '3yr ago', '2mo ago') to ISO UTC string."""
        now = datetime.now(timezone.utc)
        time_str = time_str.strip().lower()
        
        match = re.match(r'^(\d+)\s*(yr|mo|d|h|m|s)', time_str)
        if not match:
            return now.isoformat()
            
        val = int(match.group(1))
        unit = match.group(2)
        
        if "yr" in unit:
            dt = now - timedelta(days=val * 365)
        elif "mo" in unit:
            dt = now - timedelta(days=val * 30)
        elif "d" in unit:
            dt = now - timedelta(days=val)
        elif "h" in unit:
            dt = now - timedelta(hours=val)
        elif "m" in unit:
            dt = now - timedelta(minutes=val)
        elif "s" in unit:
            dt = now - timedelta(seconds=val)
        else:
            dt = now
            
        return dt.isoformat()

    def _discover_product_urls_via_yahoo(self, *, topic: str, limit: int) -> List[str]:
        """Find public Product Hunt post/product URLs via Yahoo search."""
        query = f'"{topic}" producthunt posts'
        search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}"
        print(f"Discovering Product Hunt URLs via Yahoo: {search_url}")

        product_urls: List[str] = []
        try:
            req = urllib.request.Request(
                search_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    )
                },
            )
            with urllib.request.urlopen(req, timeout=15) as response:
                html = response.read().decode("utf-8", errors="ignore")

            soup = BeautifulSoup(html, "html.parser")
            links = soup.find_all("a", href=True)

            for a in links:
                href = a["href"]
                target_url = ""
                if "r.search.yahoo.com" in href:
                    match = re.search(r"/RU=([^/]+)", href)
                    if match:
                        target_url = urllib.parse.unquote(match.group(1))
                elif "producthunt.com/posts/" in href or "producthunt.com/products/" in href:
                    target_url = href

                if not target_url or ("producthunt.com/posts/" not in target_url and "producthunt.com/products/" not in target_url):
                    continue

                target_url = target_url.split("?")[0].split("#")[0].rstrip("/")
                if target_url not in product_urls:
                    product_urls.append(target_url)
                if len(product_urls) >= limit:
                    break
        except Exception as e:
            print(f"Error discovering Product Hunt URLs via Yahoo: {e}")

        return product_urls
