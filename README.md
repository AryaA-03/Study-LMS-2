# Learn LMS • Autonomous Personal LMS & Exam-Prep Web App

A lightweight, local-first personal LMS and exam-prep web application built for college students preparing for high-stakes exams. Designed for **macOS Apple Silicon (M-series, arm64)** with cross-platform Python compatibility, pure SQLite + FTS5 full-text search, and **zero video downloads** (streamed directly via YouTube IFrame Player API).

> 📖 **Comprehensive Documentation**: For full technical and non-technical details, system architecture, database ER diagrams, mathematical formulas, and directory breakdowns, see [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md).

---

## 🌟 Key Capabilities

### 1. Adaptive Deterministic Scheduling (CourseIt-Inspired)
- **Dual Pacing Strategies**:
  - **"Paced to Exam Date"**: Spreads study load evenly across available calendar days (`total_effective_minutes / study_days_available`) so lessons finish right before your 2-day exam revision buffer.
  - **"Fixed Daily Budget"**: Packs lessons greedily into a fixed daily study budget (Sprint mode).
- **Playback Speed Scaling**: Per-course playback speed (`1.0x`, `1.25x`, `1.5x`, `2.0x`) scaling effective study time (`effective_minutes = raw_minutes / playback_speed`).
- **Granular Lesson Inclusion & Quick Filters**: One-click toggles to include/skip exercises or example videos when study time is short.
- **Dynamic Multi-Day Splitting**: Lessons exceeding daily study budgets split cleanly into `[start_sec, end_sec]` segment allocations.
- **Behind Schedule Protection**: Instant **Compress** (drops lowest-priority deep-dives while protecting revision buffers) vs. **Extend Deadline**, complete with diff summaries and one-click **Undo**.

### 2. Captions-First Ingestion & Lazy Local Whisper (Apple Silicon Optimized)
- **Zero Video Downloads**: Streams videos directly through the official YouTube IFrame Player API; clickable `[MM:SS]` links seek the player instantly.
- **Deduplicated Subtitles**: Fetches `json3` subtitles via `yt-dlp` and applies rolling-caption VTT prefix deduplication to eliminate repeated phrases.
- **On-Demand Lazy Whisper Fallback**:
  - Automatically runs only when captions are absent.
  - On macOS Apple Silicon: runs **`mlx-whisper`** (`whisper-small-mlx`, 100% GPU Metal acceleration, zero PyTorch).
  - On Linux/Windows/CPU: falls back to **`faster-whisper`** (`int8` CPU).
  - Fetches only that lesson's audio slice into temp storage, transcribes, and deletes the audio immediately.

### 3. Multi-Source Notebooks & Citation-Grounded Q&A (NotebookLM-Inspired)
- **Multi-Source Unified Indexing**: Ingests YouTube video transcripts, textbook PDFs (pure Python `pypdf` with page tracking), and web articles (polite `trafilatura` with `robots.txt` compliance).
- **SQLite FTS5 BM25 Retrieval**: All content chunked into 300–600 token segments and indexed in `chunks` and `chunks_fts`.
- **Strict Citation Grounding**: Q&A engine verifies every claim against retrieved chunks with verbatim quotes and `[ref:chk_...]` or `[MM:SS]` timestamp citations. Rejects ungrounded claims when evidence is insufficient.

### 4. Citation Quizzes & Mastery Loop
- **Citation-Grounded MCQs**: Generates 3–10 question quizzes where every question strictly cites a `chunk_id` and verbatim chunk excerpt. Operates deterministically in No-Key mode or enriches with Gemini 2.5 Flash when an API key is configured.
- **Mastery Loop Progression**:
  - **Score &ge; 80%**: Marks the topic **Tested Out**, freeing it from the remaining schedule and dynamically reflowing completion dates.
  - **Score &lt; 60%**: Marks **Needs Review** and automatically generates targeted FSRS spaced repetition flashcards for missed concepts.
- **2-Minute Diagnostic Pre-Test**: Allows testing out of known topics on Day One, shrinking study schedules before studying begins.
- **Timed Mock Exam Simulator**: 15/30-minute exam simulator with countdown timer, question palette, and topic-level score breakdown.

