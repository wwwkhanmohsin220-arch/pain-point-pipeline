"""StackOverflow scraper using Playwright and BeautifulSoup."""

from __future__ import annotations

import gzip
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class StackOverflowScraper(BaseScraper):
    """Fetch StackOverflow question threads and answers."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="stackoverflow")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect record dicts for default or user-provided topics."""
        topics = kwargs.get("topics") or [
            "docker annoyance",
            "git clone slow",
            "npm install error",
        ]
        limit = int(kwargs.get("limit", 5))
        headless = kwargs.get("headless", self.headless)

        return self.scrape_topics(topics=topics, limit=limit, headless=headless)

    def _fetch_from_stackexchange_api(
        self,
        *,
        topic: str,
        limit: int = 5,
        watermark: Optional[str] = None,
        seen_ids: set,
    ) -> List[Dict[str, Any]]:
        """Fetch question records directly from the official Stack Exchange API."""
        query = urllib.parse.quote(topic)
        api_url = (
            f"https://api.stackexchange.com/2.3/search/advanced?"
            f"order=desc&sort=activity&q={query}&site=stackoverflow&filter=withbody&pagesize={limit}"
        )
        print(f"Querying Stack Exchange API for topic '{topic}': {api_url}")
        records: List[Dict[str, Any]] = []
        try:
            req = urllib.request.Request(
                api_url,
                headers={
                    "User-Agent": "pain-point-pipeline/1.0",
                    "Accept-Encoding": "gzip",
                },
            )
            with urllib.request.urlopen(req, timeout=15) as response:
                content = response.read()
                try:
                    raw_text = gzip.decompress(content).decode("utf-8")
                except Exception:
                    raw_text = content.decode("utf-8", errors="ignore")

                payload = json.loads(raw_text)
                items = payload.get("items", [])

                for item in items:
                    q_id = f"so_{item.get('question_id')}"
                    if q_id in seen_ids:
                        continue

                    act_date = item.get("last_activity_date") or item.get("creation_date")
                    pub_iso = (
                        datetime.fromtimestamp(act_date, tz=timezone.utc).isoformat()
                        if act_date
                        else None
                    )

                    if watermark and pub_iso and pub_iso <= watermark:
                        continue

                    title = html.unescape(item.get("title", ""))
                    body_html = item.get("body", "")
                    body_text = BeautifulSoup(body_html, "html.parser").get_text(separator=" ").strip()

                    if len(body_text) < 20:
                        continue

                    seen_ids.add(q_id)
                    rec = self.build_record(
                        source_id=q_id,
                        source_url=item.get("link", f"https://stackoverflow.com/questions/{item.get('question_id')}"),
                        author=item.get("owner", {}).get("display_name", "SO User"),
                        title=title,
                        text=body_text,
                        normalized_text=f"{title}\n\n{body_text}",
                        published_at=pub_iso,
                        metadata={
                            "topic": topic,
                            "score": item.get("score", 0),
                            "tags": item.get("tags", []),
                            "is_answered": item.get("is_answered", False),
                            "answer_count": item.get("answer_count", 0),
                            "view_count": item.get("view_count", 0),
                        },
                    )
                    records.append(normalize_record(rec))
        except Exception as e:
            print(f"Error querying Stack Exchange API for topic '{topic}': {e}")

        return records

    def scrape_topics(
        self,
        *,
        topics: List[str],
        limit: int = 5,
        headless: bool = False,
    ) -> List[Dict[str, Any]]:
        """Query StackOverflow search for each topic, retrieve and parse question threads."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()
        unresolved_topics = []

        # 1. Primary Engine: Official Stack Exchange REST API (blazing fast, clean JSON, no bot blocking)
        for topic in topics:
            watermark_key = f"stackoverflow:{topic}"
            watermark = self._load_watermark(watermark_key)
            api_records = self._fetch_from_stackexchange_api(
                topic=topic,
                limit=limit,
                watermark=watermark,
                seen_ids=seen_ids,
            )
            if api_records:
                print(f"Found {len(api_records)} records for topic '{topic}' via Stack Exchange API")
                self._update_watermark_from_records(watermark_key, api_records)
                records.extend(api_records)
            else:
                unresolved_topics.append(topic)

        # If all topics were resolved via the official API, return immediately
        if not unresolved_topics:
            return records

        print(f"Falling back to Playwright browser for {len(unresolved_topics)} remaining topics...")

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
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                """)
                page = context.new_page()

                for topic in unresolved_topics:
                    watermark_key = f"stackoverflow:{topic}"
                    watermark = self._load_watermark(watermark_key)

                    # Discover StackOverflow thread URLs via Yahoo search over urllib
                    thread_urls = self._discover_thread_urls_via_yahoo(topic=topic, limit=limit)
                    print(f"Found {len(thread_urls)} thread URLs for topic '{topic}'")
                    
                    topic_records: List[Dict[str, Any]] = []

                    # Process each thread up to the specified limit
                    for thread_url in thread_urls[:limit]:
                        print(f"Navigating to thread: {thread_url}")
                        
                        loaded_successfully = False
                        for navigate_attempt in range(3):
                            try:
                                page.goto(thread_url, timeout=30000)
                                # Wait for the core question container to render
                                page.wait_for_selector("#question", timeout=10000)
                                loaded_successfully = True
                                break
                            except Exception as e:
                                print(f"Error loading thread page {thread_url} (attempt {navigate_attempt + 1}): {e}")
                                page.wait_for_timeout(2000)
                                
                        if not loaded_successfully:
                            print(f"Failed to load thread page {thread_url} after 3 attempts.")
                            continue

                        # Wait for page to finish navigating/loading and stabilize
                        thread_html = ""
                        for attempt in range(5):
                            try:
                                thread_html = page.content()
                                break
                            except Exception as e:
                                if "navigating" in str(e).lower():
                                    print(f"Page is still navigating, waiting... (attempt {attempt + 1})")
                                    page.wait_for_timeout(1000)
                                else:
                                    print(f"Error reading page content: {e}")
                                    break

                        if not thread_html:
                            print(f"Failed to read content for thread: {thread_url}")
                            continue

                        thread_soup = BeautifulSoup(thread_html, "html.parser")

                        # Parse Q&A records
                        thread_records = self._parse_question_page(
                            soup=thread_soup,
                            url=thread_url,
                            topic=topic,
                            watermark=watermark,
                            seen_ids=seen_ids
                        )
                        topic_records.extend(thread_records)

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
            print(f"Playwright error during StackOverflow scrape: {e}")

        return records

    def _parse_question_page(
        self,
        soup: BeautifulSoup,
        url: str,
        topic: str,
        watermark: Optional[str],
        seen_ids: set
    ) -> List[Dict[str, Any]]:
        """Extract records using JSON-LD metadata or DOM parsing fallback."""
        records: List[Dict[str, Any]] = []

        # 1. Primary Engine: Parse JSON-LD metadata
        json_ld_parsed = False
        scripts = soup.find_all("script", type="application/ld+json")
        for script in scripts:
            try:
                data = json.loads(script.get_text() or "")
                # StackOverflow uses single object schema for QAPage
                if isinstance(data, dict) and data.get("@type") == "QAPage":
                    main_entity = data.get("mainEntity")
                    if main_entity and main_entity.get("@type") == "Question":
                        records = self._extract_from_json_ld(
                            main_entity=main_entity,
                            url=url,
                            topic=topic,
                            watermark=watermark,
                            seen_ids=seen_ids
                        )
                        json_ld_parsed = True
                        break
            except Exception as e:
                print(f"JSON-LD parsing failed: {e}")

        # 2. Secondary Engine: Fallback to BeautifulSoup DOM Parser
        if not json_ld_parsed or not records:
            print("Running DOM parser fallback...")
            records = self._extract_from_dom(
                soup=soup,
                url=url,
                topic=topic,
                watermark=watermark,
                seen_ids=seen_ids
            )

        return records

    def _extract_from_json_ld(
        self,
        main_entity: Dict[str, Any],
        url: str,
        topic: str,
        watermark: Optional[str],
        seen_ids: set
    ) -> List[Dict[str, Any]]:
        """Parse structured QAPage Question JSON-LD schema into standardized records."""
        records: List[Dict[str, Any]] = []

        # Extract Question Title and Author
        title_text = main_entity.get("name", "")
        q_author = main_entity.get("author", {}).get("name", "SO User")
        q_date = main_entity.get("dateCreated")
        
        # Check Question against watermark
        if watermark and q_date:
            if q_date <= watermark:
                return records

        # 1. Parse Question post itself as a potential source of friction
        q_text = main_entity.get("text", "")
        q_id = f"so_q_{main_entity.get('upvoteCount', 0)}_{hashlib_id(title_text)}"
        
        if q_id not in seen_ids and len(q_text) > 30:
            seen_ids.add(q_id)
            record = self.build_record(
                source_id=q_id,
                source_url=url,
                author=q_author,
                title=title_text,
                text=q_text,
                normalized_text=q_text,
                published_at=q_date,
                metadata={
                    "topic": topic,
                    "post_type": "question",
                    "score": main_entity.get("upvoteCount", 0),
                    "answers_count": main_entity.get("answerCount", 0)
                }
            )
            records.append(normalize_record(record))

        # 2. Extract Answers
        answers = []
        acc_ans = main_entity.get("acceptedAnswer")
        if acc_ans:
            answers.append((acc_ans, "accepted_answer"))
            
        sug_ans = main_entity.get("suggestedAnswer")
        if sug_ans:
            if isinstance(sug_ans, list):
                for ans in sug_ans:
                    answers.append((ans, "suggested_answer"))
            else:
                answers.append((sug_ans, "suggested_answer"))

        for ans, ans_type in answers:
            ans_text = ans.get("text", "")
            ans_author = ans.get("author", {}).get("name", "SO User")
            ans_date = ans.get("dateCreated")
            ans_score = ans.get("upvoteCount", 0)
            
            if watermark and ans_date:
                if ans_date <= watermark:
                    continue
                    
            ans_id = f"so_a_{ans_score}_{hashlib_id(ans_text)}"
            if ans_id in seen_ids or len(ans_text) < 30:
                continue
            seen_ids.add(ans_id)

            record = self.build_record(
                source_id=ans_id,
                source_url=url,
                author=ans_author,
                title=f"Answer to: {title_text}",
                text=ans_text,
                normalized_text=ans_text,
                published_at=ans_date,
                metadata={
                    "topic": topic,
                    "post_type": ans_type,
                    "score": ans_score
                }
            )
            records.append(normalize_record(record))

        return records

    def _extract_from_dom(
        self,
        soup: BeautifulSoup,
        url: str,
        topic: str,
        watermark: Optional[str],
        seen_ids: set
    ) -> List[Dict[str, Any]]:
        """BS4 selector fallback for StackOverflow question threads."""
        records: List[Dict[str, Any]] = []

        # Question Title
        title_el = soup.select_one("#question-header h1 a") or soup.select_one("#question-header h1")
        title_text = title_el.text.strip() if title_el else ""
        if not title_text:
            return records

        # 1. Parse Question
        q_post = soup.select_one("#question")
        if q_post:
            body_el = q_post.select_one(".js-post-body")
            q_text = body_el.text.strip() if body_el else ""
            
            author_el = q_post.select(".user-info .user-details a")
            q_author = author_el[-1].text.strip() if author_el else "SO User"
            
            date_el = q_post.select_one(".user-info .user-action-time span.relativetime")
            q_date = date_el.get("title") if date_el else None  # title usually has absolute ISO format
            
            score_el = q_post.select_one(".js-vote-count")
            q_score = int(score_el.text.strip()) if score_el else 0

            is_new = True
            if watermark and q_date:
                if q_date <= watermark:
                    is_new = False
                    
            if is_new:
                q_id = f"so_q_{q_score}_{hashlib_id(q_text)}"
                if q_id not in seen_ids and len(q_text) > 30:
                    seen_ids.add(q_id)
                    record = self.build_record(
                        source_id=q_id,
                        source_url=url,
                        author=q_author,
                        title=title_text,
                        text=q_text,
                        normalized_text=q_text,
                        published_at=q_date,
                        metadata={
                            "topic": topic,
                            "post_type": "question",
                            "score": q_score
                        }
                    )
                    records.append(normalize_record(record))

        # 2. Parse Answers
        answers = soup.select(".answer")
        for ans in answers:
            body_el = ans.select_one(".js-post-body")
            ans_text = body_el.text.strip() if body_el else ""
            
            author_el = ans.select(".user-info .user-details a")
            ans_author = author_el[-1].text.strip() if author_el else "SO User"
            
            date_el = ans.select_one(".user-info .user-action-time span.relativetime")
            ans_date = date_el.get("title") if date_el else None
            
            score_el = ans.select_one(".js-vote-count")
            ans_score = int(score_el.text.strip()) if score_el else 0
            
            if watermark and ans_date:
                if ans_date <= watermark:
                    continue

            ans_id = f"so_a_{ans_score}_{hashlib_id(ans_text)}"
            if ans_id in seen_ids or len(ans_text) < 30:
                continue
            seen_ids.add(ans_id)

            record = self.build_record(
                source_id=ans_id,
                source_url=url,
                author=ans_author,
                title=f"Answer to: {title_text}",
                text=ans_text,
                normalized_text=ans_text,
                published_at=ans_date,
                metadata={
                    "topic": topic,
                    "post_type": "answer",
                    "score": ans_score
                }
            )
            records.append(normalize_record(record))

        return records

    def _discover_thread_urls_via_yahoo(self, *, topic: str, limit: int) -> List[str]:
        """Find public StackOverflow question thread URLs via Yahoo search."""
        query = f'"{topic}" stackoverflow questions'
        search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}"
        print(f"Discovering StackOverflow thread URLs via Yahoo: {search_url}")

        thread_urls: List[str] = []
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
                elif "stackoverflow.com/questions/" in href:
                    target_url = href

                if not target_url or "stackoverflow.com/questions/" not in target_url:
                    continue

                target_url = target_url.split("?")[0].split("#")[0].rstrip("/")
                if target_url not in thread_urls:
                    thread_urls.append(target_url)
                if len(thread_urls) >= limit:
                    break
        except Exception as e:
            print(f"Error discovering StackOverflow thread URLs via Yahoo: {e}")

        return thread_urls


def hashlib_id(value: str) -> str:
    """Helper to generate consistent short MD5 hash for ID components."""
    import hashlib
    return hashlib.md5(value.encode("utf-8")).hexdigest()[:12]
