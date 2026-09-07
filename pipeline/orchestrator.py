"""Hybrid Ingestion Orchestrator for the Universal Pain-Point Mining Pipeline.

Runs configured API scrapers concurrently and Browser scrapers sequentially
with per-scraper hard timeouts and isolated error handling. Deduplicates
all normalized records before passing to downstream AI stages.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    except Exception:
        pass

from pipeline.dedup import Deduplicator

# Scraper imports — API sources (lightweight HTTP requests)
from scrapers.api.hackernews_scraper import HackerNewsScraper
from scrapers.api.indiehackers_scraper import IndieHackersScraper
from scrapers.api.github_scraper import GitHubScraper
from scrapers.api.reddit_scraper import RedditScraper

# Scraper imports — Browser / Hybrid sources
from scrapers.browser.freelancer_scraper import FreelancerScraper
from scrapers.browser.stackoverflow_scraper import StackOverflowScraper
from scrapers.browser.quora_scraper import QuoraScraper
from scrapers.browser.g2_scraper import G2Scraper
from scrapers.browser.capterra_scraper import CapterraScraper
from scrapers.browser.appsumo_scraper import AppSumoScraper
from scrapers.browser.producthunt_scraper import ProductHuntScraper
from scrapers.browser.fiverr_scraper import FiverrScraper


_DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "pipeline",
    "config.json",
)


class Orchestrator:
    """Hybrid orchestrator coordinating concurrent API and sequential browser scrapers."""

    API_SOURCES = {
        "hackernews": HackerNewsScraper,
        "indiehackers": IndieHackersScraper,
        "github": GitHubScraper,
        "reddit": RedditScraper,
        "freelancer": FreelancerScraper,
    }

    BROWSER_SOURCES = {
        "stackoverflow": StackOverflowScraper,
        "quora": QuoraScraper,
        "g2": G2Scraper,
        "capterra": CapterraScraper,
        "appsumo": AppSumoScraper,
        "producthunt": ProductHuntScraper,
        "fiverr": FiverrScraper,
    }

    def __init__(
        self,
        config_path: Optional[str] = None,
        dedup_registry: Optional[str] = None,
        dedup_ttl_days: int = 30,
        output_path: Optional[str] = None,
    ) -> None:
        self.config_path = config_path or _DEFAULT_CONFIG_PATH
        self.config = self._load_config(self.config_path)
        self.dedup = Deduplicator(
            registry_path=dedup_registry,
            ttl_days=dedup_ttl_days,
        )
        self.output_path = output_path
        self.scrapers = {**self.API_SOURCES, **self.BROWSER_SOURCES}

    def _load_config(self, path: str) -> Dict[str, Any]:
        """Load and parse JSON configuration file."""
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"[Orchestrator] Warning: Failed to load config at {path} ({e}). Using empty config.")
        else:
            print(f"[Orchestrator] Warning: Config file not found at {path}. Using default fallback settings.")
        return {"settings": {}, "scrapers": {}}

    def _build_scraper_kwargs(
        self,
        source_name: str,
        cfg: Dict[str, Any],
        limit_override: Optional[int],
        headless: bool,
    ) -> Dict[str, Any]:
        """Construct arguments dictionary for a scraper's scrape() method."""
        kwargs: Dict[str, Any] = {}
        for k, v in cfg.items():
            if k not in ("enabled", "timeout_seconds"):
                kwargs[k] = v

        if limit_override is not None:
            kwargs["limit"] = limit_override

        # Pass headless to browser scrapers
        if source_name in self.BROWSER_SOURCES:
            kwargs["headless"] = headless

        return kwargs

    def _execute_scraper_safe(
        self,
        source_name: str,
        scraper_cls: Any,
        kwargs: Dict[str, Any],
        timeout_seconds: int,
        ignore_watermarks: bool = False,
    ) -> Tuple[str, List[Dict[str, Any]], float, Optional[str]]:
        """Run a single scraper with hard timeout protection and error trapping."""
        start_t = time.time()
        print(f"[Orchestrator] -> Starting '{source_name}' (timeout: {timeout_seconds}s)...")

        def _target() -> List[Dict[str, Any]]:
            try:
                scraper_inst = scraper_cls(ignore_watermarks=ignore_watermarks)
            except TypeError:
                scraper_inst = scraper_cls()
                if hasattr(scraper_inst, "ignore_watermarks"):
                    scraper_inst.ignore_watermarks = ignore_watermarks
            return scraper_inst.scrape(**kwargs) or []

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_target)
        try:
            records = future.result(timeout=timeout_seconds)
            elapsed = time.time() - start_t
            print(f"[Orchestrator]   [+] '{source_name}' finished: {len(records)} records in {elapsed:.1f}s")
            executor.shutdown(wait=False)
            return source_name, records, elapsed, None
        except concurrent.futures.TimeoutError:
            elapsed = time.time() - start_t
            print(f"[Orchestrator]   [-] '{source_name}' TIMED OUT after {elapsed:.1f}s (skipped)")
            executor.shutdown(wait=False, cancel_futures=True)
            return source_name, [], elapsed, f"Timed out after {timeout_seconds}s"
        except Exception as exc:
            elapsed = time.time() - start_t
            print(f"[Orchestrator]   [-] '{source_name}' FAILED in {elapsed:.1f}s: {exc}")
            executor.shutdown(wait=False)
            return source_name, [], elapsed, str(exc)

    def run_pipeline(
        self,
        sources: Optional[List[str]] = None,
        limit: Optional[int] = None,
        headless: bool = True,
        dry_run: bool = False,
        global_timeout: Optional[int] = None,
        max_workers: Optional[int] = None,
        ignore_watermarks: bool = False,
    ) -> List[Dict[str, Any]]:
        """Execute configured scrapers with hybrid parallel/sequential orchestration."""
        run_start = datetime.now(timezone.utc)
        print("\n" + "=" * 70)
        print(f"[Orchestrator] Pipeline Run Started: {run_start.isoformat()}")
        if ignore_watermarks:
            print("[Orchestrator] Mode: FRESH / IGNORE WATERMARKS (Fetching full datasets)")
        print("=" * 70)

        settings = self.config.get("settings", {})
        default_timeout = global_timeout or settings.get("default_timeout_seconds", 90)
        api_workers = max_workers or settings.get("api_max_workers", 4)
        scrapers_cfg = self.config.get("scrapers", {})

        # Determine which sources to run
        selected_sources = [s.lower() for s in sources] if sources else list(self.scrapers.keys())
        active_sources = []
        for s in selected_sources:
            if s not in self.scrapers:
                print(f"[Orchestrator] Warning: Unknown source '{s}', skipping.")
                continue
            src_cfg = scrapers_cfg.get(s, {})
            # If sources are explicitly requested, enable them regardless of config flag
            if sources or src_cfg.get("enabled", True):
                active_sources.append(s)

        if dry_run:
            print("\n[Dry-Run] Scraper Target Configurations:")
            for s in active_sources:
                src_cfg = scrapers_cfg.get(s, {})
                kwargs = self._build_scraper_kwargs(s, src_cfg, limit, headless)
                src_timeout = global_timeout or src_cfg.get("timeout_seconds", default_timeout)
                kind = "API (Parallel)" if s in self.API_SOURCES else "Browser (Sequential)"
                print(f"  * {s.upper():<15} [{kind}] timeout={src_timeout}s, params={kwargs}")
            print("\n[Dry-Run] Dry-run completed successfully.")
            return []

        all_raw_records: List[Dict[str, Any]] = []
        results_summary: List[Dict[str, Any]] = []

        api_to_run = [s for s in active_sources if s in self.API_SOURCES]
        browser_to_run = [s for s in active_sources if s in self.BROWSER_SOURCES]

        # -------------------------------------------------------------------
        # Phase A: Fast API Scrapers in Parallel
        # -------------------------------------------------------------------
        if api_to_run:
            print(f"\n--- Phase A: Running {len(api_to_run)} API Sources in Parallel (max_workers={api_workers}) ---")
            with concurrent.futures.ThreadPoolExecutor(max_workers=api_workers) as pool:
                future_map = {}
                for s in api_to_run:
                    src_cfg = scrapers_cfg.get(s, {})
                    kwargs = self._build_scraper_kwargs(s, src_cfg, limit, headless)
                    src_timeout = global_timeout or src_cfg.get("timeout_seconds", default_timeout)
                    scraper_cls = self.API_SOURCES[s]
                    fut = pool.submit(self._execute_scraper_safe, s, scraper_cls, kwargs, src_timeout, ignore_watermarks)
                    future_map[fut] = s

                for fut in concurrent.futures.as_completed(future_map):
                    src_name, records, elapsed, err = fut.result()
                    all_raw_records.extend(records)
                    results_summary.append({
                        "source": src_name,
                        "type": "API",
                        "records": len(records),
                        "time_s": f"{elapsed:.1f}",
                        "status": "OK" if not err else "ERR/TIMEOUT",
                        "error": err,
                    })

        # -------------------------------------------------------------------
        # Phase B: Browser Scrapers Sequentially (Isolated Playwright contexts)
        # -------------------------------------------------------------------
        if browser_to_run:
            print(f"\n--- Phase B: Running {len(browser_to_run)} Browser Sources Sequentially ---")
            for s in browser_to_run:
                src_cfg = scrapers_cfg.get(s, {})
                kwargs = self._build_scraper_kwargs(s, src_cfg, limit, headless)
                src_timeout = global_timeout or src_cfg.get("timeout_seconds", default_timeout)
                scraper_cls = self.BROWSER_SOURCES[s]

                src_name, records, elapsed, err = self._execute_scraper_safe(
                    s, scraper_cls, kwargs, src_timeout, ignore_watermarks
                )
                all_raw_records.extend(records)
                results_summary.append({
                    "source": src_name,
                    "type": "Browser",
                    "records": len(records),
                    "time_s": f"{elapsed:.1f}",
                    "status": "OK" if not err else "ERR/TIMEOUT",
                    "error": err,
                })

        # -------------------------------------------------------------------
        # Phase C: Ingestion Deduplication
        # -------------------------------------------------------------------
        print("\n--- Phase C: Deduplication & Ingestion Filtering ---")
        print(f"[Orchestrator] Total Raw Records Collected: {len(all_raw_records)}")
        new_records, skipped = self.dedup.filter_records(all_raw_records)
        print(f"[Orchestrator] Dedup Filter: {len(new_records)} unique records kept, {skipped} duplicates skipped.")

        # -------------------------------------------------------------------
        # Summary Table
        # -------------------------------------------------------------------
        run_end = datetime.now(timezone.utc)
        total_time = (run_end - run_start).total_seconds()

        print("\n" + "=" * 70)
        print(f"{'SOURCE':<16} {'TYPE':<10} {'STATUS':<14} {'TIME (s)':<10} {'RAW RECORDS':<12}")
        print("-" * 70)
        for r in results_summary:
            print(f"{r['source']:<16} {r['type']:<10} {r['status']:<14} {r['time_s']:<10} {r['records']:<12}")
        print("=" * 70)
        print(f"[Orchestrator] Total Execution Time: {total_time:.1f}s")
        print(f"[Orchestrator] Final Clean Ingested Records: {len(new_records)}")
        print("=" * 70 + "\n")

        return new_records

    def run(
        self,
        limit_per_scraper: int = 25,
        headless: bool = True,
        output_path: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Legacy helper for backward compatibility."""
        return self.run_pipeline(
            limit=limit_per_scraper,
            headless=headless,
        )
