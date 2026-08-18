# Mohsin Work Log

Use this file to track work in the `scrapers` and `extractors` areas of `pain-point-pipeline`.
Check items off as they are completed, and add new items under the appropriate section when needed.

## Phase 1: Scraper Foundation

- [x] Build [`base_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/base_scraper.py) as a shared reusable layer
- [x] Implement cleaning helpers [`extractors/clean.py`](file:///c:/Users/ahmad/pain-point-pipeline/extractors/clean.py) for raw source content
- [x] Implement normalization helpers [`extractors/normalize.py`](file:///c:/Users/ahmad/pain-point-pipeline/extractors/normalize.py) for the shared record schema
- [x] Build the Reddit scraper [`scrapers/api/reddit_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/api/reddit_scraper.py) end-to-end (integrating clean & normalize)

## Phase 2: API Source Expansion

- [ ] Implement the GitHub Issues scraper in [`scrapers/api/github_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/api/github_scraper.py) (currently 0 bytes)
- [ ] Update and integrate Hacker News scraper in [`scrapers/api/hackernews_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/api/hackernews_scraper.py) (needs normalization & cleaning integration)
- [ ] Add pagination and retry handling for API sources (Reddit, GitHub, Hacker News)
- [ ] Add focused verification/tests for scraper and extractor outputs

## Phase 3: Browser-Based Source Expansion

- [ ] Implement Playwright-based community/dev scrapers:
  - [ ] Indie Hackers ([`scrapers/browser/indiehackers_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/indiehackers_scraper.py))
  - [ ] Quora ([`scrapers/browser/quora_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/quora_scraper.py))
  - [ ] Stack Overflow ([`scrapers/browser/stackoverflow_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/stackoverflow_scraper.py))
- [ ] Implement Playwright-based freelance platforms (high signal):
  - [ ] Upwork ([`scrapers/browser/upwork_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/upwork_scraper.py))
  - [ ] Fiverr ([`scrapers/browser/fiverr_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/fiverr_scraper.py))
  - [ ] Freelancer.com ([`scrapers/browser/freelancer_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/freelancer_scraper.py))
- [ ] Implement Playwright-based software review platforms (priority 2-3 star reviews):
  - [ ] G2 ([`scrapers/browser/g2_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/g2_scraper.py))
  - [ ] Capterra ([`scrapers/browser/capterra_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/capterra_scraper.py))
  - [ ] AppSumo ([`scrapers/browser/appsumo_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/appsumo_scraper.py))
  - [ ] Product Hunt ([`scrapers/browser/producthunt_scraper.py`](file:///c:/Users/ahmad/pain-point-pipeline/scrapers/browser/producthunt_scraper.py))

## Phase 4: Pipeline Handoff & Ingestion

- [ ] Ensure normalized records flow cleanly into orchestration logic via `pipeline/orchestrator.py`
- [ ] Implement the ingestion side of deduplication (content hashing) before records reach scoring