### 5. FSRS Spaced Repetition Flashcards
- **Official FSRS v5 Algorithm**: Integrated directly via the `fsrs` Python package.
- **Dynamic Retention Scaling**: Automatically scales target retention from `0.90` up to `0.96` as the exam deadline approaches to ensure high review frequency during crunch time.
- **Interactive 3D Card Flipping**: Flip with `Space`, rate with keyboard shortcuts:
  - `1` : Again (`1m`)
  - `2` : Hard (`5m`)
  - `3` : Good (`10m`)
  - `4` : Easy (`7d+`)

### 6. Storage Guard & Portability
- **Media Disk Usage Meter**: Real-time breakdown of SQLite DB, transcripts, and screenshots.
- **One-Click Maintenance**: Media cache cleanup, SQLite `VACUUM`, and raw `.db` file downloads.
- **Full Course Bundle Export**: One-click download of the complete study state (lessons, schedule, notes, flashcards, quizzes) as a portable JSON bundle.

---

## 🚀 Quickstart

### Prerequisites
- macOS Apple Silicon (M1/M2/M3/M4) or Linux/Windows with Python 3.11–3.14
- Internet connection for initial dependency installation and YouTube streaming

### Single-Command Launch
```bash
python run.py
```
`python run.py` automatically:
1. Creates the virtual environment (`.venv`) if absent.
2. Installs pinned dependencies from `requirements.txt`.
3. Prepares bundled `ffmpeg` on `.venv/bin` and prepends to `PATH`.
4. Runs pending SQLite schema migrations with automated timestamped backups.
5. Launches the FastAPI server at `http://localhost:8000`.

Open your browser to `http://localhost:8000`.

---

## 🧪 Verified Test Anchors

