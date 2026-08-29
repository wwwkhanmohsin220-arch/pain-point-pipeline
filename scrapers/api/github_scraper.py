"""GitHub Issues scraper using the public REST API."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from extractors.clean import merge_text_parts
from extractors.normalize import normalize_record
from scrapers.base_scraper import BaseScraper


class GitHubScraper(BaseScraper):
    """Collect issues from GitHub repositories via the REST API."""

    def __init__(self, token: Optional[str] = None) -> None:
        super().__init__(source_name="github")
        self.token = token or os.getenv("GITHUB_TOKEN", "")
        self.user_agent = "pain-point-pipeline/0.1"

    def scrape(self, *args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        repositories = kwargs.get("repositories") or kwargs.get("topics") or [
            "microsoft/vscode",
            "supabase/supabase",
            "n8n-io/n8n",
        ]
        if isinstance(repositories, str):
            repositories = [repositories]

        limit = int(kwargs.get("limit", 30))
        state = kwargs.get("state", "open")
        labels = kwargs.get("labels", [])

        all_records: List[Dict[str, Any]] = []
        for repo in repositories:
            records = self.scrape_repository(
                repo_name=repo,
                limit=limit,
                state=state,
                labels=labels
            )
            all_records.extend(records)
        return all_records

    def scrape_repository(
        self,
        *,
        repo_name: str,
        limit: int = 30,
        state: str = "open",
        labels: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        repo_name = repo_name.strip().strip("/")
        if "/" not in repo_name:
            raise ValueError(f"Invalid repository name format '{repo_name}'. Expected 'owner/repo'.")

        watermark_key = f"github:{repo_name}"
        watermark = self._load_watermark(watermark_key)

        per_page = min(limit, 100)
        params = [
            f"state={state}",
            f"per_page={per_page}"
        ]
        if labels:
            labels_str = ",".join(labels)
            params.append(f"labels={labels_str}")
        if watermark:
            params.append(f"since={watermark}")

        url = f"https://api.github.com/repos/{repo_name}/issues?{'&'.join(params)}"
        payload = self._fetch_json(url)
        if not isinstance(payload, list):
            return []

        records: List[Dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            if "pull_request" in item:
                continue

            record = self._issue_to_record(item, repo_name)
            records.append(record)
            
            if len(records) >= limit:
                break

        if records:
            self._update_watermark_from_records(watermark_key, records)

        return records

    def _issue_to_record(self, item: Dict[str, Any], repo_name: str) -> Dict[str, Any]:
        title = item.get("title")
        raw_text = item.get("body")
        normalized_text = merge_text_parts(title, raw_text)

        source_url = item.get("html_url", "")
        author_info = item.get("user")
        author = author_info.get("login") if isinstance(author_info, dict) else None

        record = self.build_record(
            source_id=str(item.get("id", "")),
            source_url=source_url,
            author=author,
            title=title,
            text=raw_text,
            normalized_text=normalized_text,
            published_at=item.get("created_at"),
            metadata={
                "repository": repo_name,
                "number": item.get("number"),
                "state": item.get("state"),
                "labels": [label.get("name") for label in item.get("labels", []) if isinstance(label, dict)],
                "comments_count": item.get("comments"),
                "reactions": item.get("reactions", {}),
            },
        )
        return normalize_record(record)

    def _fetch_json(self, url: str) -> Any:
        retries = 3
        backoff = 1.0
        headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": self.user_agent
        }
        if self.token:
            headers["Authorization"] = f"token {self.token}"

        req = Request(url, headers=headers)

        for attempt in range(retries):
            try:
                with urlopen(req, timeout=20) as response:
                    return json.loads(response.read().decode("utf-8"))
            except HTTPError as e:
                if e.code == 403:
                    reset_time = e.headers.get("X-RateLimit-Reset")
                    if reset_time:
                        try:
                            sleep_dur = max(float(reset_time) - time.time(), 0) + 1
                            if sleep_dur < 10:
                                time.sleep(sleep_dur)
                                continue
                        except Exception:
                            pass
                if attempt < retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                else:
                    return None
            except Exception:
                if attempt < retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                else:
                    return None
