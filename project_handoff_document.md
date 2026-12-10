# Study-LMS-2 — Project Handoff & Context Brief

**Repository:** `aryaa-03/study-lms-2` (Latest state: `Study-LMS-2-upgrade-v11`)  
**Owner Environment:** macOS Apple Silicon (M2, 16 GB RAM, 256 GB SSD, Timezone: `Asia/Kolkata`)  
**Purpose of This Document:** Give any new coding agent complete, up-to-date context on the product vision, key decisions and *why* we made them, what is currently built in `v11`, what still needs verification or cleanup, and the non-negotiable safety rules.

---

## 1. The Problem We Are Solving

University students preparing for end-term exams (and self-directed technical learners) currently juggle 5–6 disconnected tools: YouTube playlists/marathon lectures, NoteGPT, Google NotebookLM, GeeksforGeeks articles, Anki flashcards, and past university exam PDFs (PYQs). Existing platforms either lock core workflows behind paid SaaS tiers, truncate 10–15+ hour marathon videos, break your study schedule whenever exam dates shift, or drown the student in cluttered, eye-straining interfaces.

## 2. The Solution & Product Vision

**Study-LMS-2** is a private, lightweight, zero-subscription, **local-first Personal AI Study Companion & LMS** that turns YouTube videos/playlists, PDFs, web articles, and past exam papers into a single, calm, exam-ready workspace—while maintaining a clean security/auth path for eventual multi-user hosted deployment (`AUTH_MODE=supabase`).

### Core Product Inspirations (And How We Improve on Them)
- **CourseIt (`courseit.xyz`):** Subtitle-driven video splitting, "start Lesson 1 immediately while the rest builds quietly in the background," 2-minute diagnostic pre-test (`Tested Out`), and "Miss a quiz question → replay the exact `[MM:SS]` clip." *Our upgrade:* free local BYOK execution, windowed partitioning for 15+ hour marathons, decoupled Concept Clips for instant offline day repacking, plus PDFs, PYQs, and Cram Sheets.
- **GeeksforGeeks (GfG):** Scannable, standalone tutorial-style notes (*Overview → Intuition → Formal Definitions/Formulas → Worked Examples → Comparison Tables → Exam Revision Bullets*) readable without watching the full video, enhanced with clickable `[MM:SS]` video jump pills.
- **Google NotebookLM & NoteGPT:** Multi-source Subject Notebooks (YouTube + PDFs + web docs) with contextual `Ask AI` (`This Lesson` vs. `Entire Notebook`), verifiable timestamp/source citations (never leaking raw internal chunk IDs), quick prompt chips, highlight-to-explain, and `"Save to My Notes"`.
- **Coursera, Udemy, Khan Academy & Linear:** Whisper-quiet top chrome, linear `Module › Lesson` breadcrumbs, live video-time synced notes, sticky in-notes section jump bar, bottom `"Mark Complete & Continue → [Next Topic]"` momentum bar, and calm 3-state mastery indicators.
- **Anki (`FSRS`):** Auto-generated spaced-repetition flashcards from lessons and missed quiz questions, tied directly back to source timestamps.

---

## 3. Key Architectural & Design Decisions (And Why)

1. **2-Layer Decoupled Partitioning & Scheduling (Critical Decision):**
   - *Decision:* Separate **Layer 1 (Immutable ~10–15 min Concept / Sub-Topic Clips in `lessons`)** from **Layer 2 (Mutable Calendar Day Mapping)**.
   - *Why:* Coupling notes or video splits to `Day 1` / `Day 2` breaks everything when an exam date or daily study budget changes. With 2 layers, all notes, quizzes, flashcards, and completion states attach permanently to Concept Clips, and changing the exam date, number of days, `minutes_per_day`, `playback_speed` (`1.0x`–`2.0x`), or rest days repacks the calendar in `< 10ms` using 100% deterministic math with **zero AI calls**, **zero lost notes**, and 1-click Undo.
