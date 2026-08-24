"""G2 reviews scraper using Playwright browser automation."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup

from playwright.sync_api import sync_playwright

from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class G2Scraper(BaseScraper):
    """Fetch G2 product reviews using Playwright automation."""

    def __init__(self, headless: bool = False) -> None:
        super().__init__(source_name="g2")
        self.headless = headless

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        """Collect review records for default or user-provided software products."""
        products = kwargs.get("products") or ["zoom", "slack"]
        limit = int(kwargs.get("limit", 10))
        return self.scrape_products(products=products, limit=limit)

    def scrape_products(
        self,
        *,
        products: List[str],
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Scrape review pages for each product, respecting watermarks."""
        records: List[Dict[str, Any]] = []

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=self.headless,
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

                for product in products:
                    watermark_key = f"g2:{product}"
                    watermark = self._load_watermark(watermark_key)

                    url = f"https://www.g2.com/products/{product}/reviews"
                    print(f"Navigating to: {url}")
                    page.goto(url)

                    # Wait up to 3 seconds for initial load
                    try:
                        page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    page.wait_for_timeout(2000)

                    # Wait for redirect to finish and page title to stabilize
                    for _ in range(5):
                        title = (page.title() or "").lower()
                        if "loading" in title or not title:
                            print("Page still loading/redirecting, waiting...")
                            page.wait_for_timeout(2000)
                        else:
                            break

                    # Check if DataDome block is active
                    try:
                        title = (page.title() or "").lower()
                    except Exception:
                        title = ""
                    
                    print(f"Page loaded. Title: {page.title()}")
                    if "captcha" in title or "g2.com" == title or "attention required" in title or "just a moment" in title:
                        if self.headless:
                            print(f"Blocked by CAPTCHA in headless mode for product: {product}")
                            continue
                        else:
                            print("=" * 80)
                            print("WARNING: DataDome CAPTCHA/Challenge detected!")
                            print("Please solve the CAPTCHA in the opened Chromium window.")
                            print("=" * 80)
                            input("Once the review page loads, press ENTER here to continue...")

                    # Scroll down to trigger lazy loading of reviews
                    for _ in range(10):
                        try:
                            page.evaluate("window.scrollBy(0, 1000)")
                            page.wait_for_timeout(800)
                        except Exception:
                            break

                    # Wait for review articles to load
                    try:
                        page.wait_for_selector('article', timeout=10000)
                    except Exception:
                        pass

                    # Extract HTML and parse
                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")
                    
                    # DUAL-ENGINE PARSING:
                    # 1. Try JSON-LD parsing first (highly reliable on canonical page 1)
                    json_ld_reviews = []
                    scripts = soup.find_all("script", type="application/ld+json")
                    for script in scripts:
                        try:
                            data = json.loads(script.string or "")
                            if data.get("@type") == "SoftwareApplication" and "review" in data:
                                json_ld_reviews = data["review"]
                                break
                        except Exception:
                            pass

                    raw_reviews_data = []
                    if json_ld_reviews:
                        print(f"JSON-LD engine: Found {len(json_ld_reviews)} reviews.")
                        for r in json_ld_reviews:
                            author_name = r.get("author", {}).get("name", "G2 User")
                            title_text = r.get("name", "")
                            body_text = r.get("reviewBody", "")
                            date_str = r.get("datePublished")
                            rating_val = r.get("reviewRating", {}).get("ratingValue")
                            # Create a hash for ID if not provided
                            import hashlib
                            record_id = hashlib.md5(f"{title_text}-{author_name}".encode("utf-8")).hexdigest()
                            
                            raw_reviews_data.append({
                                "id": record_id,
                                "author": author_name,
                                "title": title_text,
                                "text": body_text,
                                "published_date": date_str,
                                "rating": rating_val
                            })
                    else:
                        # 2. Fallback to HTML DOM parsing (works for paginated pages too)
                        print("HTML DOM engine fallback: Parsing article tags...")
                        articles = soup.find_all("article")
                        for art in articles:
                            art_id = art.get("id") or ""
                            if "-review-" not in art_id:
                                continue
                            
                            author_el = art.select_one(".elv-justify-between .elv-font-bold")
                            author_name = author_el.text.strip() if author_el else "G2 User"
                            
                            title_el = art.select_one(".elv-text-lg.elv-font-bold")
                            title_text = title_el.text.strip() if title_el else ""
                            
                            rating_el = art.select_one(".elv-star-wrapper__desc__rating")
                            rating_val = None
                            if rating_el:
                                rating_text = rating_el.text.strip()
                                if "/" in rating_text:
                                    rating_val = rating_text.split("/")[0].strip()
                                    
                            date_str = None
                            for lbl in art.select(".elv-status-badge__label"):
                                txt = lbl.text.strip()
                                if "/" in txt:
                                    date_str = txt
                                    break
                                    
                            body_parts = []
                            for sec in art.select("section"):
                                h_el = sec.select_one("div")
                                b_el = sec.select_one("p")
                                if h_el and b_el:
                                    body_parts.append(f"{h_el.text.strip()}\n{b_el.text.strip()}")
                            body_text = "\n\n".join(body_parts)
                            
                            raw_reviews_data.append({
                                "id": art_id,
                                "author": author_name,
                                "title": title_text,
                                "text": body_text,
                                "published_date": date_str,
                                "rating": rating_val
                            })

                    product_records: List[Dict[str, Any]] = []
                    for item in raw_reviews_data[:limit]:
                        published_date_str = item["published_date"]
                        
                        # Filter using watermark
                        if watermark and published_date_str:
                            try:
                                from datetime import datetime
                                cleaned = watermark.split("T")[0]  # Just compare dates
                                try:
                                    pub_dt = datetime.fromisoformat(published_date_str)
                                except ValueError:
                                    try:
                                        pub_dt = datetime.strptime(published_date_str, "%m/%d/%Y")
                                    except ValueError:
                                        pub_dt = datetime.strptime(published_date_str, "%B %d, %Y")
                                
                                limit_dt = datetime.fromisoformat(cleaned)
                                if pub_dt.date() <= limit_dt.date():
                                    continue
                            except Exception:
                                pass

                        published_at_iso = None
                        if published_date_str:
                            try:
                                dt = None
                                try:
                                    dt = datetime.fromisoformat(published_date_str)
                                except ValueError:
                                    try:
                                        dt = datetime.strptime(published_date_str, "%m/%d/%Y")
                                    except ValueError:
                                        dt = datetime.strptime(published_date_str, "%B %d, %Y")
                                if dt:
                                    if dt.tzinfo is None:
                                        dt = dt.replace(tzinfo=timezone.utc)
                                    published_at_iso = dt.isoformat()
                            except Exception:
                                published_at_iso = published_date_str

                        record = self.build_record(
                            source_id=item["id"],
                            source_url=f"{url}#{item['id']}" if item["id"] else url,
                            author=item["author"],
                            title=item["title"],
                            text=item["text"],
                            normalized_text=item["text"],
                            published_at=published_at_iso,
                            metadata={
                                "rating": item["rating"],
                                "product": product,
                            },
                        )
                        product_records.append(normalize_record(record))

                    if product_records:
                        self._update_watermark_from_records(watermark_key, product_records)
                        records.extend(product_records)

                    # Polite delay between product iterations
                    time.sleep(2)

                browser.close()

        except Exception as e:
            print(f"Playwright error during scrape: {e}")

        return records
