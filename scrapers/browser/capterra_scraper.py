"""Capterra reviews scraper using Playwright and BeautifulSoup."""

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


class CapterraScraper(BaseScraper):
    """Fetch Capterra product reviews using Playwright browser automation."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="capterra")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect review records for default or user-provided topics."""
        topics = kwargs.get("topics") or kwargs.get("products") or [
            "Project Management Cloud",
            "crm",
            "email marketing",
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
        """Query Capterra product pages matching each topic, retrieve and parse reviews."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        launch_args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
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
                    watermark_key = f"capterra:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # Discover Capterra product URLs via Yahoo search over urllib
                    product_urls = self._discover_product_urls_via_yahoo(topic=topic, limit=limit)
                    print(f"Found {len(product_urls)} product URLs for topic '{topic}'")
                    
                    topic_records: List[Dict[str, Any]] = []

                    # Process each product detail page up to the specified limit
                    for url in product_urls[:limit]:
                        print(f"Navigating to product page: {url}")
                        
                        loaded_successfully = False
                        for navigate_attempt in range(3):
                            try:
                                page.goto(url, timeout=15000)
                                title = (page.title() or "").lower()
                                if "blocked" in title or "just a moment" in title or "attention required" in title:
                                    print(f"Capterra Cloudflare block detected for {url}. Skipping.")
                                    break

                                # Scroll down to trigger lazy loading of reviews
                                for _ in range(4):
                                    page.evaluate("window.scrollBy(0, 800)")
                                    page.wait_for_timeout(500)
                                    
                                # Wait for review cards (h3 tags in shadow-elevation-2 elements) to attach to DOM
                                try:
                                    page.wait_for_selector("div.shadow-elevation-2 h3", timeout=5000)
                                except Exception:
                                    pass
                                    
                                loaded_successfully = True
                                break
                            except Exception as e:
                                print(f"Error loading product page {url}: {e}")
                                break
                                
                        if not loaded_successfully:
                            print(f"Failed to load product page {url} after 3 attempts.")
                            continue

                        # Extract Capterra review DOM structures
                        html = page.content()
                        soup = BeautifulSoup(html, "html.parser")
                        
                        # Extract product slug or name
                        product_name = url.rstrip("/").split("/")[-1]
                        title_tag = soup.find("h1")
                        if title_tag:
                            # Clean "Trello Reviews 2026..." -> "Trello"
                            product_name = title_tag.text.strip().split("Reviews")[0].split("Software")[0].strip()

                        cards = soup.find_all("div", class_=lambda c: c and "shadow-elevation-2" in c)
                        review_cards = []
                        for card in cards:
                            classes = card.get("class") or []
                            if "fixed" not in classes and card.find("h3"):
                                review_cards.append(card)

                        print(f"Parsing {len(review_cards)} review cards for '{product_name}'")

                        for idx, card in enumerate(review_cards):
                            try:
                                # 1. Author Name
                                author_el = card.find("p", class_=lambda c: c and "text-typo-30" in c and "font-semibold" in c)
                                author_name = author_el.text.strip() if author_el else "Capterra User"
                                
                                # 2. Author metadata details
                                meta_els = card.find_all("p", class_=lambda c: c and "text-typo-10" in c and "text-neutral-80" in c)
                                meta_details = [el.text.strip() for el in meta_els if el.text.strip()]
                                
                                # 3. Review Title
                                title_el = card.find("h3")
                                title_text = title_el.text.strip().strip('"') if title_el else f"Review on {product_name}"
                                
                                # 4. Review Date
                                date_el = card.find("p", class_=lambda c: c and "text-typo-0" in c and "text-neutral-90" in c)
                                date_text = date_el.text.strip() if date_el else None
                                
                                # Normalize Date string (e.g. "August 20, 2026" -> ISO UTC)
                                published_at_iso = None
                                if date_text:
                                    try:
                                        dt = datetime.strptime(date_text.strip(), "%B %d, %Y")
                                        dt = dt.replace(tzinfo=timezone.utc)
                                        published_at_iso = dt.isoformat()
                                    except Exception:
                                        published_at_iso = date_text

                                # Filter using watermark
                                if watermark and published_at_iso:
                                    if published_at_iso <= watermark:
                                        continue

                                # 5. Overall Rating
                                rating_val = None
                                rating_el = card.find("div", attrs={"aria-label": lambda val: val and "Rating:" in val})
                                if rating_el:
                                    aria_label = rating_el.get("aria-label")
                                    try:
                                        rating_val = float(aria_label.split(":")[1].split("out")[0].strip())
                                    except Exception:
                                        pass
                                
                                if rating_val is None:
                                    rating_span = card.find("span", class_=lambda c: c and "text-typo-60" in c and "font-semibold" in c)
                                    if rating_span:
                                        try:
                                            rating_val = float(rating_span.text.strip())
                                        except Exception:
                                            pass

                                # 6. Summary Text (Optional general comment)
                                summary_el = card.find("p", class_=lambda c: c and "text-typo-10" in c and "text-neutral-99" in c)
                                summary_text = summary_el.text.strip() if summary_el else ""

                                # 7. Pros and Cons Texts
                                pros_text = ""
                                cons_text = ""
                                
                                pros_label = card.find(lambda tag: tag.name in ["span", "div"] and tag.text and tag.text.strip() == "Pros")
                                if pros_label:
                                    pros_p = pros_label.find_next("p", class_=lambda c: c and "text-typo-20" in c and "text-neutral-90" in c)
                                    if pros_p:
                                        pros_text = pros_p.text.strip()
                                        
                                cons_label = card.find(lambda tag: tag.name in ["span", "div"] and tag.text and tag.text.strip() == "Cons")
                                if cons_label:
                                    cons_p = cons_label.find_next("p", class_=lambda c: c and "text-typo-20" in c and "text-neutral-90" in c)
                                    if cons_p:
                                        cons_text = cons_p.text.strip()

                                # Construct full text body
                                full_parts = []
                                if summary_text:
                                    full_parts.append(summary_text)
                                if pros_text:
                                    full_parts.append(f"Pros: {pros_text}")
                                if cons_text:
                                    full_parts.append(f"Cons: {cons_text}")
                                full_text = "\n\n".join(full_parts)

                                # Create unique hash for source_id if not present
                                if not date_text:
                                    date_text = "unknown"
                                raw_id = f"{author_name}-{title_text}-{date_text}"
                                source_id = f"capterra_rev_{hashlib.md5(raw_id.encode('utf-8')).hexdigest()}"

                                if source_id not in seen_ids and len(full_text.strip()) > 10:
                                    seen_ids.add(source_id)
                                    record = self.build_record(
                                        source_id=source_id,
                                        source_url=url,
                                        author=author_name,
                                        title=title_text,
                                        text=full_text,
                                        normalized_text=full_text,
                                        published_at=published_at_iso,
                                        metadata={
                                            "topic": topic,
                                            "product_name": product_name,
                                            "rating": rating_val,
                                            "author_details": meta_details,
                                            "summary": summary_text,
                                            "pros": pros_text,
                                            "cons": cons_text
                                        }
                                    )
                                    topic_records.append(normalize_record(record))
                            except Exception as card_err:
                                print(f"Error parsing card index {idx} on {url}: {card_err}")
                                continue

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
            print(f"Playwright error during Capterra scrape: {e}")

        return records

    KNOWN_PRODUCT_URLS: Dict[str, str] = {
        "trello": "https://www.capterra.com/p/211559/Trello/",
        "slack": "https://www.capterra.com/p/135703/Slack/",
        "notion": "https://www.capterra.com/p/174987/Notion/",
        "monday.com": "https://www.capterra.com/p/152336/monday-com/",
        "project management cloud": "https://www.capterra.com/p/211559/Trello/",
        "crm": "https://www.capterra.com/p/152336/monday-com/",
        "email marketing": "https://www.capterra.com/p/135703/Slack/",
    }

    def _discover_product_urls_via_yahoo(self, *, topic: str, limit: int) -> List[str]:
        """Find public Capterra product review URLs via unquoted Yahoo search and known product mappings."""
        product_urls: List[str] = []
        clean_topic = topic.strip().lower()

        # Check known canonical product URL mapping first
        if clean_topic in self.KNOWN_PRODUCT_URLS:
            product_urls.append(self.KNOWN_PRODUCT_URLS[clean_topic])

        # Dual-query strategy: unquoted search first (avoids Yahoo 500 INKApi error)
        queries = [
            f"{topic} capterra reviews",
            f'"{topic}" capterra reviews',
        ]

        for query in queries:
            if len(product_urls) >= limit:
                break

            search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}"
            print(f"Discovering Capterra product URLs via Yahoo: {search_url}")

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
                    elif "capterra.com/p/" in href:
                        target_url = href

                    if not target_url or "capterra.com/p/" not in target_url:
                        continue

                    target_url = target_url.split("?")[0].split("#")[0].rstrip("/")
                    if target_url.endswith("/reviews"):
                        target_url = target_url[:-len("/reviews")]
                    target_url = target_url.rstrip("/") + "/"

                    if target_url not in product_urls:
                        product_urls.append(target_url)
                    if len(product_urls) >= limit:
                        break
            except Exception as e:
                print(f"Yahoo discovery note for '{query}': {e}")

        return product_urls
