"""Quora scraper using Playwright and Bing search discovery."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlparse
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class QuoraScraper(BaseScraper):
    """Fetch Quora questions and answers using Playwright and DuckDuckGo."""

    def __init__(self, headless: bool = True) -> None:
        super().__init__(source_name="quora")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect record dicts for default or user-specified topics/URLs."""
        topics = kwargs.get("topics") or [
            "frustrated with",
            "worst part of",
            "alternative to",
            "is there a tool",
            "hate using",
            "missing feature",
        ]
        limit = int(kwargs.get("limit", 10))
        headless = kwargs.get("headless", self.headless)
        
        # If specific URLs are passed, scrape them directly bypassing discovery
        urls = kwargs.get("urls")
        if urls:
            return self.scrape_urls(urls=urls, headless=headless)
            
        return self.scrape_topics(topics=topics, limit=limit, headless=headless)

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 10,
        headless: bool = True,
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
                page = context.new_page()

                for topic in topics:
                    watermark_key = f"quora:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # 1. Discover Quora URLs via Yahoo search (using urllib to bypass browser blocking)
                    print(f"Searching Yahoo for topic: {topic}")
                    quora_urls = self._discover_quora_urls_via_yahoo(topic)
                    print(f"Found {len(quora_urls)} Quora URLs for topic '{topic}'")

                    topic_records: List[Dict[str, Any]] = []
                    
                    # 2. Scrape each discovered Quora question URL
                    for url in quora_urls[:limit]:
                        print(f"Navigating to Quora Question: {url}")
                        try:
                            page.goto(url, timeout=30000)
                            try:
                                page.wait_for_load_state("networkidle", timeout=10000)
                            except Exception:
                                pass
                            page.wait_for_timeout(2000)
                        except Exception as e:
                            print(f"Error navigating to {url}: {e}")
                            continue

                        # Check for captcha or challenge wall
                        title = (page.title() or "").lower()
                        if "captcha" in title or "attention required" in title or "just a moment" in title:
                            if headless:
                                print(f"Quora CAPTCHA detected in headless mode for: {url}")
                                continue
                            else:
                                print("=" * 80)
                                print("WARNING: Quora CAPTCHA/Challenge detected!")
                                print("Please solve it in the opened browser window.")
                                print("=" * 80)
                                input("Press ENTER here once the question page has loaded...")

                        # Parse HTML content
                        quora_html = page.content()
                        items = self._parse_quora_json_ld(quora_html, url)
                        if not items:
                            print("JSON-LD engine returned nothing. Trying DOM fallback...")
                            items = self._parse_quora_dom_fallback(quora_html, url)

                        # Filter and normalize items
                        for item in items:
                            pub_date = item.get("published_date")

                            # Filter using watermark
                            if watermark and pub_date:
                                try:
                                    pub_dt = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
                                    watermark_dt = datetime.fromisoformat(watermark.replace("Z", "+00:00"))
                                    if pub_dt <= watermark_dt:
                                        continue
                                except Exception:
                                    pass

                            # Check global seen IDs
                            item_id = item["id"]
                            if item_id in seen_ids:
                                continue
                            seen_ids.add(item_id)

                            # Normalize published timestamp
                            published_at_iso = None
                            if pub_date:
                                try:
                                    dt = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
                                    if dt.tzinfo is None:
                                        dt = dt.replace(tzinfo=timezone.utc)
                                    published_at_iso = dt.isoformat()
                                except Exception:
                                    published_at_iso = pub_date

                            record = self.build_record(
                                source_id=item["id"],
                                source_url=url if item.get("is_question_only") else f"{url}#{item['id']}",
                                author=item["author"],
                                title=item["title"],
                                text=item["text"],
                                normalized_text=item["text"],
                                published_at=published_at_iso,
                                metadata={
                                    "upvotes": item.get("upvotes", 0),
                                    "topic": topic,
                                    "is_question_only": item.get("is_question_only", False),
                                },
                            )
                            # Central cleaning/normalization
                            normalized = normalize_record(record)
                            topic_records.append(normalized)

                        # Polite delay
                        time.sleep(1.5)

                    if topic_records:
                        self._update_watermark_from_records(watermark_key, topic_records)
                        records.extend(topic_records)

                browser.close()

        except Exception as e:
            print(f"Playwright execution error: {e}")

        return records

    def scrape_urls(
        self,
        *,
        urls: List[str],
        headless: bool = True,
    ) -> List[Dict[str, Any]]:
        """Scrape specific Quora question URLs directly."""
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
                page = context.new_page()

                for url in urls:
                    print(f"Navigating to Quora Question directly: {url}")
                    try:
                        page.goto(url, timeout=30000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=10000)
                        except Exception:
                            pass
                        page.wait_for_timeout(2000)
                    except Exception as e:
                        print(f"Error navigating to {url}: {e}")
                        continue

                    # Check for captcha
                    title = (page.title() or "").lower()
                    if "captcha" in title or "attention required" in title or "just a moment" in title:
                        if headless:
                            print(f"Quora CAPTCHA detected in headless mode for: {url}")
                            continue
                        else:
                            print("=" * 80)
                            print("WARNING: Quora CAPTCHA/Challenge detected!")
                            print("Please solve it in the opened browser window.")
                            print("=" * 80)
                            input("Press ENTER here once the question page has loaded...")

                    quora_html = page.content()
                    items = self._parse_quora_json_ld(quora_html, url)
                    if not items:
                        print("JSON-LD engine returned nothing. Trying DOM fallback...")
                        items = self._parse_quora_dom_fallback(quora_html, url)

                    for item in items:
                        item_id = item["id"]
                        if item_id in seen_ids:
                            continue
                        seen_ids.add(item_id)

                        pub_date = item.get("published_date")
                        published_at_iso = None
                        if pub_date:
                            try:
                                dt = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
                                if dt.tzinfo is None:
                                    dt = dt.replace(tzinfo=timezone.utc)
                                published_at_iso = dt.isoformat()
                            except Exception:
                                published_at_iso = pub_date

                        record = self.build_record(
                            source_id=item["id"],
                            source_url=url if item.get("is_question_only") else f"{url}#{item['id']}",
                            author=item["author"],
                            title=item["title"],
                            text=item["text"],
                            normalized_text=item["text"],
                            published_at=published_at_iso,
                            metadata={
                                "upvotes": item.get("upvotes", 0),
                                "is_question_only": item.get("is_question_only", False),
                            },
                        )
                        normalized = normalize_record(record)
                        records.append(normalized)

                    time.sleep(1.5)

                browser.close()

        except Exception as e:
            print(f"Playwright execution error: {e}")

        return records

    def _discover_quora_urls_via_yahoo(self, topic: str) -> List[str]:
        """Query Yahoo search using urllib to find public Quora question URLs."""
        urls = []
        # If the topic doesn't contain "quora", append it to make search direct
        query = topic if "quora" in topic.lower() else f"{topic} quora"
        search_url = f"https://search.yahoo.com/search?{urlencode({'p': query})}"
        
        req = urllib.request.Request(
            search_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/122.0.0.0 Safari/537.36"
            }
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                html = response.read().decode("utf-8")
                soup = BeautifulSoup(html, "html.parser")
                a_tags = soup.find_all("a", href=True)
                
                for a in a_tags:
                    href = a["href"]
                    target = None
                    if "r.search.yahoo.com" in href:
                        parts = href.split("/")
                        for part in parts:
                            if part.startswith("RU="):
                                target = unquote(part[3:])
                                break
                    elif "quora.com" in href:
                        target = href
                        
                    if not target:
                        continue
                        
                    clean_href = target.split("?")[0].split("#")[0]
                    parsed_clean = urlparse(clean_href)
                    netloc = parsed_clean.netloc.lower()
                    
                    if "quora.com" in netloc:
                        # Filter out known non-Q&A subdomains
                        subdomain = netloc.split(".")[0]
                        ignored_subdomains = {
                            "careers", "help", "press", "business", "about", 
                            "developer", "api", "guce", "login", "marketing"
                        }
                        if subdomain in ignored_subdomains:
                            continue
                            
                        path = parsed_clean.path.strip("/")
                        segments = [s for s in path.split("/") if s]
                        
                        # Question URLs usually have 1 segment (e.g. /slug) or 2 segments (e.g. /unanswered/slug)
                        if 1 <= len(segments) <= 2:
                            slug = segments[-1]
                            ignored_slugs = {
                                "search", "profile", "topic", "about", "careers", "press",
                                "contact", "signin", "signup", "answer", "directory",
                                "partners", "terms", "privacy", "cookie", "languages"
                            }
                            # Quora Q&A slugs contain hyphens to distinguish them from static/topic pages
                            if slug.lower() not in ignored_slugs and "-" in slug:
                                if clean_href not in urls:
                                    urls.append(clean_href)
        except Exception as e:
            print(f"Yahoo search query error: {e}")
            
        return urls

    def _parse_quora_json_ld(self, html_content: str, url: str) -> List[Dict[str, Any]]:
        """Parse structured QAPage schema from Quora page."""
        soup = BeautifulSoup(html_content, "html.parser")
        scripts = soup.find_all("script", type="application/ld+json")
        parsed_items = []

        for script in scripts:
            try:
                data = json.loads(script.string or "")
                if not isinstance(data, dict):
                    continue

                if data.get("@type") in ("QAPage", "Question") or "mainEntity" in data:
                    main_entity = data.get("mainEntity", data)
                    if not isinstance(main_entity, dict):
                        continue

                    question_title = main_entity.get("name", "")
                    question_text = main_entity.get("text", "")

                    # Extract suggested and accepted answers
                    answers = []
                    s_answers = main_entity.get("suggestedAnswer")
                    if s_answers:
                        if isinstance(s_answers, list):
                            answers.extend(s_answers)
                        elif isinstance(s_answers, dict):
                            answers.append(s_answers)

                    a_answers = main_entity.get("acceptedAnswer")
                    if a_answers:
                        if isinstance(a_answers, list):
                            answers.extend(a_answers)
                        elif isinstance(a_answers, dict):
                            answers.append(a_answers)

                    if not answers:
                        # Yield a question-only record if no answers exist
                        record_id = hashlib.md5(f"question-{url}".encode("utf-8")).hexdigest()
                        author_obj = main_entity.get("author", {})
                        author_name = author_obj.get("name", "Quora User") if isinstance(author_obj, dict) else "Quora User"
                        
                        parsed_items.append({
                            "id": record_id,
                            "author": author_name,
                            "title": question_title,
                            "text": question_text or question_title,
                            "published_date": main_entity.get("dateCreated") or main_entity.get("datePublished"),
                            "upvotes": 0,
                            "is_question_only": True,
                        })
                    else:
                        for i, ans in enumerate(answers):
                            if not isinstance(ans, dict):
                                continue
                            ans_text = ans.get("text", "")
                            if not ans_text:
                                continue

                            ans_author = "Quora User"
                            author_obj = ans.get("author")
                            if isinstance(author_obj, dict):
                                ans_author = author_obj.get("name", "Quora User")
                            elif isinstance(author_obj, str):
                                ans_author = author_obj

                            ans_url = ans.get("url") or f"{url}#answer-{i}"
                            record_id = hashlib.md5(f"answer-{ans_url}-{ans_text[:50]}".encode("utf-8")).hexdigest()

                            parsed_items.append({
                                "id": record_id,
                                "author": ans_author,
                                "title": question_title,
                                "text": ans_text,
                                "published_date": ans.get("dateCreated") or ans.get("datePublished") or main_entity.get("dateCreated"),
                                "upvotes": ans.get("upvoteCount") or 0,
                                "is_question_only": False,
                            })
            except Exception as e:
                print(f"Error parsing Quora JSON-LD: {e}")

        return parsed_items

    def _parse_quora_dom_fallback(self, html_content: str, url: str) -> List[Dict[str, Any]]:
        """Fallback DOM parser using BeautifulSoup if JSON-LD parsing fails."""
        soup = BeautifulSoup(html_content, "html.parser")
        title_el = soup.find("h1")
        title_text = title_el.text.strip() if title_el else ""
        if not title_text:
            title_text = soup.title.text.strip() if soup.title else ""
            if " - Quora" in title_text:
                title_text = title_text.replace(" - Quora", "")

        # Find all main thread answer items
        answer_items = soup.find_all("div", class_=re.compile(r"dom_annotate_question_answer_item_\d+"))
        parsed_items = []

        if not answer_items:
            # Fallback to question-only extraction if no answers
            body_parts = []
            seen_paragraphs = set()
            for p in soup.find_all("p"):
                txt = p.text.strip()
                if len(txt) <= 25:
                    continue
                noise_triggers = (
                    "something went wrong", "wait a moment", "please enable javascript",
                    "sign in", "privacy policy", "terms of service", "cookie policy",
                    "quora is a place"
                )
                if any(w in txt.lower() for w in noise_triggers):
                    continue
                if txt in seen_paragraphs:
                    continue
                seen_paragraphs.add(txt)
                body_parts.append(txt)

            body_text = "\n\n".join(body_parts)
            if body_text:
                record_id = hashlib.md5(f"dom-question-{url}".encode("utf-8")).hexdigest()
                parsed_items.append({
                    "id": record_id,
                    "author": "Quora User",
                    "title": title_text,
                    "text": body_text,
                    "published_date": None,
                    "upvotes": 0,
                    "is_question_only": True,
                })
        else:
            for idx, item in enumerate(answer_items):
                # 1. Extract Author Name
                author_el = item.find(class_=lambda c: c and "qu-bold" in c)
                author_name = author_el.text.strip() if author_el else "Quora User"

                # 2. Extract Paragraphs (restrict to 'p' tags inside 'span.qu-userSelect--text')
                body_parts = []
                span_containers = item.find_all("span", class_=lambda c: c and "qu-userSelect--text" in c)
                seen_paragraphs = set()

                for container in span_containers:
                    for p in container.find_all("p"):
                        txt = p.text.strip()
                        if len(txt) <= 25:
                            continue
                        if txt in seen_paragraphs:
                            continue
                        seen_paragraphs.add(txt)
                        body_parts.append(txt)

                body_text = "\n\n".join(body_parts)
                if not body_text:
                    # Fallback to direct 'p' tags inside the answer item container if no qu-userSelect--text container
                    for p in item.find_all("p"):
                        txt = p.text.strip()
                        if len(txt) <= 25:
                            continue
                        if txt in seen_paragraphs:
                            continue
                        seen_paragraphs.add(txt)
                        body_parts.append(txt)
                    body_text = "\n\n".join(body_parts)

                if body_text:
                    record_id = hashlib.md5(f"dom-answer-{url}-{idx}-{body_text[:50]}".encode("utf-8")).hexdigest()
                    parsed_items.append({
                        "id": record_id,
                        "author": author_name,
                        "title": title_text,
                        "text": body_text,
                        "published_date": None,
                        "upvotes": 0,
                        "is_question_only": False,
                    })

        return parsed_items