2. **Subtitles as Single Source of Truth + Real Topic Titles:**
   - *Decision:* Partition videos using full timestamped subtitles/transcripts (via `LLMGateway` in sliding windows for marathon videos, plus a keyword-based deterministic fallback when no API key is configured) and auto-upgrade placeholder titles (`[MM:SS - MM:SS]` / `— Part N`) when LLM notes generate a crisp `# Topic Title`.
   - *Why:* Previously, passing `transcript_data=None` on import froze every clip on raw video titles (`Video Title [00:00 - 13:00]`), leaving the student unable to tell which topic they were studying.
3. **Adaptive Standalone Notes + Auto-Upgrade from Fallback:**
   - *Decision:* Route notes through `LLMGateway`, honor `bypass_cache` on Regenerate, remove all hardcoded boilerplate from No-Key mode (making it an honest timestamped transcript outline), and track `generation_mode` (`'llm'` vs `'deterministic'`).
   - *Why:* Previously, a single transient `429` rate limit silently poisoned SQLite with fake Automata boilerplate (`"Aspect 1 (So) | Watch for empty strings"`) permanently. Tracking `generation_mode` ensures fallback outlines auto-upgrade to full AI notes once a key is available.
4. **Bottom-Up 2-Pass Exam Cram Sheet (Zero Chunk Deletion):**
   - *Decision:* Build the Last-Night Cram Sheet via 2-pass Map-Reduce (Per-Module cached fact distillation → Master A4-printable Exam Cram Sheet), supporting `Full Course`, `Single Video`, or `Single Module` scope, and **never** deleting `chunks` during synthesis.
   - *Why:* Feeding a 15-hour transcript into one prompt truncates Units 4–5 (the heaviest exam topics), and an earlier pruning block (`DELETE FROM chunks`) was silently wiping FTS5 search, Ask AI, PYQ matching, and quizzes.
5. **Local-First Simplicity + Real Hosted Security Readiness:**
   - *Decision:* Single-file SQLite (WAL + FTS5 + versioned non-destructive migrations with automatic pre-migration backups), zero Docker/Redis required locally (`python run.py`), free-tier BYOK keys in `.env` for `AUTH_MODE=local`, and real AES-256-GCM (`user_secrets`) + HS256 JWT + `owner_id` tenant isolation for `AUTH_MODE=supabase`.
   - *Why:* Keeps daily local usage zero-friction on an M2 MacBook Air while ensuring hosted multi-user deployment is actually secure rather than hollow scaffolding.
6. **Calm, High-Readability UI/UX Standard:**
   - *Decision:* Warm Paper Day Mode + Deep Graphite Dark Mode, single calm blue accent (**zero purple/violet/pink**), `16px` study prose, no sub-12px interactive micro-text, bounded video height (`min-height: 180px; max-height: 55vh`) so collapsing sidebars never crushes notes, and dual draggable splitters (Video/Notes horizontal + Center/Studio vertical) with `localStorage` persistence and double-click reset.
   - *Why:* Earlier builds suffered from unreadable white-on-white AI bubbles in Day Mode, purple color leaks, cramped `11px` text, bloated 2-row headers, and ballooning video players.

---

## 4. Current State of the Codebase (`Study-LMS-2-upgrade-v11`)

The `v11` upgrade implemented major backend, security, schema, and frontend improvements:
- **Backend & Schema:**
  - Migration `014_unify_lessons_and_notes_quality.sql` added (unifying `lessons` as canonical Layer-1 table and adding `generation_mode` to `notes`).
  - `backend/routers/auth.py` and `backend/services/user_secrets.py` added for hosted BYOK vault (`AUTH_MODE=supabase`).
  - `backend/infra/llm_gateway.py` upgraded (pooled `httpx.AsyncClient` + RPM pacing); `backend/infra/job_worker.py` upgraded for persistent background jobs + SSE streaming.
  - `backend/services/concept_partitioner.py`, `smart_prepare.py`, `notes.py`, `cram_sheet_engine.py`, `pyq_engine.py`, and `routers/{notes,pyq,qa,screenshots,sources,transcripts,flashcards,cram_sheet,courses}.py` updated for Phase 1–3 fixes.
  - Multi-stage `Dockerfile` updated; legacy `frontend/static/js/app.js` and `frontend/templates/index.html` removed; `tests/test_v11_master_upgrade.py` added.
