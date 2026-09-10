"""Upwork scraper using Playwright and BeautifulSoup."""

from __future__ import annotations

import hashlib
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class UpworkScraper(BaseScraper):
    """Fetch Upwork job listings using Playwright and BeautifulSoup."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="upwork")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect record dicts for default or user-specified topics/queries."""
        topics = kwargs.get("topics") or [
            "python scripts",
            "web scraping",
            "automation",
            "api integration",
        ]
        limit = int(kwargs.get("limit", 10))
        headless = kwargs.get("headless", self.headless)

        return self.scrape_topics(topics=topics, limit=limit, headless=headless)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 10,
        headless: bool = False,
    ) -> List[Dict[str, Any]]:
        """Query each topic sequentially, applying watermarks and deduplicating."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=headless,
                    args=[
                        "--no-sandbox",
                        "--disable-setuid-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-software-rasterizer",
                        "--disable-extensions",
                        "--disable-blink-features=AutomationControlled",
                    ]
                )
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/122.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080}
                )
                
                # Add stealth injections to mask headless webdriver flags
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                    Object.defineProperty(navigator, 'languages', {
                        get: () => ['en-US', 'en']
                    });
                    Object.defineProperty(navigator, 'plugins', {
                        get: () => [1, 2, 3, 4, 5]
                    });
                """)
                
                page = context.new_page()

                for topic in topics:
                    watermark_key = f"upwork:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # Upwork search page sorted by recency
                    url = f"https://www.upwork.com/nx/search/jobs/?q={quote(topic)}&sort=recency"
                    print(f"Navigating to Upwork query: {url}")
                    try:
                        page.goto(url, timeout=30000)
                    except Exception as e:
                        print(f"Error navigating to {url}: {e}")
                        continue

                    # Wait for Turnstile bypass and job cards to load
                    print("Waiting for page elements to load...")
                    loaded = False
                    for i in range(15):
                        page.wait_for_timeout(1000)
                        try:
                            # Check for captcha or challenge page title
                            title = (page.title() or "").lower()
                            if "captcha" in title or "attention required" in title or "just a moment" in title:
                                if headless:
                                    print(f"Upwork CAPTCHA/Challenge detected in headless mode for query: {topic}")
                                    break
                                else:
                                    if i == 0:
                                        print("=" * 80)
                                        print("WARNING: Upwork CAPTCHA/Challenge detected!")
                                        print("Please solve it or wait for the persistent browser to bypass it.")
                                        print("=" * 80)
                            
                            html_content = page.content()
                            soup = BeautifulSoup(html_content, "html.parser")
                            job_cards = soup.find_all(attrs={"data-test": "job-tile-list"}) or soup.find_all("section", class_="air3-card")
                            if not job_cards:
                                job_cards = soup.find_all(class_=lambda c: c and ("job-tile" in c or "air3-card" in c))
                            
                            if job_cards:
                                print(f"Successfully loaded {len(job_cards)} job cards!")
                                loaded = True
                                break
                        except Exception:
                            # Context might be temporarily detached during redirects
                            pass

                    if not loaded:
                        print(f"No job cards detected for topic '{topic}'")
                        continue

                    # Parse HTML content
                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")

                    # Find job card containers
                    job_cards = soup.find_all(attrs={"data-test": "job-tile-list"})
                    if not job_cards:
                        job_cards = soup.find_all("section", class_=lambda c: c and "air3-card" in c)
                    if not job_cards:
                        # Fallback to elements containing class 'job-tile' or 'air3-card'
                        job_cards = soup.find_all(class_=lambda c: c and ("job-tile" in c or "air3-card" in c))

                    print(f"Found {len(job_cards)} job cards for topic '{topic}'")

                    topic_records: List[Dict[str, Any]] = []

                    for card in job_cards[:limit]:
                        # 1. Title & URL
                        title_el = card.find(class_=lambda c: c and "job-tile-title" in c)
                        if not title_el:
                            title_el = card.find("a", class_=lambda c: c and "air3-link" in c)
                        if not title_el:
                            title_el = card.find("a", href=lambda h: h and "/jobs/" in h)

                        title_text = title_el.text.strip() if title_el else ""

                        href = ""
                        if title_el and title_el.name == "a":
                            href = title_el.get("href", "")
                        else:
                            link_el = card.find("a", href=lambda h: h and "/jobs/" in h)
                            if link_el:
                                href = link_el.get("href", "")

                        if href:
                            if href.startswith("/"):
                                job_url = f"https://www.upwork.com{href}"
                            else:
                                job_url = href
                            job_url = job_url.split("?")[0].split("#")[0]
                        else:
                            job_url = ""

                        if not title_text or not job_url:
                            continue

                        # Extract Job ID from URL or hash fallback
                        source_id = None
                        m = re.search(r"/jobs/(~[a-fA-F0-9]+)", job_url)
                        if m:
                            source_id = m.group(1)
                        if not source_id:
                            source_id = hashlib.md5(f"{title_text}-{job_url}".encode("utf-8")).hexdigest()

                        if source_id in seen_ids:
                            continue
                        seen_ids.add(source_id)

                        # 2. Description
                        desc_el = card.find(attrs={"data-test": "job-description-text"})
                        if not desc_el:
                            desc_el = card.find(class_=lambda c: c and "job-tile-description" in c)
                        
                        if desc_el:
                            desc_text = desc_el.text.strip()
                        else:
                            p_tags = card.find_all("p")
                            desc_text = "\n\n".join([p.text.strip() for p in p_tags if len(p.text.strip()) > 30])

                        # 3. Posted Time & Watermark Filter
                        posted_el = card.find(attrs={"data-test": "posted-on"})
                        if not posted_el:
                            posted_el = card.find(class_=lambda c: c and "posted" in c.lower())

                        posted_str = ""
                        if posted_el:
                            posted_str = posted_el.text.strip()
                        else:
                            card_text = card.get_text()
                            match = re.search(r"Posted\s+[\d\w\s]+ago", card_text, re.IGNORECASE)
                            if match:
                                posted_str = match.group(0)

                        published_at_iso = self._parse_relative_time(posted_str)

                        # Apply watermark filtering
                        if watermark and published_at_iso:
                            try:
                                pub_dt = datetime.fromisoformat(published_at_iso.replace("Z", "+00:00"))
                                watermark_dt = datetime.fromisoformat(watermark.replace("Z", "+00:00"))
                                if pub_dt <= watermark_dt:
                                    continue
                            except Exception:
                                pass

                        # 4. Job Metadata (Hourly/Fixed, Budget, Skills/Tags)
                        job_type = "hourly"
                        budget = None
                        job_type_el = card.find(attrs={"data-test": "job-type-label"})
                        if not job_type_el:
                            job_type_el = card.find(class_=lambda c: c and "job-type" in c)
                        
                        job_type_text = job_type_el.text.strip() if job_type_el else ""
                        if "fixed-price" in job_type_text.lower():
                            job_type = "fixed-price"

                        budget_el = card.find(attrs={"data-test": "budget"})
                        if budget_el:
                            budget = budget_el.text.strip()
                        else:
                            match = re.search(r"Budget:\s*\$(\d+[\d,.]*)", card.get_text(), re.IGNORECASE)
                            if match:
                                budget = f"${match.group(1)}"

                        skills = []
                        skill_els = card.find_all(attrs={"data-test": "token"}) or card.find_all("a", class_=lambda c: c and "up-skill-badge" in c)
                        for s in skill_els:
                            skills.append(s.text.strip())

                        record = self.build_record(
                            source_id=source_id,
                            source_url=job_url,
                            author="Upwork Client",
                            title=title_text,
                            text=desc_text,
                            normalized_text=desc_text,
                            published_at=published_at_iso,
                            metadata={
                                "topic": topic,
                                "job_type": job_type,
                                "budget": budget,
                                "skills": skills,
                            }
                        )

                        normalized = normalize_record(record)
                        topic_records.append(normalized)

                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)

                    # Polite crawl delay
                    time.sleep(2.0)

                try:
                    context.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass

        except Exception as e:
            print(f"Playwright execution error for Upwork: {e}")

        return records

    def _parse_relative_time(self, relative_str: str) -> Optional[str]:
        """Convert Upwork relative time strings to ISO-8601 UTC string."""
        if not relative_str:
            return self.utc_now_iso()

        clean_str = relative_str.lower().strip()
        if clean_str.startswith("posted"):
            clean_str = clean_str[6:].strip()

        now = datetime.now(timezone.utc)

        num_match = re.search(r"(\d+)", clean_str)
        num = int(num_match.group(1)) if num_match else 1

        if "minute" in clean_str:
            return (now - timedelta(minutes=num)).isoformat()
        elif "hour" in clean_str:
            return (now - timedelta(hours=num)).isoformat()
        elif "day" in clean_str:
            return (now - timedelta(days=num)).isoformat()
        elif "yesterday" in clean_str:
            return (now - timedelta(days=1)).isoformat()
        elif "week" in clean_str:
            return (now - timedelta(weeks=num)).isoformat()
        elif "month" in clean_str:
            return (now - timedelta(days=num * 30)).isoformat()

        return now.isoformat()
