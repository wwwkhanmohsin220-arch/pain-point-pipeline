"""Fiverr gig scraper using DuckDuckGo discovery and Playwright page parsing."""

from __future__ import annotations

import hashlib
import json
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


class FiverrScraper(BaseScraper):
    """Fetch public Fiverr gig pages and normalize them into ingestion records."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="fiverr")
        self.headless = headless
        self._discovery_cache: Dict[str, Dict[str, str]] = {}

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect gig records for default or user-provided topics."""
        topics = kwargs.get("topics") or [
            "python automation",
            "web scraping",
            "ai chatbot",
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
        """Discover Fiverr gig URLs for each topic, then parse each gig page."""
        records: List[Dict[str, Any]] = []
        seen_ids = set()

        for topic in topics:
            watermark_key = f"fiverr:{topic}"
            watermark = self._load_watermark(watermark_key)
            gig_urls = self._discover_gig_urls(topic=topic, limit=limit, headless=headless)

            print(f"Found {len(gig_urls)} Fiverr gig URLs for topic '{topic}'")
            topic_records: List[Dict[str, Any]] = []

            for gig_url in gig_urls[:limit]:
                print(f"Loading Fiverr gig page: {gig_url}")
                record = None

                # In headless mode with search snippet already cached, use it immediately
                # to avoid prolonged anti-bot challenge delays (Arkose Labs/DataDome)
                if headless and gig_url in self._discovery_cache:
                    cached = self._discovery_cache[gig_url]
                    source_id = f"fiverr_{hashlib.md5(gig_url.encode('utf-8')).hexdigest()}"
                    if source_id not in seen_ids:
                        seen_ids.add(source_id)
                        raw_rec = self.build_record(
                            source_id=source_id,
                            source_url=gig_url,
                            author=cached.get("seller") or "fiverr_seller",
                            title=cached.get("title") or f"Fiverr gig on {topic}",
                            text=cached.get("snippet") or cached.get("title"),
                            normalized_text=cached.get("snippet") or cached.get("title"),
                            published_at=datetime.now(timezone.utc).isoformat(),
                            metadata={
                                "topic": topic,
                                "seller": cached.get("seller"),
                                "source": "fiverr",
                                "extraction_method": "search_snippet_fallback",
                            },
                        )
                        record = normalize_record(raw_rec)

                # If not cached or running in headed mode, try loading the live gig page
                if not record:
                    html = self._fetch_page_html(url=gig_url)
                    if not html and not headless:
                        html = self._load_page_html_with_playwright(url=gig_url, headless=headless)

                    if html:
                        record = self._parse_gig_page(
                            html=html,
                            url=gig_url,
                            topic=topic,
                            watermark=watermark,
                            seen_ids=seen_ids,
                        )

                # Fallback to discovery cache if page fetch failed
                if not record and gig_url in self._discovery_cache:
                    cached = self._discovery_cache[gig_url]
                    source_id = f"fiverr_{hashlib.md5(gig_url.encode('utf-8')).hexdigest()}"
                    if source_id not in seen_ids:
                        seen_ids.add(source_id)
                        raw_rec = self.build_record(
                            source_id=source_id,
                            source_url=gig_url,
                            author=cached.get("seller") or "fiverr_seller",
                            title=cached.get("title") or f"Fiverr gig on {topic}",
                            text=cached.get("snippet") or cached.get("title"),
                            normalized_text=cached.get("snippet") or cached.get("title"),
                            published_at=datetime.now(timezone.utc).isoformat(),
                            metadata={
                                "topic": topic,
                                "seller": cached.get("seller"),
                                "source": "fiverr",
                                "extraction_method": "search_snippet_fallback",
                            },
                        )
                        record = normalize_record(raw_rec)

                if record:
                    topic_records.append(record)

            if topic_records:
                self._update_watermark_from_records(watermark_key, topic_records)
                records.extend(topic_records)

            time.sleep(1)

        return records

    def _parse_yahoo_search_html(
        self,
        *,
        html: str,
        limit: int,
        gig_urls: List[str],
    ) -> None:
        """Parse Yahoo search result HTML to extract Fiverr gig URLs, titles, and snippets."""
        soup = BeautifulSoup(html, "html.parser")
        links = soup.find_all("a", href=True)

        for a in links:
            href = a["href"]
            target_url = ""
            if "r.search.yahoo.com" in href:
                match = re.search(r"/RU=([^/]+)", href)
                if match:
                    target_url = urllib.parse.unquote(match.group(1))
            elif "fiverr.com" in href:
                target_url = href

            if not target_url:
                continue

            parsed_url = urllib.parse.urlparse(target_url)
            netloc = parsed_url.netloc.lower()
            if not (netloc == "fiverr.com" or netloc.endswith(".fiverr.com")):
                continue

            if "block.fiverr.com" in netloc or "pro.fiverr.com" in netloc:
                target_url = urllib.parse.urlunparse(
                    parsed_url._replace(netloc="www.fiverr.com")
                )

            if not self._is_gig_url(target_url):
                continue

            target_url = target_url.split("?")[0].split("#")[0].rstrip("/")
            parts = [p for p in urllib.parse.urlparse(target_url).path.split("/") if p]
            seller = parts[0] if parts else "fiverr_seller"

            title_el = a.find(["h3", "h4"])
            clean_title = title_el.get_text().strip() if title_el else a.get_text().strip()
            clean_title = clean_title.split(" | Fiverr")[0].split(" - Fiverr")[0].strip()
            if "Fiverr" in clean_title and len(clean_title.split(" ")) > 3:
                clean_title = re.sub(r"^Fiverr.*?\.com\s*[^\w\s]*\s*", "", clean_title)

            parent_li = a.find_parent("li")
            desc = ""
            if parent_li:
                desc_el = parent_li.find("p") or parent_li.find("div", class_="compText")
                desc = desc_el.get_text().strip() if desc_el else clean_title

            if target_url not in gig_urls:
                gig_urls.append(target_url)
                self._discovery_cache[target_url] = {
                    "title": clean_title,
                    "snippet": desc or clean_title,
                    "seller": seller,
                }
            if len(gig_urls) >= limit:
                break

    def _discover_gig_urls(
        self,
        *,
        topic: str,
        limit: int,
        headless: bool = True,
    ) -> List[str]:
        """Find likely public Fiverr gig URLs through Yahoo search with unquoted fallback."""
        queries = [
            f'"{topic}" fiverr gig',
            f'{topic} fiverr gig',
        ]
        gig_urls: List[str] = []

        for q in queries:
            if len(gig_urls) >= limit:
                break
            search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(q)}"
            print(f"Discovering Fiverr gig URLs via Yahoo: {search_url}")

            try:
                time.sleep(1.0)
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
                with urllib.request.urlopen(req, timeout=10) as response:
                    html = response.read().decode("utf-8", errors="ignore")
                self._parse_yahoo_search_html(html=html, limit=limit, gig_urls=gig_urls)
            except Exception as e:
                print(f"Yahoo discovery note for '{q}': {e}")

        # If fast urllib yielded no gigs (e.g. INKApi 500 error), use Playwright
        if not gig_urls:
            print(f"Yahoo urllib returned 0 gigs for topic '{topic}'. Falling back to Playwright Yahoo discovery.")
            self._discover_gig_urls_via_playwright(topic=topic, limit=limit, headless=headless, gig_urls=gig_urls)

        return gig_urls

    def _discover_gig_urls_via_playwright(
        self,
        *,
        topic: str,
        limit: int,
        headless: bool = True,
        gig_urls: List[str],
    ) -> None:
        """Run Yahoo search through Playwright when plain urllib is blocked."""
        queries = [
            f'"{topic}" fiverr gig',
            f'{topic} fiverr gig',
        ]
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=headless,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-blink-features=AutomationControlled",
                    ],
                )
                context = browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                    viewport={"width": 1920, "height": 1080},
                )
                page = context.new_page()
                for q in queries:
                    if len(gig_urls) >= limit:
                        break
                    search_url = f"https://search.yahoo.com/search?p={urllib.parse.quote(q)}"
                    try:
                        page.goto(search_url, timeout=20000, wait_until="domcontentloaded")
                        page.wait_for_timeout(1000)
                        html = page.content()
                        self._parse_yahoo_search_html(html=html, limit=limit, gig_urls=gig_urls)
                    except Exception as e:
                        print(f"Playwright Yahoo search note for '{q}': {e}")
                try:
                    context.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
        except Exception as e:
            print(f"Playwright discovery failed for topic '{topic}': {e}")

    def _fetch_page_html(self, *, url: str) -> Optional[str]:
        """Fetch a Fiverr page over HTTP before falling back to Playwright."""
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/122.0.0.0 Safari/537.36"
                    ),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as response:
                html = response.read().decode("utf-8", errors="ignore")
            if self._looks_blocked(title="", html=html):
                return None
            return html
        except Exception:
            return None

    def _load_page_html_with_playwright(self, *, url: str, headless: bool) -> Optional[str]:
        """Open Chromium only when the plain HTTP page fetch is not enough."""
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=headless,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-blink-features=AutomationControlled",
                    ],
                )
                context = browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                    viewport={"width": 1920, "height": 1080},
                )
                context.add_init_script(
                    """
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                    """
                )
                page = context.new_page()
                try:
                    html = self._load_page_html(page=page, url=url)
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
                    try:
                        browser.close()
                    except Exception:
                        pass
                return html
        except Exception as e:
            print(f"Playwright fallback note for Fiverr page {url}: {e}")
            return None

    def _load_page_html(self, *, page: Any, url: str) -> Optional[str]:
        """Load a Fiverr page and return its HTML, or None if blocked/challenged."""
        for attempt in range(2):
            try:
                page.goto(url, timeout=15000, wait_until="domcontentloaded")
                page.wait_for_timeout(2000)

                title = (page.title() or "").lower()
                html = page.content()
                if self._looks_blocked(title=title, html=html):
                    print(f"Fiverr challenge or block page detected for {url}. Falling back to search snippet.")
                    return None

                return html
            except Exception as e:
                print(f"Error loading Fiverr page {url} (attempt {attempt + 1}): {e}")
                page.wait_for_timeout(1000)
        return None

    def _parse_gig_page(
        self,
        *,
        html: str,
        url: str,
        topic: str,
        watermark: Optional[str],
        seen_ids: set,
    ) -> Optional[Dict[str, Any]]:
        """Parse a Fiverr gig page into one normalized record."""
        soup = BeautifulSoup(html, "html.parser")
        structured_items = self._extract_structured_items(soup)

        title = self._pick_first(
            self._extract_json_value(structured_items, ["name", "headline"]),
            self._meta_content(soup, "og:title"),
            self._text_of(soup.find("h1")),
        )
        description = self._pick_first(
            self._extract_dom_description(soup),
            self._extract_json_value(structured_items, ["description"]),
            self._meta_content(soup, "description"),
            self._meta_content(soup, "og:description"),
        )

        if not title or not description or len(description.strip()) < 20:
            print(f"Skipping Fiverr page with insufficient content: {url}")
            return None

        author = self._extract_author(soup=soup, structured_items=structured_items, url=url)
        price = self._extract_price(soup=soup, structured_items=structured_items)
        rating = self._extract_rating(structured_items)
        reviews_count = self._extract_reviews_count(structured_items)
        published_at = self._extract_published_at(structured_items)

        if watermark and published_at and published_at <= watermark:
            return None

        source_id = f"fiverr_{hashlib.md5(url.encode('utf-8')).hexdigest()}"
        if source_id in seen_ids:
            return None
        seen_ids.add(source_id)

        record = self.build_record(
            source_id=source_id,
            source_url=url,
            author=author,
            title=title,
            text=description,
            normalized_text=description,
            published_at=published_at,
            metadata={
                "topic": topic,
                "seller": author,
                "price": price,
                "rating": rating,
                "reviews_count": reviews_count,
                "gig_url": url,
                "scraped_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return normalize_record(record)

    def _extract_structured_items(self, soup: BeautifulSoup) -> List[Dict[str, Any]]:
        """Collect JSON-LD objects from the page."""
        items: List[Dict[str, Any]] = []
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                parsed = json.loads(script.get_text() or "")
                if isinstance(parsed, list):
                    items.extend(item for item in parsed if isinstance(item, dict))
                elif isinstance(parsed, dict):
                    graph = parsed.get("@graph")
                    if isinstance(graph, list):
                        items.extend(item for item in graph if isinstance(item, dict))
                    items.append(parsed)
            except Exception:
                continue
        return items

    def _extract_dom_description(self, soup: BeautifulSoup) -> Optional[str]:
        """Fallback description parser for Fiverr's rendered gig body."""
        desc_div = soup.find("div", class_="gig-description") or soup.find("div", class_="description-content") or soup.find("div", class_="description-wrapper")
        if desc_div:
            return desc_div.get_text("\n", strip=True)

        headings = soup.find_all(["h2", "h3"])
        for heading in headings:
            label = heading.get_text(" ", strip=True).lower()
            if "about this gig" not in label and "about the seller" not in label:
                continue
            parts = []
            for sibling in heading.find_all_next(["p", "li"], limit=12):
                text = sibling.get_text(" ", strip=True)
                if text and text not in parts:
                    parts.append(text)
            if parts:
                return "\n".join(parts)
        return None

    def _extract_author(self, *, soup: BeautifulSoup, structured_items: List[Dict[str, Any]], url: str) -> str:
        username = None
        match = re.search(r"fiverr\.com/([^/?#]+)/", url)
        if match:
            username = match.group(1)

        author = self._extract_json_value(structured_items, ["seller", "brand", "author"])
        if isinstance(author, dict):
            author = author.get("name")
        if isinstance(author, str) and author.strip():
            cleaned_author = author.strip()
            if cleaned_author.lower() != "fiverr":
                return cleaned_author

        if username:
            return username

        seller_link = soup.find("a", href=re.compile(r"^/[^/]+/?$"))
        if seller_link:
            return seller_link.get_text(" ", strip=True) or "Fiverr Seller"

        return "Fiverr Seller"

    def _extract_price(self, *, soup: BeautifulSoup, structured_items: List[Dict[str, Any]]) -> Optional[str]:
        offer = self._extract_json_value(structured_items, ["offers"])
        if isinstance(offer, dict):
            price = offer.get("price") or offer.get("lowPrice")
            currency = offer.get("priceCurrency")
            if price and currency:
                return f"{price} {currency}"
            if price:
                return str(price)

        text = soup.get_text(" ", strip=True)
        match = re.search(r"(?:from|starting at)?\s*\$[\d,]+(?:\.\d{2})?", text, re.IGNORECASE)
        return match.group(0).strip() if match else None

    def _extract_rating(self, structured_items: List[Dict[str, Any]]) -> Optional[float]:
        rating_obj = self._extract_json_value(structured_items, ["aggregateRating", "reviewRating"])
        if isinstance(rating_obj, dict):
            value = rating_obj.get("ratingValue")
            try:
                return float(value)
            except Exception:
                return None
        return None

    def _extract_reviews_count(self, structured_items: List[Dict[str, Any]]) -> Optional[int]:
        rating_obj = self._extract_json_value(structured_items, ["aggregateRating"])
        if isinstance(rating_obj, dict):
            count = rating_obj.get("reviewCount") or rating_obj.get("ratingCount")
            try:
                return int(str(count).replace(",", ""))
            except Exception:
                return None
        return None

    def _extract_published_at(self, structured_items: List[Dict[str, Any]]) -> Optional[str]:
        date_value = self._extract_json_value(
            structured_items,
            ["datePublished", "dateModified", "uploadDate"],
        )
        return date_value if isinstance(date_value, str) and date_value.strip() else None

    def _extract_json_value(self, items: List[Dict[str, Any]], keys: List[str]) -> Any:
        for item in items:
            for key in keys:
                if key in item and item.get(key):
                    return item.get(key)
        return None

    def _meta_content(self, soup: BeautifulSoup, key: str) -> Optional[str]:
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if not tag:
            return None
        value = tag.get("content")
        return value.strip() if isinstance(value, str) and value.strip() else None

    def _text_of(self, tag: Any) -> Optional[str]:
        if not tag:
            return None
        value = tag.get_text(" ", strip=True)
        return value if value else None

    def _pick_first(self, *values: Any) -> Optional[str]:
        for value in values:
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def _unwrap_ddg_url(self, href: str) -> str:
        if not href:
            return ""
        if "uddg=" in href:
            parsed_href = urllib.parse.urlparse(href)
            query_params = urllib.parse.parse_qs(parsed_href.query)
            if "uddg" in query_params:
                return query_params["uddg"][0]
        return href

    def _is_gig_url(self, url: str) -> bool:
        if not url or "fiverr.com/" not in url:
            return False
        parsed = urllib.parse.urlparse(url)
        netloc = parsed.netloc.lower()
        if netloc not in ("fiverr.com", "www.fiverr.com"):
            return False
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) != 2:
            return False
        blocked_roots = {
            "categories",
            "gigs",
            "search",
            "users",
            "support",
            "pages",
            "business",
            "pro",
            "cat",
            "hc",
            "help",
            "resources",
            "logo-maker",
        }
        return parts[0].lower() not in blocked_roots

    def _looks_blocked(self, *, title: str, html: str) -> bool:
        lowered = html.lower()
        title_lower = (title or "").lower()
        blocked_terms = [
            "captcha",
            "are you human",
            "access denied",
            "temporarily unavailable",
            "checking your browser",
            "it needs a human touch",
            "complete the task and we'll get you right back",
            "datadome",
        ]
        return any(term in title_lower or term in lowered for term in blocked_terms)
