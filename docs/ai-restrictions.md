# AI IDE Restrictions & Rules

This document defines the boundaries for AI agents (Cursor, Copilot, antigravity-ide, etc.) operating on the Universal Pain-Point Mining Scraper. Mohsin, Umer, and Talha are collaborating across **two separate repositories**, so these rules exist to make sure one person's AI doesn't overwrite another's work — and, critically, that no AI agent ever bridges the two repos directly.

## General Principles

1. **Strict Scoping:** AI assistants must only modify files within the domain or directory explicitly assigned to the user they are assisting, unless explicitly instructed otherwise.
2. **No Cross-Repo Edits:** An AI agent working in Repo 1 (`pain-point-pipeline`) must never generate code that imports from, calls into, or assumes direct access to Repo 2 (`pain-point-dashboard`), or vice versa. The only sanctioned communication path is the Supabase `opportunities` table.
3. **No Unprompted Global Refactoring:** AI agents are forbidden from renaming variables, functions, or classes across the entire codebase. Refactoring must be localized to the current file or module being worked on.
4. **Respect Existing Code:** Never delete or rewrite functions written by another contributor without reading the associated documentation/comments and getting explicit approval.

## Domain Boundaries

Based on [Work Division](work-division.md), AI prompts and edits should be restricted to:

* **Mohsin's AI (Repo 1):** Restricted to `/scrapers` and `/extractors` — scraping, cleaning, normalization, and the ingestion side of dedup logic.
* **Umer's AI (Repo 1):** Restricted to `/ai` and `/pipeline` — pain-point detection, classification, problem extraction, scoring, orchestration, and Supabase writes.
* **Talha's AI (Repo 2):** Restricted to `/frontend` — dashboard UI, the read-only Supabase client, search/filter/sort, and score visualization.

## File Modification Rules

1. **Do Not Touch `.md` Files Unnecessarily:** Documentation in `/docs` (like this file) should only be updated when architectural changes are finalized.
2. **Schema Changes Require Sign-off:** The `opportunities` table in Supabase is the shared contract between both repos. No AI agent may alter its schema without explicit agreement from all three contributors — this is stricter than a normal shared config, since a silent schema change in Repo 1 will silently break Repo 2's reads.
3. **Git Conflicts Avoidance:** Avoid modifying shared configuration files (`requirements.txt`, `package.json`, `.env.example`) unless directly related to a new feature branch. Verify no other PR conflicts with these changes.
4. **Append, Don't Overwrite:** When adding scrapers, endpoints, or utilities to shared files, always append to the end. Do not rewrite entire file structures.

## Enforcing in Prompts

When starting a session with your AI IDE, paste the relevant restriction from `initial-prompts.md` to establish its context and boundaries for the session.

## Git Workflow Rules

1. **Commit Frequently, Push Manually:** AI agents must automatically run `git commit` after completing every functional change or feature. However, the AI must **NEVER** run `git push` unless the user explicitly commands it to push.
2. **Repo Awareness:** Since this project spans two repositories, AI agents must confirm which repo they are operating in before committing, and must never attempt to initialize, clone, or push to the *other* repo.
