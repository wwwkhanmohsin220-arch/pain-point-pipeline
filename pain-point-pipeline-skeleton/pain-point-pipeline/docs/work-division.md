# Work Division & Comprehensive Member Phases

This document outlines responsibility allocation and phased roadmaps for **Mohsin**, **Umer**, and **Talha** across the two-repository architecture of the Universal Pain-Point Mining Scraper.

Repository 1 (`pain-point-pipeline`) is a background program with no UI — it scrapes, processes, and writes to Supabase. Repository 2 (`pain-point-dashboard`) is the user-facing app — it only reads from Supabase.

---

## 👨‍💻 Mohsin's Roadmap
**Repo:** `pain-point-pipeline` (Dev 1)
**Domain:** Scraping, Extraction, Cleaning, Normalization.

* **Phase 1: Scraper Foundation**
    * Build `base_scraper.py` and the first working scraper (Reddit, via PRAW/API) end-to-end.
    * Implement cleaning + normalization (`extractors/clean.py`, `extractors/normalize.py`) into the shared record shape: `source, source_id, source_url, author, title, text, normalized_text, published_at, metadata`.
* **Phase 2: API Source Expansion**
    * Add GitHub Issues (GitHub API) and Hacker News (HN API) scrapers.
    * Handle rate limits, pagination, and failure/retry logic per source.
* **Phase 3: Browser-Based Source Expansion**
    * Add Playwright-based scrapers for Indie Hackers, Quora, and Stack Overflow (community/dev sources).
    * Add freelance platforms — Upwork, Fiverr, Freelancer.com — high-signal since people are already paying humans to solve the problem.
    * Add review platforms — G2, Capterra, AppSumo, Product Hunt — prioritizing 2–3 star reviews.
* **Phase 4: Pipeline Handoff**
    * Ensure normalized records flow cleanly into Umer's AI layer via `pipeline/orchestrator.py`.
    * Own the ingestion side of dedup (content hashing) before records reach scoring.

---

## 👨‍💻 Umer's Roadmap
**Repo:** `pain-point-pipeline` (Dev 2)
**Domain:** AI Processing, Classification, Scoring.

* **Phase 1: Detection & Classification**
    * Build against seeded/sample normalized records (doesn't need to wait on Mohsin's scrapers).
    * Implement pain-point detection (`ai/pain_point_detector.py`) — real problem vs. noise.
    * Implement classification (`ai/classifier.py`): Bug, Feature Request, Automation Need, Manual Workflow, Missing Integration, Software Gap, Noise.
* **Phase 2: Extraction & Scoring**
    * Implement problem extraction (`ai/problem_extractor.py`) — turn messy complaints into clean problem statements.
    * Implement `ai/scorer.py`: pain score, automation potential, combined opportunity score.
* **Phase 3: Dedup & Orchestration**
    * Own `pipeline/orchestrator.py` and `pipeline/dedup.py` (semantic similarity/clustering as a stretch goal beyond content hashing).
    * Finalize writes to Supabase via `db/supabase_client.py`.

---

## 👨‍💻 Talha's Roadmap
**Repo:** `pain-point-dashboard` (Dev 3)
**Domain:** Dashboard, Read-only Supabase Layer, Search/Filter/Sort.

* **Phase 1: Dashboard Foundation**
    * Set up the frontend project and a read-only Supabase client (`lib/supabase.ts`).
    * Build against seeded rows in the `opportunities` table — doesn't need to wait on the pipeline being finished.
* **Phase 2: Core UI**
    * Build `OpportunityCard`, `ScoreBadge`, and `FilterBar` components.
    * Implement search, filter (by category/source), and sort (by pain/opportunity/automation score).
* **Phase 3: Polish & Detail Views**
    * Opportunity detail view: full evidence, source links, score breakdown.
    * Score visualization (e.g. 🔥 HIGH OPPORTUNITY styling for top-ranked items).
    * Swap seed data for live pipeline output once Repo 1 is producing real records.

---

## Cross-Repo Rule
Neither repo may modify the other. The `opportunities` table schema in Supabase is the only shared contract — changes require agreement from all three before either repo is touched.
