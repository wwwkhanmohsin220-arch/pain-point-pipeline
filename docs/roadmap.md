# Universal Pain-Point Mining Scraper — Roadmap & Architecture

## Overview
An automated system that continuously mines the internet (Reddit, GitHub Issues, Hacker News, and later freelance/review sites) for real human pain points, and converts them into structured, ranked software/automation opportunities. The scraper is just the input — the real product is the pipeline that turns frustration into validated, scored opportunities.

## Architecture: Two Independent Repositories

The project is deliberately split into two repos that **never communicate directly** — they only share a Supabase Postgres database as the communication boundary.

```
Repository 1 (Data Pipeline)                Repository 2 (Dashboard)
┌─────────────────────────┐                 ┌─────────────────────────┐
│ Mohsin → Scraping        │                 │ Talha → Read Supabase    │
│           ↓               │                 │           ↓               │
│ Umer → AI + Scoring       │   Supabase      │       Dashboard           │
│           ↓               │ ←── writes ──── │  Search / Filter / Sort  │
│       WRITE DATA          │ ──── reads ───→ │        Opportunity UI    │
└─────────────────────────┘                 └─────────────────────────┘
```

This means: if the dashboard breaks, scraping keeps running. If a scraper breaks, the dashboard still shows existing data. Each repo can be developed and deployed independently.

## Data Sources (Full List)

| Category | Platforms | Collection Method |
|---|---|---|
| **Communities** | Reddit, Hacker News / Ask HN, Indie Hackers, Quora | API where available (PRAW, HN API); Playwright for the rest |
| **Freelance/Gig** | Upwork, Fiverr, Freelancer.com | Playwright (no public API) — high signal since people are already paying humans |
| **Software Reviews** | G2, Capterra, AppSumo, Product Hunt | Playwright — 2–3 star reviews are highest value |
| **Developer Sources** | GitHub Issues, Stack Overflow | GitHub API, Stack Exchange API |

MVP ships with Reddit + GitHub Issues + Hacker News (all API-based, fastest to stand up). Everything else is Phase 2+ and mostly Playwright-based since these platforms don't expose public APIs.

## Repository 1 Skeleton — `pain-point-pipeline`

```
pain-point-pipeline/
├── scrapers/                        # Mohsin
│   ├── base_scraper.py
│   ├── api/                          # MVP — Phase 1
│   │   ├── reddit_scraper.py
│   │   ├── github_scraper.py
│   │   └── hackernews_scraper.py
│   └── browser/                      # Phase 2+ — Playwright-based
│       ├── indiehackers_scraper.py
│       ├── quora_scraper.py
│       ├── stackoverflow_scraper.py
│       ├── upwork_scraper.py
│       ├── fiverr_scraper.py
│       ├── freelancer_scraper.py
│       ├── g2_scraper.py
│       ├── capterra_scraper.py
│       ├── appsumo_scraper.py
│       └── producthunt_scraper.py
├── extractors/                       # Mohsin
│   ├── clean.py
│   └── normalize.py
├── ai/                          # Umer
│   ├── pain_point_detector.py
│   ├── classifier.py
│   ├── problem_extractor.py
│   ├── scorer.py                # pain_score, opportunity_score, automation_potential
│   └── prompts/
├── pipeline/                    # Shared — Umer owns orchestration, Mohsin owns ingestion side
│   ├── orchestrator.py
│   ├── dedup.py                 # content hashing, future semantic clustering
│   └── config.py
├── db/
│   └── supabase_client.py       # writes only
├── tests/
├── requirements.txt
├── .env.example
└── main.py
```

## Repository 2 Skeleton — `pain-point-dashboard`

```
pain-point-dashboard/
├── frontend/                    # Talha
│   ├── app/                     # Next.js app router (or pages/)
│   ├── components/
│   │   ├── OpportunityCard.tsx
│   │   ├── ScoreBadge.tsx
│   │   └── FilterBar.tsx
│   ├── lib/
│   │   └── supabase.ts          # read-only client
│   └── styles/
├── public/
├── package.json
├── .env.example
└── README.md
```

## Data Contract — `opportunities` table (Supabase)

This table is the *only* interface between the two repos. Changes must be agreed by all three before either repo touches it.

```
opportunities
├── id
├── source
├── source_url
├── title
├── text
├── normalized_text
├── category
├── problem_statement
├── evidence
├── pain_score
├── opportunity_score
├── automation_potential
├── content_hash
└── created_at
```

## Build Order (MVP)

1. **Lock the Supabase schema first** — this is the contract between both repos and unblocks Umer and Talha before scraping is finished.
2. **Mohsin ships one scraper source (Reddit)** end-to-end through normalization, fast — proves the pipeline shape with real data.
3. **Umer builds AI processing in parallel** against seeded/sample normalized rows, then wires in real scraper output once available.
4. **Talha builds the dashboard in parallel** against the same seeded Supabase rows — never blocked on the scraper being "done."
5. Expand scraper sources (GitHub Issues, Hacker News) once the full loop (collect → normalize → detect → classify → score → dedupe → save → display) works reliably end-to-end.

## Future Milestones
* **Phase 1:** Single-source scraper (Reddit) + schema + seed data; all three building in parallel.
* **Phase 2:** Remaining API sources (GitHub Issues, Hacker News), AI scoring pipeline fully wired to real data, dashboard reading live rows.
* **Phase 3:** Browser-based sources — Indie Hackers, Quora, Stack Overflow, then freelance platforms (Upwork, Fiverr, Freelancer.com) and review sites (G2, Capterra, AppSumo, Product Hunt), plus dedup/clustering improvements and score tuning.