- **Frontend (`frontend-app/`):**
  - Monolithic `Modals.tsx` split into `src/components/modals/{AddSourceModal,CramSheetModal,EditCourseModal,ExamModal,GoalModal,ModalShell,SettingsModal,SyllabusModal}.tsx`.
  - New `src/components/studio/{CitationChip,TimestampInsertBar}.tsx` added; `App.tsx`, `YouTubePlayer.tsx`, `MarkdownView.tsx`, `LeftSyllabusRail.tsx`, `RightStudioPanel.tsx`, and `tokens.css` updated and compiled into `frontend/static/dist/`.

---

## 5. What Is Still Left / Needs Verification & Polish

1. **End-to-End Runtime Verification on `v11`:**
   - Run the full `pytest` suite, `ruff check`, `mypy backend`, `cd frontend-app && npm run build`, and Playwright browser E2E checks (Day & Dark mode at `1280×800` and `1440×900`) against an isolated `/tmp/` DB to verify every `v11` change actually works cleanly at runtime.
2. **Real-World Quality Check (Notes, Topic Titles & Cram Sheet):**
   - Verify with real lecture/subtitle inputs that: (a) topic titles update cleanly across the left rail, breadcrumb, and header, (b) notes are genuinely readable, accurate, and free of boilerplate or leaked `chk_` IDs, and (c) the 2-pass Cram Sheet covers all modules cleanly without deleting chunks.
3. **Remaining Frontend Cleanup & Modularization:**
   - `frontend-app/src/components/RightStudioPanel.tsx` (~41 KB) and `App.tsx` (~56 KB) are still large; `src/components/studio/` only extracted `CitationChip` and `TimestampInsertBar` so far—check whether the individual studio tabs (`MyNotes`, `Quiz`, `Flashcards`, `AskAi`, `Pyq`) still need cleanup or UX polish.
   - Verify zero sub-12px micro-text, WCAG AA >= 4.5:1 contrast in both Day and Dark modes, smooth dual-splitter dragging (with iframe `pointer-events: none`), Focus Reader Mode (`F`), live SSE Background Jobs Pill, and Coursera bottom momentum bar.
4. **Repo Hygiene:**
   - `study-lms-2-upgrade-v11.patch` (810 KB) is sitting in the root directory—remove it before committing/finalizing so `.patch` artifacts are not tracked in git.

---

## 6. Non-Negotiable Safety & Workflow Rules for Any Coding Agent

1. **Strict File Exclusions:** NEVER read, print, modify, or commit `.env`, `.env.local`, anything in `.gitignore`, `node_modules/`, `.venv/`, `venv/`, `__pycache__/`, `data/`, `data-dev/`, `data-test/`, `../learn-app-live/`, `*.db`, `*.sqlite*`, or binary media/caches.
2. **Live Data Isolation:** Run all development against `data-dev/app.db` and all automated tests/Playwright runs against ephemeral temporary SQLite databases in `/tmp/`. **NEVER touch `data/app.db` or `../learn-app-live/`.**
3. **Non-Destructive Migrations:** Any schema change must be a numbered SQL migration in `backend/migrations/versions/` with automatic pre-migration backup.
4. **Zero Secrets in DB/Exports:** API keys must live strictly in `.env` (local mode) or AES-256-GCM encrypted `user_secrets` (hosted mode)—never in plaintext SQLite, logs, `llm_cache`, or Markdown/DB exports.
5. **Creative Ownership:** Nothing in the current implementation is sacred—if you spot a better UX pattern, cleaner abstraction, or hidden edge case while verifying `v11`, fix or improve it cleanly.