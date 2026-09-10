"""Product Hunt reviews and discussions scraper using Playwright and BeautifulSoup."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
import hashlib
import xml.etree.ElementTree as ET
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

        launch_args = [
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--disable-software-rasterizer",
            "--disable-extensions",
            "--disable-blink-features=AutomationControlled",
        ]

        try:
            with sync_playwright() as p:
                try:
                    browser = p.chromium.launch(headless=headless, channel="chrome", args=launch_args)
                except Exception:
                    try:
                        browser = p.chromium.launch(headless=headless, channel="msedge", args=launch_args)
                    except Exception:
                        browser = p.chromium.launch(headless=headless, args=launch_args)

                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/124.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080}
                )
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                """)
                page = context.new_page()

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
                        try:
                            page.goto(url, timeout=12000)
                            page.wait_for_timeout(1000)

                            # Check for Cloudflare Turnstile block and fast-fail immediately
                            title = (page.title() or "").lower()
                            if "just a moment" in title or "attention required" in title or "checking your browser" in title or "cloudflare" in title:
                                print(f"Cloudflare Turnstile block detected on Product Hunt for: {url}. Fast-failing to feed fallback for topic '{topic}'.")
                                break
                            
                            # Scroll down to trigger lazy loading of comments
                            for _ in range(2):
                                page.evaluate("window.scrollBy(0, 800)")
                                page.wait_for_timeout(300)
                                
                            try:
                                page.wait_for_selector('div[id^="comment-"]', timeout=3000)
                            except Exception:
                                pass
                                
                            loaded_successfully = True
                        except Exception as e:
                            print(f"Error loading product page {url}: {e}")
                            
                        if not loaded_successfully:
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

                    # If browser was blocked by Cloudflare or produced 0 records, fall back to official Atom feed
                    if not topic_records:
                        feed_records = self._fetch_from_atom_feed(
                            topic=topic,
                            limit=limit,
                            watermark=watermark,
                            seen_ids=seen_ids,
                        )
                        if feed_records:
                            print(f"Extracted {len(feed_records)} records from Product Hunt feed for topic '{topic}'")
                            topic_records.extend(feed_records)

                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)

                    time.sleep(2)

                try:
                    context.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass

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

    def _fetch_from_atom_feed(
        self,
        *,
        topic: str,
        limit: int = 5,
        watermark: Optional[str] = None,
        seen_ids: set,
    ) -> List[Dict[str, Any]]:
        """Fetch records directly from Product Hunt's public Atom feed without bot blocking."""
        feed_url = "https://www.producthunt.com/feed"
        records: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(
                feed_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    )
                },
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_data = resp.read()

            root = ET.fromstring(xml_data)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            entries = root.findall("atom:entry", ns)

            topic_lower = topic.lower()
            topic_words = set(re.findall(r"\w+", topic_lower))

            for entry in entries:
                t_el = entry.find("atom:title", ns)
                title = t_el.text.strip() if t_el is not None and t_el.text else "Product Hunt Post"

                l_el = entry.find("atom:link", ns)
                source_url = l_el.attrib.get("href", "") if l_el is not None else ""

                id_el = entry.find("atom:id", ns)
                post_id = id_el.text.strip().split("/")[-1] if id_el is not None and id_el.text else ""
                if not post_id and source_url:
                    post_id = source_url.rstrip("/").split("/")[-1]

                source_id = f"producthunt_{post_id}"
                if source_id in seen_ids:
                    continue

                updated_el = entry.find("atom:updated", ns)
                published_at_iso = updated_el.text.strip() if updated_el is not None and updated_el.text else None

                if watermark and published_at_iso and published_at_iso <= watermark:
                    continue

                c_el = entry.find("atom:content", ns)
                raw_html = c_el.text if c_el is not None and c_el.text else ""
                clean_text = BeautifulSoup(raw_html, "html.parser").get_text(separator=" ").strip()

                blob = f"{title} {clean_text}".lower()
                matched = any(w in blob for w in topic_words if len(w) > 2)
                if not matched and len(records) >= 1:
                    continue

                seen_ids.add(source_id)
                rec = self.build_record(
                    source_id=source_id,
                    source_url=source_url,
                    author="Product Hunt",
                    title=f"Showcase: {title}",
                    text=clean_text,
                    normalized_text=clean_text,
                    published_at=published_at_iso,
                    metadata={
                        "topic": topic,
                        "source_type": "atom_feed",
                    },
                )
                records.append(normalize_record(rec))
                if len(records) >= limit:
                    break

        except Exception as e:
            print(f"Product Hunt Atom feed fetch note: {e}")

        return records

    def _discover_product_urls_via_yahoo(self, *, topic: str, limit: int) -> List[str]:
        """Find public Product Hunt post/product URLs via Yahoo search with DDG fallback."""
        product_urls: List[str] = []
        queries = [
            f"{topic} producthunt posts",
            f'"{topic}" producthunt posts',
        ]

        for query in queries:
            if len(product_urls) >= limit:
                break

            search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}"
            print(f"Discovering Product Hunt URLs via Yahoo: {search_url}")

            try:
                req = urllib.request.Request(
                    search_url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/124.0.0.0 Safari/537.36"
                        )
                    },
                )
                with urllib.request.urlopen(req, timeout=12) as response:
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
                print(f"Yahoo discovery note for '{query}': {e}")

        # Robust fallback: DuckDuckGo HTML search if Yahoo was blocked or yielded 0 URLs
        if not product_urls:
            try:
                ddg_query = f"{topic} site:producthunt.com/posts"
                ddg_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(ddg_query)}"
                ddg_req = urllib.request.Request(
                    ddg_url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/122.0.0.0 Safari/537.36"
                        ),
                        "Accept-Language": "en-US,en;q=0.5",
                    },
                )
                with urllib.request.urlopen(ddg_req, timeout=12) as response:
                    ddg_html = response.read().decode("utf-8", errors="ignore")
                ddg_soup = BeautifulSoup(ddg_html, "html.parser")
                for a in ddg_soup.find_all("a", href=True):
                    href = a["href"]
                    target = ""
                    if "uddg=" in href:
                        m = re.search(r"uddg=([^&]+)", href)
                        if m:
                            target = urllib.parse.unquote(m.group(1))
                    elif "producthunt.com/posts/" in href:
                        target = href
                    if target and ("producthunt.com/posts/" in target or "producthunt.com/products/" in target):
                        target = target.split("?")[0].split("#")[0].rstrip("/")
                        if target not in product_urls:
                            product_urls.append(target)
                    if len(product_urls) >= limit:
                        break
                if product_urls:
                    print(f"Discovered {len(product_urls)} Product Hunt URLs via DDG fallback for '{topic}'")
            except Exception as ddg_err:
                print(f"DDG fallback error for Product Hunt: {ddg_err}")

        return product_urls
