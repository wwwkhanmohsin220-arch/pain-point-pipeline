"""Entry point for the Universal Pain-Point Mining Pipeline.

Run the ingestion pipeline:

    python main.py

Options
-------
    --sources LIST   Comma-separated list of sources (e.g. hackernews,github,reddit)
    --config PATH    Path to JSON configuration file (default: pipeline/config.json)
    --limit N        Override maximum records per topic/source
    --timeout SECS   Override global per-scraper timeout in seconds
    --concurrency N  Max concurrent workers for parallel API sources
    --output PATH    Write deduplicated output JSON to PATH for inspection
    --headed         Run browser scrapers in headed (visible) mode (default: headless)
    --dry-run        Validate configuration and print scraper targets without running
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from pipeline.orchestrator import Orchestrator


def parse_args(args: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Universal Pain-Point Mining Ingestion Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--sources",
        type=str,
        default=None,
        metavar="LIST",
        help="Comma-separated list of sources to run (e.g. hackernews,reddit,github)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="pipeline/config.json",
        metavar="PATH",
        help="Path to JSON configuration file (default: pipeline/config.json)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Override max records to fetch per topic/target",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        metavar="SECS",
        help="Global timeout in seconds for each scraper run",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        metavar="N",
        help="Max concurrent worker threads for API scrapers",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        metavar="PATH",
        help="Write final deduplicated records to this JSON file",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Run browser scrapers in headed (visible) mode",
    )
    parser.add_argument(
        "--fresh",
        "--ignore-watermarks",
        dest="fresh",
        action="store_true",
        help="Ignore watermark timestamps and perform a full fresh scrape",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print configuration and exit without running scrapers",
    )
    return parser.parse_args(args)


def main() -> int:
    args = parse_args()

    sources_list = [s.strip().lower() for s in args.sources.split(",")] if args.sources else None

    orch = Orchestrator(
        config_path=args.config,
        output_path=args.output,
    )

    records = orch.run_pipeline(
        sources=sources_list,
        limit=args.limit,
        headless=not args.headed,
        dry_run=args.dry_run,
        global_timeout=args.timeout,
        max_workers=args.concurrency,
        ignore_watermarks=args.fresh,
    )

    if args.dry_run:
        return 0

    if args.output and records:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(records, f, indent=2, ensure_ascii=False, default=str)
            print(f"[Main] Output successfully written to: {args.output}")
        except Exception as e:
            print(f"[Main] Warning: Could not write output file: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