All features and milestones have been validated against real course anchors:
1. **Full Playlist Test Anchor**: [Neso Academy Theory of Computation (114 videos)](https://youtube.com/playlist?list=PLBlnK6fEyqRgp46KUv4ZY69yXmpwKOIev)
2. **Single Marathon Video Test Anchor**: [DBMS 5.5-Hour Lecture with 11 Chapters](https://youtu.be/YRnjGeQbsHQ)

---

## Verification

Install the development dependencies with `python -m pip install -e '.[dev]'`.
Use Chromium from Playwright for the React browser checks.

```bash
ruff check backend tests
mypy backend
(cd frontend-app && npm ci && npm run build)
python -m playwright install chromium

test_root="$(mktemp -d /tmp/study-lms-check.XXXXXX)"
STUDY_LMS_SKIP_ENV_FILE=1 TMPDIR="$test_root" python -m pytest -m 'not e2e and not live' --basetemp "$test_root/backend"
STUDY_LMS_SKIP_ENV_FILE=1 TMPDIR="$test_root" python -m pytest -m e2e --basetemp "$test_root/browser"
STUDY_LMS_SKIP_ENV_FILE=1 TMPDIR="$test_root" python -m pytest -m live --basetemp "$test_root/live"
# Run all three groups together
STUDY_LMS_SKIP_ENV_FILE=1 TMPDIR="$test_root" python -m pytest --basetemp "$test_root/full"
```

The Playwright scenarios start the compiled React app and FastAPI on test-owned
loopback sockets with disposable databases. Video-player tests exercise the React
seek and playback controls against the YouTube IFrame API interface. The live
YouTube tests check metadata and caption ingestion separately.

#### YouTube import and caption recovery

Study 2 reads YouTube metadata through yt-dlp and captions through YouTube’s timed-text endpoint. The real throttling observed during verification came from timed-text HTTP 429 responses. The import and caption paths share a cooldown on disk. The job worker respects `Retry-After` across app restarts, and the interface shows when a retry is scheduled. Leave Study 2 running or reopen it after the cooldown for the job to resume. Repeated import links reuse the queued job or existing course source.

The controlled restart test imports 130 videos, including a 6h31m lecture. It simulates a 429 at metadata import and again during captions. It checks for zero early requests, one saved source, stable lesson IDs, one successful caption fetch per video, and matching caption and search-index counts. The Chromium regression starts the import through **New Study Goal** and verifies that it continues without a retry click. [Backend test](tests/test_transcription.py) · [Browser test](tests/test_study_desk_browser.py)

A separate real smoke test imported 202 videos as 208 lesson segments from Neso’s Digital Electronics playlist. Resubmitting the playlist reused the source, and one caption sample returned four chunks. Full caption acquisition for that public playlist and recovery from a live 429 were outside this smoke test. [Public playlist](https://www.youtube.com/playlist?list=PLBlnK6fEyqRjMH3mWf6kwqiTbT798eAOm)

Cold video caption requests are spaced at least five seconds apart. Metadata extraction uses yt-dlp’s request-spacing option. A 429 stops the current attempt so the persistent worker can wait. These intervals do not guarantee a particular YouTube throughput. [yt-dlp YouTube extractor guidance](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#common-youtube-errors) · [yt-dlp retry and sleep options](https://github.com/yt-dlp/yt-dlp#download-options)

The React rewrite retired these old browser contracts:

- The Pyodide code scratchpad and its Python presets.
- The public `window.learnLMS` inspection and rendering hooks. The app exposes course and schedule data through its UI and API.
- Automatic lesson advancement at video end, the theater toggle, and the global collapse-all-days button. React uses explicit continuation, a resizable video pane, and individual day toggles.
- HTML drag-and-drop scheduling and its inline DOM handlers. The rail offers **Skip to later day** and **Undo Change**. The reschedule API remains available.
- The rich-text personal notes toolbar, word counter, and auto-save. Personal notes use a Markdown editor with explicit **Save**.
- The exact-frame snapshot buttons in the old player and notes toolbar. **Capture Slide Keyframes** captures lecture slides, and the notes pane can attach them to personal notes.

To open a separate study desk for manual testing with an existing Python environment:

```bash
preview_dir="$(mktemp -d /tmp/study-lms-preview.XXXXXX)"
STUDY_LMS_SKIP_ENV_FILE=1 AUTH_MODE=local DATA_DIR="$preview_dir" \
  python -m uvicorn backend.main:app --host 127.0.0.1 --port 8011
```

Open [the isolated study desk](http://127.0.0.1:8011).

---

## AI providers

For on-device generation, run Study LMS on an Apple Intelligence-enabled Mac
with macOS 26 or later and the Swift command-line tools. Start the isolated
preview above with `ACTIVE_LLM_PROVIDER=apple`, or select **Apple Intelligence**
under **Settings → AI Provider** in your normal local session. Use **Test Connection**
to check that the on-device model responds. Ask a question in Notebook, open a
lesson's notes, or use **Exam Cram Sheet** after adding a transcript. Switch
providers in Settings to use your existing configured provider.

Notebook marks AI answers, abstentions, and transcript excerpts. Citation
buttons use the source lesson and start time stored in Study LMS. The quoted
words are checked against the transcript. Review the citation when the answer's
interpretation matters. Cram Sheets mark whether the content came from AI or
from source extraction. Lesson quizzes can use source-based practice when local
AI is selected.

Local progress, notes, and transcripts are stored in SQLite. Apple inference
runs on the Mac hosting Study LMS. A configured remote provider processes the
source excerpts needed for the requested generation.

### AI evaluation

The fixtures use a synthetic write-ahead logging lecture, a mixed Hindi and English
sensor calibration lesson, and a public algorithms lecture.
[MIT OpenCourseWare lecture](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/resources/lecture-1-algorithms-and-computation/)

| Case | Actual provider result |
| --- | --- |
| Which write-ahead logging record must be durable? | The initial free OpenRouter answer fell back to excerpts. The revised OpenRouter and Apple paths both answered “the log record” and cited the source lesson at 00:45. |
| Does a checkpoint delete the log? | Free OpenRouter answered no and cited the Hindi and English passage at 01:15. Apple displayed the transcript excerpt after its evidence check failed. |
| What replication quorum does the lecture require? | Free OpenRouter abstained with zero citation links. Apple displayed source excerpts. |
| “When is it flushed?” | The earlier Apple answer guessed what “it” meant. The app now asks for the item before calling a provider. The regression test also verifies that a question naming the changed data page still reaches the provider. |
| Standalone calibration notes | Both providers explained 29 − 4 = 25 and the unchanged slope. Apple's rerun retained the two-reference-reading step. It described the readings as confirming drift mitigation, while the source only says they detect drift. |
| Two-pass calibration Cram Sheet | Apple completed both passes and included the 29-to-25 example and the two-reading drift check. OpenRouter's second pass returned no usable response and the app displayed a labeled source-based sheet. |
| Public 45-minute lecture | Apple generated standalone notes in nine calls. Its first long Cram Sheet used both passes and preserved all 19 chunks. The output reached the late RAM-model material, but contained an incorrect logarithm claim and ended on an incomplete heading. With stricter timestamp checks and a shorter reduce prompt, the rerun displayed source excerpts. The revised fallback includes all 19 excerpts through 45:00. |
| Synthetic 19-chunk lecture | The earlier Apple sheet attached 73 seconds to 05:00. The verified-fact pipeline now checks each quoted fact against its source chunk and renders timestamps from the stored source. Apple returned no usable output on the rerun. The labeled fallback displayed every excerpt and placed the three expected facts at 00:00, 22:30, and 45:00. All 19 transcript rows and 19 index rows were preserved. |
| Notebook in Chromium | Apple did not return a verifiable synthesis for the page-table question. The labeled fallback opened Virtual Memory at 00:12 from its citation. |
| Calibration quiz | The deterministic quiz asked how many units above reference the sensor read. The correct answer was 4, with a source jump at 00:20. |
| Sensor offset flashcard | The deterministic card defined offset as raw reading minus reference reading, supported at 00:20. Repeating generation now returns the same card ID. |

The OpenRouter check used the configured `openrouter/free` route. The route
does not identify a stable underlying model for these checks. Controlled
provider tests cover rejected quotes, fabricated timestamp links, stalls,
unavailability, truncation, and recovery.

The Study Desk uses the source-jump interaction described by
[NotebookLM](https://blog.google/innovation-and-ai/products/notebooklm-new-features-availability/).
Definitions, examples, and comparisons in the lesson notes follow the
[GeeksforGeeks tutorial structure](https://www.geeksforgeeks.org/dsa/tabulation-vs-memoization/).

#### Gemini and OpenRouter matched fixtures

The short fixture teaches sensor offset with a Hindi and English drift check.
The 19-chunk fixture covers valve angle, a pressure hold, and filter inspection.

| Feature | Result |
| --- | --- |
| Gemini connection | The app's model-list request returned HTTP 200. The check now identifies itself as metadata. The initial check ended at metadata until the project owner confirmed the Free tier. |
| OpenRouter short notes | The free router returned provider-generated notes with a worked 29 − 4 = 25 example at 00:20, the two-reading drift check at 01:05, and the offset definition at 01:30. The notes also generalized from the fixture's above-reference reading to a possible below-reference reading. |
| OpenRouter long notes | One attempt timed out and returned a transcript outline. The bounded rerun produced notes with all three seeded values at their source times: 17 degrees at 00:00, 73 seconds at 22:30, and 31 micrometres at 45:00. |
| OpenRouter Cram Sheets | The short and long cases returned labeled source-based sheets. The free route timed out or ended with the provider's output-length status. An experimental low-reasoning request reached long-course reduction, which also timed out. The experiment was removed. |
| Notebook | OpenRouter answered 25 and cited the sensor lesson at 00:20. It abstained with no citations on the unsupported drift-rate rerun. The app asked what “it” meant without calling a provider. |
| Quiz and flashcards | OpenRouter generated a one-question quiz after the single-answer fix. Its answer was 25 and its source was the 00:20 excerpt. The deterministic flashcards included the exact offset definition at 01:30. |
| Course outline | The provider returned an output-length status. Fallback created Inlet Valve, Pressure Hold, and Filter Mesh in the expected order under three distinct modules and retained the three lesson IDs. The course retained all 19 transcript chunks and all 19 indexed rows. |

The outline organizes lessons under named modules and uses topic names that
describe the lesson's content. The notes pair definitions with actual worked
examples and put practice alongside instruction.
[GeeksforGeeks Placement 360](https://www.geeksforgeeks.org/courses/placement-360-cip-complete-tech-interview) ·
[Princeton Algorithms on Coursera](https://www.coursera.org/learn/algorithms-part1) ·
[Khan Academy Algorithms](https://www.khanacademy.org/algorithms)

#### Gemini Free tier follow-up

The owner confirmed the existing Gemini project was on the Free tier. The app
listed both models. The test used standard text generation with synthetic
sources and no search grounding, tools, or cross-provider fallback.
[Google's Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite)

| Case | Gemini 3.1 Flash-Lite result |
| --- | --- |
| Short and 19-chunk notes | Both were provider-generated. The short notes showed 29 − 4 = 25 at 00:20 and linked the definition to 01:30. The long notes included 17 degrees at 00:00, 73 seconds at 22:30, and 31 micrometres at 45:00. |
| Short and long Cram Sheets | Both completed two real provider passes. The revised short sheet included 29 → 25 at 00:20 and two reference readings at 01:05. The long sheet included all three seeded facts at their exact source times. The long course retained 19 transcript rows and 19 index rows. |
| Notebook | The real answer was 25 with a citation to the sensor lesson at 00:20. Gemini abstained on the missing drift rate. The app asked for clarification on “When is it verified?” before calling a provider. |
| Quiz and flashcards | Gemini's multiple-choice answer was “The slope remains unchanged,” grounded at 01:05. The deterministic flashcard traced the offset definition to 01:30. |
| Outline | The initial Gemini run collapsed three existing chapter labels into one module. The fix preserved the three named modules and retained the provider's descriptive lesson titles. The live rerun preserved all three lesson IDs and the 0–900, 900–1800, and 1800–2760 second lesson boundaries. It retained 19 transcript and 19 index rows. |

Gemini 3.8 Flash abstained correctly on the unsupported question. Its other
generation requests encountered HTTP 503 or the evaluation's 35-second request
deadline, so those paths used source-based or deterministic fallback. Gemini
3.1 Flash-Lite was the only tested hosted model to complete the two-pass Cram
Sheet on both matched cases. The existing OpenRouter free route produced usable
notes, grounded Notebook answers, and a grounded quiz on these fixtures.

#### Dec 9 public excerpt verification

- **Neso Cram Sheet.** The confirmed Free Gemini 3.1 Flash-Lite route returned HTTP 200 for fact selection and ordering. An independent comparison found all four displayed facts verbatim in the single public caption excerpt at 02:18. This covers the scoped excerpt, with full-playlist AI synthesis outside this check.
- **DBMS Study Notes.** The verbatim-copy response previously failed because all four proposed quotes differed from the captions. The cue-selection follow-up used the same public excerpts at 03:23 and 05:09. Gemini 3.1 Flash-Lite selected nine valid cues, totaling 392 words. The app rendered all nine from their original passages and retained the lecturer’s course-specific qualification about tables. Chromium checked the saved note in Topic and Full Notes. Both issued a 05:09 seek to the correct lesson using a controlled player. These are AI-selected caption excerpts with some speech fragments. The check covers these two excerpts.
- **Earlier Cram attempt.** A local HTTP reproduction showed how the previous test harness could lose the response by reusing a connection across closed event loops. Keeping both steps on one event loop resolved that test failure. The controlled tests independently reject a quote attached to the wrong passage and an ordering response with duplicate fact IDs. See [AI evidence tests](tests/test_ai_evidence_modes.py) and [Study Desk browser tests](tests/test_study_desk_browser.py).

## Keyless Mac demo

Use the existing Python environment with the backend dependencies from
[Verification](#verification) and a built React frontend. A clean checkout can
use the checked-in frontend bundle. The demo launcher performs no install or build.

```sh
DEMO_PYTHON=/absolute/path/to/python sh scripts/launch-demo.sh 8014
```

Open [the loopback demo](http://127.0.0.1:8014/). It starts the regular app with
two made-up lessons, source-linked Notes, deterministic Notebook and quiz
practice, and a silent local media timeline to try seeking. The demo blocks
external imports, provider calls, and configuration writes. It uses a fresh
temporary home, SQLite database, and files, with no inherited credentials.
Stop it with Ctrl-C to discard the demo data. Use only made-up inputs.

[Release checklist and publication gates](RELEASE-CHECKLIST.md)
