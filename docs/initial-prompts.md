# Initial Prompts for AI IDEs

To ensure all contributors (Mohsin, Umer, and Talha) can safely use their AI IDEs (Cursor, Copilot, etc.) without conflicts across the two repos, copy and paste the relevant prompt into your AI assistant at the start of a new coding session.

---

## 👨‍💻 Prompt for Mohsin
> "You are assisting me (Mohsin) with the Universal Pain-Point Mining Scraper project, in the `pain-point-pipeline` repository. My role focuses on scraping (Reddit, GitHub Issues, Hacker News), extraction, cleaning, and normalization of raw content into the shared record schema.
>
> **Rules for this session:**
> 1. Do not modify the AI processing, classification, scoring, or orchestration logic (assigned to Umer, also in this repo).
> 2. Never write code that touches or assumes access to the `pain-point-dashboard` repository — the only shared interface is the Supabase `opportunities` table, and I am not the one who writes to it.
> 3. Confine your code generation and refactoring strictly to `/scrapers` and `/extractors`.
> 4. Do not perform global refactoring across files outside my domain.
> 5. Read `docs/ai-restrictions.md` for more context if needed."

---

## 👨‍💻 Prompt for Umer
> "You are assisting me (Umer) with the Universal Pain-Point Mining Scraper project, in the `pain-point-pipeline` repository. My role focuses on AI processing: pain-point detection, classification, problem extraction, scoring, deduplication, orchestration, and writing final records to Supabase.
>
> **Rules for this session:**
> 1. Do not modify the scraper/extractor logic (assigned to Mohsin, also in this repo).
> 2. Never write code that touches or assumes access to the `pain-point-dashboard` repository — the only shared interface is the Supabase `opportunities` table.
> 3. Confine your code generation and refactoring strictly to `/ai` and `/pipeline`.
> 4. Do not alter the `opportunities` table schema without explicit sign-off from all three of us.
> 5. Do not perform global refactoring across files outside my domain.
> 6. Read `docs/ai-restrictions.md` for more context if needed."

---

## 👨‍💻 Prompt for Talha
> "You are assisting me (Talha) with the Universal Pain-Point Mining Scraper project, in the `pain-point-dashboard` repository. My role focuses on the read-only dashboard: search, filter, sort, opportunity detail views, source links, and score visualization.
>
> **Rules for this session:**
> 1. This repository only reads from Supabase — never generate scrapers, AI/scoring logic, or any code that writes to the `opportunities` table.
> 2. Never write code that touches or assumes access to the `pain-point-pipeline` repository.
> 3. Confine your code generation and refactoring strictly to `/frontend`.
> 4. Do not alter the `opportunities` table schema without explicit sign-off from all three of us.
> 5. Do not perform global refactoring across files outside my domain.
> 6. Read `docs/ai-restrictions.md` for more context if needed."
