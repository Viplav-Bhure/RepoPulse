# RepoPulse - Progress

> **Living status file.** The AI builder updates this file **after every task and at the end of every session**. It is the one file the AI edits on its own. `PRD.md`, `Architecture.md`, `Phases.md`, and `AGENTS.md` stay stable.

| | |
| --- | --- |
| **Last updated** | 2026-11-29 |
| **Updated by** | AI builder (S4 discovery fix round) |
| **Placement** | Repository root, next to `AGENTS.md` |

---

## 1. Snapshot

| | |
| --- | --- |
| **Overall status** | Phase 2 in progress (S5 planning next) |
| **Current phase** | Phase 2 - Analysis Core |
| **Next task** | S5 planning (PLAN ONLY) |
| **Blocked?** | No |
| **Last human approval** | 2026-11-29, S4 decision P43 |

---

## 2. Phase Tracker

**Status values:** `Not started` / `In progress` / `Blocked` / `Awaiting approval` / `Done`.
A phase is `Done` only after the human approves its exit criteria (see `AGENTS.md` section 3.2).

| Phase | Name | Status | Started | Finished | Tag |
| --- | --- | --- | --- | --- | --- |
| 0 | Foundations (includes **Gate G0**: ML feasibility) | Done | 2026-10-10 | 2026-10-18 | - |
| 1 | Identity and Repositories | Done | 2026-10-19 | 2026-11-07 | `v0.1` |
| 2 | Analysis Core | In progress | 2026-11-07 | - | `v0.2` |
| 3 | Repository Context | Not started | - | - | `v0.3` |
| 4 | ML | Not started | - | - | `v0.4` |
| 5 | AI Explanation | Not started | - | - | `v0.5` |
| 6 | Frontend | Not started | - | - | `v0.6` |
| 7 | Hardening and Release | Not started | - | - | `v1.0` |

**Gate G0** (end of Phase 0): `Passed`. Phase 2 metric work and all of Phase 4 must not start until the human approves the gate.

---

## 3. Current Task

| | |
| --- | --- |
| **Task ID** | S5 planning |
| **Title** | Metrics and G0 extractor integration |
| **Status** | Planning (PLAN ONLY) |
| **Plan** | Prepare the S5 plan for tasks 2.18-2.20 only; do not implement before plan review. |
| **Notes / problems** | S4 tasks 2.12-2.14 are implemented and awaiting human commit. S4 completion requires a handoff message to a new chat. S3c commit status correction is recorded in section 4. |

### Phase 2 approved stage map

| Stage | Scope |
|---|---|
| S1 | Parser, Tree-sitter dependencies, and Watch 6 large-file smoke test (2.15-2.17) |
| S2 | Data model, migration 0003, state machine, and startup reconciliation (2.1, 2.2, 2.5) |
| S3a | GitHub ID precheck, hardened clone, and limits (2.7-2.9) |
| S3b | Temp directory lifecycle, orphan sweep, and safe reads (2.10-2.11) |
| S3c | Docker verification and tmpfs sizing (after S3 implementation; not part of 2.7-2.9) |
| S4 | Discovery and source/test classification (2.12-2.14) |
| S5 | Metrics and G0 extractor integration (2.18-2.20) |
| S6 | Static rules and duplicate detection (2.21-2.24) |
| S7 | Security checks (2.25-2.28) |
| S8 | Pipeline, background run, deadline, API, retention, and logging (2.3, 2.4, 2.6, 2.29-2.33) |
| S9 | Exit run on a real small repository and close-out |

Each stage starts in a new agent chat with PLAN ONLY; review the plan before implementation. S3c container validation is complete as UID 10001. S4 completion requires a handoff message to a new chat. S5 must preserve all 29 ML tests, the ML final-set output, and JM1 hash byte-identically.

---

## 4. Completed Tasks

Record each finished task by **ID only** (the task text lives in `Phases.md`; do not copy it here).

| Task ID | Date | PR / commit | Tests run and result | Notes |
|---|---|---|---|---|
| 2.12 | 2026-11-28 | awaiting human commit | Focused discovery tests with `--noconftest`: 18 passed, 7 skipped; Ruff check and format check passed; `git diff --check` passed. | Discovery warnings apply only to directories and supported-extension candidates; entry/depth boundaries match `scan_tree` on non-excluded trees. |
| 2.13 | 2026-11-28 | awaiting human commit | Focused discovery tests with `--noconftest`: 18 passed, 7 skipped; Ruff check and format check passed; `git diff --check` passed. | Language mapping matches clone-supported extensions; P43 unsupported-file handling verified. |
| 2.14 | 2026-11-28 | awaiting human commit | Focused discovery tests with `--noconftest`: 18 passed, 7 skipped; Ruff check and format check passed; `git diff --check` passed. | Source/test classification verified. |
| S3c correction | 2026-11-28 | `70651131965d63c06a037afaa4c4ee9ec01254f9` | No new tests run; the human-verified S3c result remains recorded below. | Correcting note: read-only git log confirms S3c is committed; the earlier awaiting-human-commit status is stale. |
| 2.7 | 2026-11-09 | `218b199` | Focused S3a tests: 103 passed, 1 skipped; malformed `private` values rejected. | GitHub repository-ID precheck and public/size validation. |
| 2.8 | 2026-11-09 | `218b199` | Focused S3a tests: 103 passed, 1 skipped; local full-history clone, commit SHA, symlink-entry checkout, and exit-code mapping verified. | Hardened subprocess clone; no network or repository code executed. |
| 2.9 | 2026-11-09 | `218b199` | Focused S3a tests: 103 passed, 1 skipped; tolerant monitor, strict scan, process cleanup on scan exception, and post-clone total-size cap verified. | Uses the P16 size bases and exact too-large message. |
| 2.10 | 2026-11-09 | `3402a6a7fda3069595279150763c950f7881b0b1` | Agent focused workspace/clone tests: 71 passed, 8 skipped (`--noconftest`). Human-verified full backend suite against throwaway PostgreSQL 17 (`REQUIRE_TEST_DATABASE=1`): 344 passed, 8 skipped; every skip was a Windows-only case (symlink creation refused, POSIX owner/mode, junction split, Linux-only case-distinct/FIFO/race-resistant reads). Human-verified ML tests: 29 passed; JM1 hash unchanged. Human-verified real Compose startup as UID 10001: `/tmp/repopulse-clones` created `drwx------` owner `app`, sweep logged `removed_count=0 failure_count=0 skipped_count=0`, `/health` returned `ok`, no traceback. | Cleanup, orphan sweep, and workspace lifecycle verified. |
| 2.11 | 2026-11-09 | `3402a6a7fda3069595279150763c950f7881b0b1` | Agent focused workspace/clone tests: 71 passed, 8 skipped (`--noconftest`). Human-verified full backend suite against throwaway PostgreSQL 17 (`REQUIRE_TEST_DATABASE=1`): 344 passed, 8 skipped; every skip was a Windows-only case (symlink creation refused, POSIX owner/mode, junction split, Linux-only case-distinct/FIFO/race-resistant reads). `test_config.py` and `test_health.py` passed in that run. Human-verified ML tests: 29 passed; JM1 hash unchanged. Human-verified real Compose startup as UID 10001: `/tmp/repopulse-clones` created `drwx------` owner `app`, sweep logged `removed_count=0 failure_count=0 skipped_count=0`, `/health` returned `ok`, no traceback. | Safe reads, decoding, settings, and lifespan sweep verified. |
| S3c | 2026-11-11 | awaiting human commit | Human ran the script inside the backend image as UID 10001 with Compose tmpfs; exit code 0, 23 checks, 0 failures. Python 3.12.16; Git 2.39.5; tmpfs 256 MiB (`size=262144k,uid=10001,gid=10001,mode=700`); temp root owner 10001, mode 0700. classroom-tracker (235 KB): clone 1.77 s, total 509,521 bytes, ratio 2.12, 35 entries, checkout 275,442 bytes, 5/5 supported files readable, st_nlink 1, peak 577,536 bytes. pallets/flask (12,227 KB): clone 3.38 s, total 15,185,753 bytes, ratio 1.21, 375 entries, checkout 1,787,493 bytes, 83/83 supported files readable, st_nlink 1, peak 16,097,280 bytes. Both cleanups restored tmpfs usage to 0 bytes. Tree kill raised CloneTimedOutError at 0.3 s and left no Git processes. Symlink-safe cleanup preserved the outside marker; unsafe reads returned unsafe_path for symlink/hardlink and not_regular for FIFO; A.py and a.py both read; sweep removed 8001, kept active 8003, skipped symlink/file/odd name, and preserved outside marker. Reconcile and sweep logs appeared; no traceback. | S3 container verification complete. P13 measured total/GitHub-size ratios of 1.21-2.12; the higher ratio was for the tiny repository due to fixed .git overhead. The 2x clone cap held for these typical source repositories. Near-limit repositories with large working trees can exceed the 2x cap and be rejected as too large; revisit in S9 with the real exit run. P31 capacity confirmed for two concurrent runs at 100 MB each. S3c bindings satisfied: POSIX rmtree symlink safety, UID 10001, and st_nlink 1. |
| L1 | 2026-11-08 | `a77815d` | Focused logging tests: 20 passed; full backend pytest without a database: 198 passed, 56 skipped because `TEST_DATABASE_URL` was unset; `pytest ml\tests`: 29 passed; Ruff check and format check passed; `git diff --check` and LF/ASCII checks passed. | Out-of-phase fix before S3: preserve/redact Uvicorn access arguments; configure app INFO console logging and sanitized extra fields. |
| 2.1 | 2026-11-08 | `75012dc` | Full backend pytest with required PostgreSQL: 248 passed, 0 skipped; model/migration parity and downgrade/upgrade round trip passed. | Added analysis_runs, files, findings, cascades, constraints, and indexes in migration 0003_analysis. |
| 2.2 | 2026-11-08 | `75012dc` | Full backend pytest with required PostgreSQL: 248 passed, 0 skipped; lifecycle transition and stage-order tests passed. | Single-source state constants; status transitions use conditional updates; stage updates allow repeats and forward skips. |
| 2.5 | 2026-11-08 | `75012dc` | Full backend pytest with required PostgreSQL: 248 passed, 0 skipped; real-lifespan reconciliation test passed. | Lifespan fails startup on reconciliation errors; Compose migration service gates backend startup. |
| 2.15 | 2026-11-07 | `fa8c7a5` | Full backend pytest: 188 passed, 49 PostgreSQL tests skipped because `TEST_DATABASE_URL` was not configured; Linux CPython 3.12 manylinux dry run found wheels for all four pins. | Tree-sitter 0.25.2 uses a new Parser and Language per call; Q5 per-parse deadline support was dropped by the human, so parsing uses plain bytes only. Watch 6: 10 runs per grammar at 1,048,554-1,048,575 bytes; 439,726-638,261 nodes per run; zero errors; 16.640-19.553 seconds per grammar. |
| 2.16 | 2026-11-07 | `fa8c7a5` | Full backend pytest: 188 passed. `pytest ml\tests`: 29 passed. | Iterative TreeCursor traversal; grammar node and field names verified against installed Language metadata. Q5 per-parse deadline support was dropped by the human. |
| 2.17 | 2026-11-07 | `fa8c7a5` | Error cutoff, invalid UTF-8, and empty-file cases passed in parser tests; 3,000-level nesting and 100 malformed declarations passed their isolated tests. | G0 records parse-error files and ERROR/MISSING node counts but gives no usability cutoff; use <=1 combined ERROR/MISSING node as usable and >=2 as unusable. Q5 per-parse deadline support was dropped by the human. |
| 1.14 | 2026-10-23 | `deb9d96`; committed and CI-green | Manual browser/API verification completed: Compose build succeeded; services healthy; frontend and docs 200; health 200; unauthenticated auth and repository routes 401; callback without parameters 400; OAuth login and callback redirect succeeded after local OAuth App configuration correction; authenticated `/auth/me` and `/repositories` returned 200; logout 204 twice and post-logout routes 401; CORS allow/deny checks passed; log scan found no credential patterns | Backend/API verification only; frontend remains a placeholder. Archived/empty repository behavior was not separately observed in the real browser flow; automated tests cover those states. No secrets, tokens, cookies, or authorization-code values were printed or added to files. |
| 1.13 | 2026-10-23 | `2be3658`; committed and CI-green | Contract-only change; no new focused tests; full backend pytest: 147 passed, 46 skipped because `TEST_DATABASE_URL` was unavailable; Ruff check and format check passed; `git diff --check` passed | Implemented and locally verified. |
| 1.12 | 2026-10-23 | `229e5e7`; committed and CI-green | Focused authorization tests: 5 skipped because `TEST_DATABASE_URL` was unavailable; full backend pytest: 147 passed, 46 skipped; Ruff check and format check passed; `git diff --check` passed | Implemented, committed as 229e5e7, and CI-green. |
| 1.11 | 2026-10-22 | `59c4529`; committed and CI-green | Focused repository-listing tests: 17 passed; full backend pytest: 188 passed (0 skipped); Ruff check and format check passed; `git diff --check` passed | Implemented and locally verified with PostgreSQL; committed as 59c4529 and CI-green. |
| 1.10 | 2026-10-22 | `2823d2f`; committed and CI-green | Focused repository-sync tests: 13 passed; focused callback-sync tests: 6 passed; full backend pytest: 171 passed (0 skipped); Ruff check and format check passed; `git diff --check` passed | Implemented and locally verified with PostgreSQL; committed as 2823d2f and CI-green. The refresh action is provided by the internal `refresh_repositories()` service boundary for the current phase; task 1.10 does not require an HTTP refresh route. |
| 1.9 | 2026-10-22 | `5b4c87a`; committed and CI-green | Ownership filter tests: 10 passed; backend pytest: 140 passed, 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally; Ruff check and format check passed; `git diff --check` passed | Implemented, committed as 5b4c87a, and CI-green. |
| 1.8 | 2026-10-22 | `b429656`; committed and CI-green | GitHub-client tests: 54 passed; OAuth tests: 32 passed; backend pytest: 130 passed, 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally; Ruff check and format check passed; `git diff --check` passed | Implemented, committed as b429656, and CI-green. |
| 1.7 | 2026-10-22 | `52172d0`; committed and CI-green | Focused logging tests: 14 passed; backend pytest: 76 passed, 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally; Ruff check and format check passed; `git diff --check` passed | Implemented, committed as 52172d0, and CI-green. |
| 1.6 | 2026-10-19 | `daea51f`, follow-up fix `3cb8ee4`; committed and CI-green | Local backend pytest: 60 passed, 12 PostgreSQL tests skipped; CI passed all backend tests, including PostgreSQL-backed CSRF/logout tests | Implemented, fixed repeated logout with an empty session cookie, and CI-verified. Local PostgreSQL tests were skipped because Docker and `TEST_DATABASE_URL` were unavailable. |
| 1.5 | 2026-10-19 | `4940595`; committed and CI-green | Local focused auth-route pytest: 11 passed, 9 skipped; Ruff check and format check passed; backend pytest: 59 passed, 9 skipped; CI passed, including PostgreSQL-backed tests | Implemented and locally verified. Local PostgreSQL tests were skipped because `TEST_DATABASE_URL` was unavailable; CI verified the PostgreSQL-backed tests. Host-only cookie with no Domain is approved. |
| 1.4 | 2026-10-19 | `f1f0321`; committed and CI-green | Focused auth-route pytest: 12 passed; Ruff check and format check passed; backend pytest: 60 passed; `git diff --check` passed | Implemented and verified; `.env` excluded/restored for tests. The local OAuth App was created later for manual verification. |
| 1.3 | 2026-10-19 | `08aef33`; committed and CI-green | Ruff check and format check passed; focused OAuth pytest: 32 passed; backend pytest: 48 passed | Implemented and verified; no real credentials or network used. |
| 1.1 | 2026-10-19 | `f4b78dc`; CI-green | Ruff check and format check passed; backend pytest: 16 passed; human verified Compose migration upgrade and `alembic current` reports `0002_identity (head)`; all four CI jobs passed | Committed and CI-green. |
| 0.1 | 2026-10-10 | awaiting human commit | None required (infrastructure only) | Done; `.gitignore`, `.env.example`, `README.md`, `frontend/`, `backend/`, `ml/` `.gitkeep` files created. Ignore rules verified with `git check-ignore`. |
| 0.2 | 2026-10-10 | awaiting human commit | `GET /health` -> `{"status":"ok"}` verified via `Invoke-WebRequest` (200 OK) | `backend/requirements.txt`, `backend/app/__init__.py`, `backend/app/main.py`, `backend/app/config.py`, `backend/.env` created. `.env.example` SESSION_SECRET_KEY -> SESSION_SECRET corrected. `.venv` created with `py -3.12`. |
| 0.3 | 2026-10-11 | awaiting human commit | ruff check (0 errors), ruff format (0 changes), pytest -v (2 passed, 0 warnings: test_health.py smoke test 200 OK + test_config.py missing required env var fail-fast ValidationError) | Done; created `backend/requirements-dev.txt` (pytest==9.1.1, ruff==0.17.0, httpx2==2.13.1), `backend/pyproject.toml`, `backend/tests/conftest.py`, `backend/tests/test_health.py`, `backend/tests/test_config.py`. Decision: replaced httpx with httpx2==2.13.1 to eliminate StarletteDeprecationWarning from starlette.testclient. Correcting note: tasks 0.1 and 0.2 are committed (0.1 = dab2b9b, 0.2 = de48014); .env lives at repo root, not backend/.env. |
| 0.4 | 2026-10-12 | awaiting human commit | Frontend landing page returned HTTP 200; direct dependency pins match package-lock.json; Recharts 3.10.1 installed. No lint/build/tests run (task 0.5). | Done; created the frontend skeleton, shadcn configuration, `frontend/lib/api.ts`, and local frontend env file. Removed generated button component and frontend AGENTS.md. Correcting note: 0.3 committed as b0bf50d. |
| 0.5 | 2026-10-13 | awaiting human commit | `npm run lint`, `npm run type-check`, and `npm run build` with and without `.env.local` all passed (exit 0). | Done; added `type-check`: `tsc --noEmit`. Correcting note: 0.4 committed as 6c8eba6. |
| 0.6 | 2026-10-13 | awaiting human commit | `ruff check .` passed; `ruff format --check .` passed; `pytest -v` passed (2 passed); Alembic upgrade/current verified on PostgreSQL 17.11; engine import checked out 0 connections. | Done; added SQLAlchemy, Alembic, psycopg 3, required `DATABASE_URL`, and an empty baseline migration. PostgreSQL 17 (development); production host to match. Correcting note: 0.5 committed as e583809. |
| 0.7 | 2026-10-13 | awaiting human commit | Compose build passed; all services healthy; frontend and `/health` returned 200; Alembic current is `0001_baseline (head)`; hostname `postgres`; backend UID 10001; Git 2.39.5; image app trees clean; containers removed and volume retained. | Done; corrected frontend builder permissions. Correcting note: 0.6 committed as 27b107b. |
| 0.8 | 2026-10-13 | f1a366b, 6aca054 | GitHub Actions: backend, frontend, migrations, and Docker jobs all passed | Workflow added; first CI run failed at frontend type-check (LayoutProps missing on fresh checkout); fixed by running Next typegen in the type-check script. Correcting note: 0.7 committed as a6edb6f. Alembic job approved. CI verified green on 6aca054. |
| 0.9 | 2026-10-14 | awaiting human commit | `backend\.venv\Scripts\python.exe ml\jm1_facts.py`; Ruff check and format check passed | Done; provenance, checksum, and Kaggle-reported unknown license status recorded in `ml/README.md`. |
| 0.9.1 | 2026-10-14 | awaiting human commit | Candidate predictor and target columns recorded; `id` excluded | Done; `ml/jm1_facts.py` and `ml/README.md` are evidence. |
| 0.9.2 | 2026-10-14 | awaiting human commit | Facts report matched documented row, label, duplicate, conflict, and checksum values | Done; `ml/jm1_facts.py` and `ml/README.md` are evidence. |
| 0.9.3 | 2026-10-14 | awaiting human commit | Facts report identified five `?` rows and all five affected metric columns | Done; record dropping these rows before training, without coercion or imputation. |
| 0.9.3a | 2026-10-14 | awaiting human commit | `--anomaly-evidence` reported the id=1 and zero-operator evidence | Decisions A and B recorded in `ml/README.md`; evidence in `ml/jm1_facts.py`. |
| 0.9.3b | 2026-10-14 | awaiting human commit | `--final-set` reported 7,837 rows, 6,184 non-defective, 1,653 defective (21.09%) | Preprocessing order and final-set funnel recorded in `ml/README.md`; evidence in `ml/jm1_facts.py`. |
| 0.9.4 | 2026-10-17 | b670a63 | Compatibility matrix recorded; no automated tests (G0 decision record) | Final use/drop classifications recorded in 0.9.10. Correcting note: matrix committed as b670a63. |
| 0.9.5 | 2026-10-17 | awaiting human commit | Prediction-unit decision recorded; no automated tests (G0 decision record) | Decision recorded in `ml/README.md`. |
| 0.9.6 | 2026-10-17 | awaiting human commit | Metric-method decision recorded; no automated tests (G0 decision record) | Decision recorded in `ml/README.md`; prototype dependency plan is under 0.9.9. |
| 0.9.7 | 2026-10-17 | awaiting human commit | Compatibility rule recorded; no automated tests (G0 decision record) | Evidence in `ml/README.md` and `ml/jm1_facts.py`. |
| 0.9.8 | 2026-10-17 | awaiting human commit | `pytest ml\tests`: 29 passed, including 13 G0 fixtures and the schema contract test. | Evidence: `ml/README.md`, fixtures, and extractor scripts. Awaiting human commit. |
| 0.9.9 | 2026-10-17 | awaiting human commit | Five-set per-language aggregates recorded; three full runs had identical stdout; median-ratio command output recorded. | Evidence: `ml/README.md` and range-check scripts. Correcting note: Stage 3b was committed as e401f11. Awaiting human commit for final G0 decision/report changes. |
| 0.9.10 | 2026-10-17 | awaiting human commit | Schema contract covered by `pytest ml\tests`: 29 passed. | Evidence: `ml/README.md`, `backend/app/ml/artifacts/feature_schema.json`, fixtures, and extractor scripts. Awaiting human commit. |
| 0.9.11 | 2026-10-17 | awaiting human commit | G0 report completed; median ratios computed from the aggregate table values. | Evidence: `ml/README.md`, fixtures, scripts, and draft schema. Awaiting human commit. |

---

## 5. What the Human Must Provide

### 5.1 Setup checklist (before or during Phase 0)

| Item | Needed by | Done? |
| --- | --- | --- |
| GitHub repository created for the monorepo | Phase 0 (task 0.1) | [x] https://github.com/Viplav-Bhure/RepoPulse |
| Docker and Docker Compose installed and working | Phase 0 (task 0.7) | [x] Docker 29.8.2, Compose v5.5.1 |
| Python and Node.js toolchains installed | Phase 0 (tasks 0.2-0.5) | [x] Python 3.12 (via py launcher) + 3.13.14, Node.js 24.21.0 |
| `git` available locally | Phase 0 | [x] git 2.49.0.windows.1 |
| JM1 dataset file `jm1.csv` available (from the supplied `NASA_dataset.zip`); SHA-256 `1ec66eb3568ae8bb4e2709cf0bd28b11db41c7c0ae771325c0952997e35e4dff` | Phase 0 (Gate G0, task 0.9) | [x] |
| GitHub OAuth App registered for local development | Phase 1 manual verification | [x] Local OAuth App created and OAuth login/callback verified. |
| OpenAI API key | Phase 5 | [ ] |
| A domain you own, with DNS access, and hosts that allow custom domains | Start of Phase 6 (latest Phase 7) | [ ] |

### 5.2 Decisions due (remaining items are **Open**)

The full schedule is in `Phases.md` section 3. The AI must **ask** for each decision before work that depends on it.

| Decision | Due | Status | Human's answer |
| --- | --- | --- | --- |
| Task 1.2 | Phase 1 | Done (human) | Local OAuth App registered and verified in task 1.14; callback is `http://localhost:8000/auth/github/callback`, no scope, and client ID/secret are in `.env` only. |
| Final JM1 feature subset | End of Phase 0 (G0) | Decided | Use `loc`, `v(g)`, `uniq_Op`, `uniq_Opnd`, `total_Op`, `total_Opnd`, `n`, `v`, `l`, `d`, `i`, `b`. Drop `ev(g)`, `iv(g)`, and `branchCount` as not verifiable/language-neutral; drop `e` and `t` by the median range rule; drop the four line-class fields for simplicity because individual definitions are unverified, aggregate fit is about 80%, and they are style-dependent. Recorded in `ml/README.md` 0.9.10. |
| Exact metrics library, if any | End of Phase 0 (G0) | Decided | No metrics library in production. RepoPulse owns one Tree-sitter extractor for Python, JavaScript, and TypeScript. Radon, Lizard, and typhonjs-escomplex are G0 cross-checks only; revisit only if the 0.9.9 prototype cannot meet the compatibility rule (0.9.7). |
| Rules for anomalous JM1 rows (`id=1`, `lOCode` > `loc`, `total_Op` = 0) | End of Phase 0 (G0) | Decided | Drop `id=1` (the only row with `lOCode` > `loc`) and all 1,332 rows with `total_Op` = 0 and `loc` >= 1. Order: drop the five `?` rows, drop `id=1`, drop the group, remove conflicting-label metric vectors and deduplicate, then split. |
| Prediction-unit rules (what counts as a function/method; qualifying top-level code) | End of Phase 0 (G0) | Decided | Same rules for all three languages: outermost function-like nodes with block/statement bodies are units; nested functions, closures, and callbacks belong to the outer unit; qualifying module-level code follows the recorded 0.9.8 rule. Full rules and fixture cases are in `ml/README.md`. |
| **Python runtime and Docker base image** | Phase 0 (task 0.2) | **Decided** | Python 3.12; Docker base image `python:3.12-slim-bookworm`; local `.venv` created with `py -3.12`. Wheels verified 2026-10-10. Recorded in Architecture decision log. |
| PostgreSQL driver and major version | Task 0.6 | Decided | psycopg[binary] (psycopg 3); SQLAlchemy URL scheme `postgresql+psycopg://`; PostgreSQL 17 (development), production host to match. |
| GitHub API access after login | Start of Phase 1 | Decided | OAuth callback repository sync uses the transient OAuth access token only in memory; later refresh operations use `GITHUB_PUBLIC_API_TOKEN`; OAuth tokens are never persisted. |
| Test-file handling in summaries and ML | Phase 2 / Phase 4 | Decided (human, 2026-11-07) | Store files.file_kind as source or test; list endpoints default to source and include tests when include_tests=true; secrets in test files are LOW. |
| Failed-run retention | Phase 2 | Decided (human, 2026-11-07) | Keep only the most recent failed run per repository. |
| Phase 2 approved decisions P1-P9 | Phase 2 | Decided (human, 2026-11-07) | P1 file complexity is the maximum function complexity. P2 settings: MAX_SOURCE_FILE_SIZE_BYTES=1048576 and MAX_CONCURRENT_ANALYSES=2; TEMP_CLONE_DIR is optional, defaults to <system temp>/repopulse-clones, and the app creates it mode 0700. Fixed limits: depth 64, 100000 entries; minified if name matches *.min.* or size is >5120 bytes with average line length (excluding terminators) >300. P3 no pre-clone file-count query; enforce size precheck and post-clone file/entry limits. P4 run directory run-<int>; repository name matches ^[A-Za-z0-9._-]{1,100}$ and is not . or ..; precheck by repository-ID endpoint, requiring ID == stored github_repo_id and a public repository; clone URL from validated full_name; mismatch/private/404 gives "Unable to retrieve repository." P5 warnings are JSONB [{stage,code,message}] default []; parse warnings capped at 50 plus total count; error codes repo_too_large, repo_unavailable, analysis_failed, no_supported_files, timed_out, interrupted; timeout message "Analysis timed out."; interrupted message "Analysis was interrupted. Please run it again."; cleanup failure adds cleanup_failed warning and log without changing run status; no supported files fails with no_supported_files and "Repository analysis failed.", with the unsupported-files message as a warning; findings retain nullable masked excerpt but API never returns it. P6 pagination default 50/max 100 with offset, ordered by path; files endpoint uses latest completed run and returns an empty page if none; GET /analysis with no run returns 200 status none; errors are 409 analysis_in_progress, 409 repository_not_analyzable (using Phase 1 archived/empty flags; stop if flags are absent), and 429 analysis_capacity; use existing error-body convention. P7 parse in-process; add Watch 8 for Phase 7 subprocess parse isolation and container restart policy. P8 static finding severity LOW at or below 2x threshold, MEDIUM above; secrets HIGH (test-file secrets LOW); unsafe patterns MEDIUM; propose duplicate window in S6 plan. P9 G0 governs and branchCount is omitted. |

| P10 analysis stage column | Phase 2 | Decided (human, 2026-11-08) | Name the run field stage, not current_stage. Correct Architecture 27.2 during close-out. |
| P11 analysis stage values | Phase 2 | Decided (human, 2026-11-08) | Use the 13 values in AGENTS 5.4 and Phases 2.2; no completed stage. Stage is NULL while queued and stays at its last value when the run ends. Correct Architecture 28 during close-out. |
| P12 S3 clone destination | S3a | Decided (human, 2026-11-09) | Clone into `<run_dir>/repository`; the caller creates `run_dir` in S3b. |
| P13 temporary storage | S3c | Decided (human, 2026-11-09; closed 2026-11-11) | Human container run measured total/GitHub-size ratios of 1.21-2.12 for classroom-tracker and pallets/flask. The higher ratio is for the tiny repository due to fixed .git overhead; the 2x cap held for these typical source repositories. Near-50 MB repositories with large working trees may exceed the cap and be rejected as too large; revisit in S9 with the real exit run. |
| P14 case-distinct paths | S3a | Decided (human, 2026-11-09) | Preserve case-distinct paths; Linux CI verifies them. |
| P15 supported-file count | S3a / S4 / S8 | Decided (human, 2026-11-09) | `count_supported_files(root, is_excluded=None)` counts supported extensions outside `.git`, with no inventory or built-in S4 rules. S4 owns the predicate; S8 passes it. |
| P16 clone and post-clone limits | S3a | Decided (human, 2026-11-09) | GitHub size in KB <= `MAX_REPO_SIZE_MB`; during-clone whole `run_dir` cap is 2x with `CLONE_DISK_FACTOR=2`; post-clone checkout excludes `.git` for size, and applies source-file, 100000-entry, and depth-64 caps. Any breach is `repo_too_large` with the exact limit message. |
| P17 Git process watcher | S3a | Decided (human, 2026-11-09) | Poll every second; discard Git stdout/stderr; kill the process tree on breach/timeout and reap it. Linux uses a new session and `killpg`; Windows uses a new process group and `taskkill /PID /T /F`, without a shell. |
| P18 ID-based precheck | S3a | Decided (human, 2026-11-09) | Require API ID == stored `github_repo_id` and public visibility. Build URL from regex-validated API owner/name; mismatch/private/404 is `repo_unavailable`. Log owner/name drift without the URL, then continue cloning. |
| P19-P20 S3b scope | S3b | Decided (human, 2026-11-09) | Cleanup, orphan sweep, and safe-read decisions belong to S3b; do not implement in S3a. |
| P21 clone failure mapping | S3a | Decided (human, 2026-11-09) | A nonzero clone exit maps to `repo_unavailable`; rev-parse failure, invalid SHA, and Git startup failure map to `analysis_failed`. |
| P22 clone scan limits | S3a | Decided (human, 2026-11-09) | During-clone scans tolerate vanished entries/directories, enforce bytes and 100000 entries, and omit depth enforcement. Post-clone scans remain strict; full checkout plus `.git` must also fit the 2x clone cap. |
| P23 CloneTarget validation | S3a | Decided (human, 2026-11-09) | `CloneTarget` validates a positive non-boolean ID, GitHub username owner, repository-name pattern excluding `.` and `..`, and a nonnegative non-boolean size. |
| P24 workspace module | S3b | Decided (human, 2026-11-09) | Put root/run lifecycle, cleanup, sweep, safe reads, decode, and tests in `backend/app/github/workspace.py` and `backend/tests/test_workspace.py`; expose clone link detection as `is_link_or_reparse`. |
| P25 cleanup warning | S3b | Decided (human, 2026-11-09) | Return `{stage: cleanup, code: cleanup_failed, message: Temporary files could not be fully removed.}` without paths; do not raise or change run status. |
| P26 workspace settings | S3b | Decided (human, 2026-11-09) | `MAX_SOURCE_FILE_SIZE_BYTES` is 1..16777216, default 1048576, with a fixed validation message. `TEMP_CLONE_DIR` is optional, defaults to `<system temp>/repopulse-clones`, and explicit values must be absolute. |
| P27 temp-root validation | S3b | Decided (human, 2026-11-09) | Resolve root; reject links/reparse points, filesystem/drive roots, and home. POSIX requires current-user ownership and mode 0700. Windows requires a strict descendant of the user's temp directory with no reparse points. Create missing root mode 0700; never chmod existing root. Any failure refuses startup. |
| P28 missing cleanup target | S3b | Decided (human, 2026-11-09) | Cleaning an already-missing run directory succeeds. |
| P29 cleanup and sweep | S3b | Decided (human, 2026-11-09) | Use `shutil.rmtree(onexc=...)` after direct-child/name validation; retry `PermissionError` up to 3 times with short sleeps, clearing read-only on Windows. Sweep direct `run-<int>` children only; skip links/files/odd names and active IDs, return removed/failed IDs, log counts only, and continue startup for individual orphan failures. The human verified POSIX symlink safety in the `python:3.12-slim-bookworm` container; Linux CI and S3c as UID 10001 must re-prove it. |
| P30 source-read errors | S3b | Decided (human, 2026-11-09) | Raise `SourceReadError` with reason `too_large`, `unsafe_path`, `not_regular`, or `unreadable`; S4 converts per-file failures into skip warnings. Decode UTF-8 with replacement and strip a BOM for text only. |
| P31 backend clone tmpfs | S3c | Decided (human, 2026-11-10; confirmed 2026-11-11) | Mount only the backend service's `/tmp/repopulse-clones` as tmpfs with `size=256m,uid=10001,gid=10001,mode=0700`; do not mount it on `migrate`. Container verification confirmed a 256 MiB tmpfs, covering two concurrent runs at twice the 50 MB repository cap plus slack. Compose config validated quietly with `.env.example`. |
| P32 container verification script | S3c | Decided (human, 2026-11-10) | Add `backend/tests/container/s3c_container_check.py`, runnable from stdin inside the backend image as UID 10001. It uses only stdlib plus `app.github.workspace` and `app.github.clone`, prints sanitized one-line PASS/FAIL results, and exits nonzero on failures; the AI must not run it. |
| P33 S3c verification inputs | S3c | Decided (human, 2026-11-10) | The human runs the check inside the container with `S3C_REPOS=Viplav-Bhure/classroom-tracker,pallets/flask`. S3c remains awaiting that run; a `repo_too_large` result is a measurement, not itself a script failure. |
| S3b config test scope | S3b | Decided (human, 2026-11-09) | Do not refactor module-level settings construction in S3b; settings tests use `Settings(_env_file=None, ...)`. Record the import-time `.env` read as a Phase 7 Watch 7 hardening item. |
| S8 workspace bindings | S8 | Decided (human, 2026-11-09) | Never pass `test_source_override`; pass S4's `is_excluded` into the supported-file count; clean up in `finally` after clone timeout handling kills/reaps Git; pass cleanup_run_dir the exact Path returned by create_run_dir; map `SourceReadError` to S4 skip warnings. Log counts only and avoid event fields ending in code, state, token, cookie, secret, key, or verifier; use `reason`, not `error_code`. |
| S3c bindings | S3c | Decided (human, 2026-11-09) | Git stderr is discarded (P17). When cloning a real repo, if a failure cannot be diagnosed from the exit code, ask the human before capturing any stderr. The TEMP_CLONE_DIR tmpfs mount must use uid=10001,gid=10001,mode=0700. As UID 10001 verify prepare_temp_root, create_run_dir, a real clone, cleanup, sweep, and read_source_file; confirm container filesystem st_nlink == 1. Re-prove shutil.rmtree POSIX symlink safety. |
| P34 discovery warnings | S4 | Decided (human, 2026-11-28) | Emit one nonzero warning per reason at stage discovery in code order; first applicable reason only. A pruned directory counts once, not its unseen descendants. skip_counts contains nonzero code counts only and no paths. Messages: path_too_long `Skipped {count} path(s) longer than 1024 characters.`; unsafe_path `Skipped {count} unsafe or non-regular path(s).`; file_too_large `Skipped {count} file(s) above the configured size limit.`; binary_file `Skipped {count} binary file(s).`; minified_file `Skipped {count} minified file(s).`; unreadable_file `Skipped {count} unreadable file(s).`; unsupported_files `This repository contains unsupported files. Supported files were analyzed.` (no count). |
| P35 discovery exclusions | S4 | Decided (human, 2026-11-28) | Ignore exact case-sensitive names at any depth: .git, node_modules, dist, build, .next, __pycache__, venv, .venv, .tox, .mypy_cache, .pytest_cache, .ruff_cache, .nuxt, .turbo, .cache, coverage, htmlcov, site-packages, bower_components. This also excludes a file named .git. Phase 3 coverage reading does not use this predicate. |
| P36 file kind | S4 | Decided (human, 2026-11-28) | Store files.file_kind as source or test. Compare directory segments and filenames in lowercase. Test directories: test, tests, __tests__, spec, specs. Test filenames: test_*.py, *_test.py, conftest.py, *.test.*, *.spec.*. |
| P37 unsupported count | S4 | Decided (human, 2026-11-28) | Count regular non-ignored files with lowercase extensions .go, .java, .kt, .kts, .rb, .rs, .c, .h, .cc, .cpp, .hpp, .cs, .php, .swift, .scala, .dart, .lua, .vue, .svelte; extension only, no reads. Unsupported files are counted only under unsupported_files, not path or content skip codes. |
| P38 discovery content checks | S4 | Decided (human, 2026-11-28) | Read each size-eligible supported candidate once through the injected safe reader, one at a time, and retain no content. Binary means NUL in the first 8192 bytes. Minified means filename matches *.min.* with a supported final extension, or size > 5120 bytes and average bytes.splitlines() length excluding terminators > 300. Empty files are not minified. |
| P39 generated files and symlinks | S4 | Decided (human, 2026-11-28) | Add no generated-file exclusions; analyze .d.ts and *_pb2.py. Do not detect symlinks through Git. With core.symlinks=false, a symlink blob may appear as a regular text file; report for S9/Phase 7. |
| P40 exclusion callback | S4 | Decided (human, 2026-11-28) | is_excluded accepts Path or str plus optional unused is_dir=False. Do not change clone.py; pass the predicate directly to count_supported_files. |
| P41 source-file size cap | S4 | Decided (human, 2026-11-28) | Use P2 MAX_SOURCE_FILE_SIZE_BYTES=1048576 (1 MiB); Phases.md 2.12 [Open] marker is stale. Pass the cap as a discovery parameter. |
| P42 generated-file precedence | S4 | Decided (human, 2026-11-28) | P39 governs S4 over the generic "generated files" exclusion in Architecture.md 10.3. |
| P43 unsupported-extension warnings | S4 | Decided (human, 2026-11-29) | A regular file with a P37 unsupported extension is counted only in unsupported_count; it is never read and never gets a path or link warning. |
| Q1 run creation time | S2 | Decided (human, 2026-11-08) | analysis_runs.created_at is timestamptz NOT NULL DEFAULT now(). |
| Q2 commit SHA type | S2 | Decided (human, 2026-11-08) | commit_sha is nullable String(64). |
| Q3 file path uniqueness and limit | S2 and S4 | Decided (human, 2026-11-08) | UNIQUE (analysis_id, path); no separate files.analysis_id index. S4 skips paths longer than 1024 characters with a warning. |
| Q4 complexity without functions | S2 | Decided (human, 2026-11-08) | files.complexity is nullable; NULL means no function. |
| Q5 coverage type | S2 | Decided (human, 2026-11-08) | files.coverage is nullable Float with no range constraint. |
| Q6 finding optional data | S2 | Decided (human, 2026-11-08) | line, measured_value, threshold are nullable Integer; masked_excerpt is nullable Text. |
| Q7 lifecycle module placement | S2 | Decided (human, 2026-11-08) | State constants and transitions live in database/run_states.py, independent of models; database lifecycle functions live in database/run_lifecycle.py. Models import the leaf state module. |
| Q8 startup reconciliation | S2 | Decided (human, 2026-11-08) | Reconcile in FastAPI lifespan before yield and fail startup on error. Use an injectable session factory; patch reconciliation narrowly for non-PostgreSQL tests and test real lifespan with PostgreSQL. |
| Q9 state update rules | S2 | Decided (human, 2026-11-08) | Status transitions are queued->running/failed and running->completed/failed; terminal states are final. Stages are forward-only, repeats and skips allowed, only while running. Conditional UPDATE and rowcount reject stale/illegal updates. |
| Q10 authorization changes | S2 | Decided (human, 2026-11-08) | Do not modify repositories/authorization.py in S2; implement file/finding ownership in S8. |
| Compose migration gate | S2 | Decided (human, 2026-11-08) | A one-shot Compose migration service must complete before backend startup so lifespan reconciliation cannot run against an unmigrated schema. |

Later decisions (aggregation rule, risk thresholds, ML targets, graph layout, OpenAI model and snippet cap, hosting, indexes, and others) are tracked in `Phases.md` section 3. Move them into this table when their phase approaches.

---

## 6. Blockers and Active Risks

| # | Item | Impact | Status |
|---|---|---|---|
| - | No blockers yet | - | - |
| Watch 1 | `npm audit`: 9 high (7 with `--omit=dev`), all via `shadcn@4.21.4` (`ts-morph` and `@shadcn/registry`) -> `fast-glob` -> `micromatch` -> `braces`. `shadcn` is a dependency but only needed at build time (`globals.css` imports `shadcn/tailwind.css`). | Decide in task 0.7 / Phase 7 whether it moves to `devDependencies`; never run `npm audit fix --force`. | Open |
| Watch 2 | npm reports an `allowScripts` warning for `unrs-resolver@1.12.2` via `eslint-config-next` -> `eslint-import-resolver-typescript`. | Review in Phase 7; `npm run lint` passed (exit 0, no lint diagnostics). | Open |
| Watch 3 | `next dev` regenerates `frontend/AGENTS.md` and `node_modules/next/AGENTS.md` on every run. Do not commit; delete before commits. Notice says read `node_modules/next/dist/docs/` before writing Next code. | Ask the human how to handle before Phase 6. | Open |
| Watch 4 | PowerShell may wrap normal Docker Compose stderr progress as `NativeCommandError`, including when a command succeeds. | Check the saved command log and native exit code before treating the wrapper as a failure. | Observed |
| Watch 5 | npm flags `eslint@9.39.5` as deprecated in CI ("no longer supported"). | Review in Phase 7. | Open |
| Watch 6 | Tree-sitter core/grammar compatibility: the Phase 2 smoke test must parse a LARGE file and walk every node, not a tiny sample. | S1 smoke passed: 10 parse-and-walk runs per grammar at 1,048,554-1,048,575 bytes; 439,726-638,261 nodes/run; zero errors; 16.640-19.553 seconds per grammar (see task 2.15). | Open |
| Watch 7 | Phase 7 hardening list (from the Phase 1 review) | Page cap and `affiliation=owner` in the GitHub client; expired-session DELETE on every request; no per-user session cap and no revocation of older sessions at login; no rate limiting on login/callback; `__Host-` cookie prefix; log redaction over-matches names such as `status_code` (`_sensitive_key` suffix `code`) and drops tracebacks (`SensitiveDataFilter` clears `exc_info`); Uvicorn 0.54.0 `AccessFormatter` unpacks five access args, while the old filter cleared them, raising ValueError. L1 preserves/redacts valid five-tuples; traceback dropping and name over-matching remain unchanged. Also: normalize the `FRONTEND_URL` origin (lowercase, default ports); verify empty-repository detection (`default_branch`) with a real empty repository; move the shared HTTP transport out of `app/auth/oauth.py`; remove the unused `_validate_callback_uri`; importing `app.config` constructs `Settings()` and reads `.env`, so config tests are not fully `.env`-free. Discovery path validation does not reject Unicode format/bidi characters (category Cf); consider in Phase 7. | Open |
| Watch 8 | Tree-sitter parsing is in-process for Phase 2, so a native crash can terminate the API process. | Phase 7: assess subprocess parse isolation and container restart policy. Phase 2 evidence: callback-path parse crashed natively (0xC0000005) on Windows with tree-sitter 0.25.2; cause unknown; path not used. | Open |

---

## 7. Document Status and Known Doc Items

| Document | Status |
| --- | --- |
| `PRD.md` | Complete, revised during Phase 0 |
| `Architecture.md` | Complete, revised during Phase 0 |
| `Phases.md` | Complete, revised during Phase 0 |
| `AGENTS.md` | Complete |
| `Progress.md` | This file |

**Known minor items (non-blocking, not yet applied):**

1. `Phases.md` (4.16, 4.18, exit criteria) report one combined **Not scored** count; splitting it into "no code to score" and "ML unavailable" is optional.
2. `Phases.md` section 2.1 describes a pull-request workflow marked [Proposed]; `AGENTS.md` section 9.1 now says the human commits directly to `main`. Update `Phases.md` section 2.1 when convenient.
3. `Phases.md` 2.18 says "branch count"; this is stale because the approved G0 schema omits `branchCount`.
4. `Phases.md` 2.1 does not list `file_kind`, the `warnings` field, or the masked excerpt retained for secret findings.
5. `Phases.md` section 3 lists test-file handling and failed-run retention as both open and decided.
6. `Phases.md` 2.31 should specify that the files endpoint reads the latest completed run.
7. `Architecture.md` 27.2 uses `current_stage`, omits `error_code`, `warnings`, `file_kind`, and `masked_excerpt`, and marks failed-run retention open despite the decision in this file. Update it during close-out.
8. `Architecture.md` 28 lists `completed` as a stage; remove it during close-out and use the 13 decided stages.
9. `Phases.md` 2.8 says `TEMP_CLONE_DIR/<run_id>`, while `Architecture.md` 35 shows `<run_dir>/repository`; P12 selects the nested checkout. Reconcile the text later.
10. `Phases.md` 2.12 marks the source-file size cap [Open], while Progress 5.2 P2 and P41 decide 1 MiB; correct the stale marker during an approved documentation update.
11. `Architecture.md` 35 uses `/tmp/repopulse`; the decided default is `<system temp>/repopulse-clones`.
12. `Phases.md` 2.9 does not specify the separate precheck, during-clone, and post-clone size bases; P16 records them.
13. `Architecture.md` 10.3 generically excludes "generated files"; S4 P39 says to analyze .d.ts and *_pb2.py and add no generated-file exclusions. Clarify the generic rule during an approved documentation update.

---

## 8. Session Log

Newest first. One entry per session. Keep entries short.

| Date | Session summary | Tasks touched | Open questions raised |
|---|---|---|---|
| 2026-11-29 | Fixed discovery candidate warning scope, removed dead code, added extension/language and exact limit-boundary tests, recorded P43, and added the Watch 7 Unicode-format-character note. Focused tests: 18 passed, 7 skipped with `--noconftest`; Ruff check/format and `git diff --check` passed. | 2.12-2.14; S4 fix round | S5 planning (PLAN ONLY); handoff to a new chat after S4. |
| 2026-11-28 | Implemented S4 discovery and source/test classification. Focused discovery tests with `--noconftest`: 16 passed, 6 skipped (Windows-incompatible backslash/control/surrogate names, symlink, FIFO, and case-distinct cases); Ruff check and format check passed. Recorded P34-P42. No PRD, Architecture, or Phases files changed. | 2.12-2.14; S4 | S5 planning (PLAN ONLY); handoff to a new chat after S4. |
| 2026-11-11 | Human verified S3c inside the backend image as UID 10001 using the backend Compose tmpfs: script exit 0, 23 checks, 0 failures. Both representative public repositories cloned and were cleaned up successfully; 0.3 s tree-kill, symlink-safe cleanup, unsafe reads, orphan sweep, owner/mode, and st_nlink checks passed; no Git process remained or traceback occurred. P13 closed with measured ratios 1.21-2.12; P31 capacity confirmed. S3 complete; next is S4 planning (PLAN ONLY). | S3c | None. |
| 2026-11-10 | Added S3c container-verification tooling and the backend-only 256 MiB tmpfs mount. Ruff check/format, py_compile, quiet Compose config, diff, and ASCII/LF checks passed; the script was not run and no Docker workload was run. Human container verification is pending using the two recorded public repositories. | S3c | Human container run; then S4 planning (PLAN ONLY). |
| 2026-11-09 | Implemented S3b (2.10-2.11): agent focused workspace/clone tests 71 passed, 8 skipped with `--noconftest`; human-verified full backend suite against throwaway PostgreSQL 17 (`REQUIRE_TEST_DATABASE=1`) 344 passed, 8 skipped (all Windows-only); human-verified `test_config.py` and `test_health.py` in that run; ML tests 29 passed and JM1 hash unchanged. Human verified Compose startup as UID 10001: `/tmp/repopulse-clones` was `drwx------` owner `app`, sweep counts were all zero, `/health` returned `ok`, and no traceback occurred. POSIX rmtree behavior was verified by the human in the production container; Linux CI and S3c as UID 10001 must re-prove it. | 2.10-2.11; S3b | S3c Docker verification and tmpfs sizing. |
| 2026-11-09 | Implemented and reviewed S3a (2.7-2.9): GitHub ID-based public/size precheck, hardened default-branch clone, process-tree timeout/size watcher, post-clone caps, supported-file count, and review fixes P21-P23. Focused tests: 103 passed, 1 skipped with `--noconftest`; the standalone symlink test skipped because Windows denied link creation; Git-index symlink-entry clone test passed. | 2.7-2.9; S3a | S3b planning; S3c tmpfs capacity after representative clone measurement. |
| 2026-11-08 | Implemented L1 logging fix: valid Uvicorn access arguments are retained and redacted, app INFO events emit with sorted sanitized extra fields, and regression tests pass. Full backend pytest: 198 passed, 56 PostgreSQL tests skipped without `TEST_DATABASE_URL`; ML tests: 29 passed; Ruff checks passed. | L1 | S3 planning (next) |
| 2026-11-08 | Implemented S2 models, migration, run lifecycle, startup reconciliation, and Compose migration gate. Ruff and format checks passed; backend pytest passed 248 with required PostgreSQL and 0 skipped; ML tests passed 29; git diff --check passed; throwaway test container stopped and docker ps was empty. | 2.1, 2.2, 2.5; S2 | S3 planning (PLAN ONLY) |
| 2026-11-07 | Implemented S1 parser and Tree-sitter pins; full backend pytest 188 passed and 49 PostgreSQL tests skipped without `TEST_DATABASE_URL`; all 29 ML tests passed; Ruff, Linux wheel dry run, and LF checks passed. Callback-path parsing crashed natively (0xC0000005); Q5 was dropped by the human, and the parser uses plain bytes only. | 2.15-2.17; S1 | S2 planning |
| 2026-11-07 | Phase 2 plan approved with P1-P9 decisions. Recorded the S1-S9 map; implementation has not started. Each stage requires a new agent chat, PLAN ONLY first, and a review point after. | Phase 2 planning | S6 duplicate-detection window to be proposed in that stage plan; S3 Docker verification awaits Docker Desktop availability. |
| 2026-11-07 | Phase 1 exit approved by the human: sign-in/out, `/auth/me`, and `/repositories` manually verified in task 1.14; mocked second-user authorization tests passed; all four CI jobs green on latest `main` with 207 backend tests passed and none skipped; 207 also passed locally against throwaway PostgreSQL. Session, cookie, and token decisions recorded. Verified commits `154ec65` and `f61a6b0`. | Phase 1 exit review | None |
| 2026-10-26 | Applied the human-approved Phase 1 fixes: guarded PostgreSQL test database, required CI database, schema-drift check, named-user GitHub refresh, safer error logging, minimum session-secret length, package initializers, sync docstrings, README test recipe, and approved decision-log updates. Ruff and non-PostgreSQL tests passed; the required PostgreSQL run could not start because the Docker Desktop Linux engine was unavailable. Phase 1 remains awaiting exit review. | Phase 1 fixes; exit review | Docker Desktop engine must be available for the PostgreSQL test run |
| 2026-10-23 | Phase 1 documentation blockers resolved: task 1.13 marked committed and CI-green; local OAuth App marked complete for verification while task 1.2 remains deferred to Phase 4; callback/refresh token handling decision recorded; refresh action documented as the internal `refresh_repositories()` boundary; manual verification updated with authenticated 200 results and browser limitation. Phase 1 remains awaiting exit review. | Phase 1 exit review | None |
| 2026-10-23 | Task 1.14 manually verified against the local Compose stack and FastAPI docs: services healthy; unauthenticated routes 401; callback without parameters 400; corrected local GitHub OAuth flow completed and redirected back; authenticated profile and own repository list returned 200; logout 204 twice and post-logout routes 401; CORS allow/deny checks passed; log scan found no credential patterns. Backend/API verification only; frontend remains a placeholder. Archived/empty repository behavior was not separately observed in the real browser flow. Phase 1 is awaiting exit review. | 1.14; Phase 1 exit review next | None |
| 2026-10-23 | Task 1.13 implemented and locally verified: added only get_owned_file/get_owned_finding authorization-chain contracts; full backend pytest 147 passed and 46 skipped because `TEST_DATABASE_URL` was unavailable. Ruff check, format check, and git diff --check passed. Committed as 2be3658 and CI-green. | 1.13; next 1.14 | None |
| 2026-10-23 | Task 1.12 implemented and locally verified: focused authorization tests 5 skipped because `TEST_DATABASE_URL` was unavailable; full backend pytest 147 passed and 46 skipped; Ruff check, format check, and git diff --check passed. Awaiting human commit and CI. | 1.12; next 1.13 | None |
| 2026-10-22 | Task 1.11 implemented and locally verified with PostgreSQL: repository-listing tests 17 passed; full backend pytest 188 passed (0 skipped). Ruff check, format check, and git diff --check passed. Awaiting human commit and CI. | 1.11; next 1.12 | None |
| 2026-10-22 | Task 1.10 implemented and locally verified with PostgreSQL: repo-sync tests 13 passed; callback-sync tests 6 passed; auth-routes tests 25 passed; full backend pytest 171 passed (0 skipped). Ruff check, format check, and git diff --check passed. Awaiting human commit and CI. | 1.10; next 1.11 | None |
| 2026-10-22 | Task 1.9 implemented and locally verified: ownership filter 10 passed; backend pytest 140 passed and 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally. Awaiting human commit and CI. | 1.9; next 1.10 | None |
| 2026-10-22 | Task 1.8 implemented and locally verified: GitHub-client tests 54 passed; OAuth tests 32 passed; backend pytest 130 passed and 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally. Awaiting human commit and CI. | 1.8; next 1.9 | None |
| 2026-10-22 | Task 1.7 locally verified: 14 focused logging tests passed; backend pytest 76 passed and 12 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable locally. Awaiting human commit and CI. | 1.7; next 1.8 | None |
| 2026-10-19 | Task 1.6 commits `daea51f` and `3cb8ee4` are committed and CI-green; CI passed all backend tests, including PostgreSQL-backed CSRF/logout tests. | 1.6; next 1.7 | None |
| 2026-10-19 | Task 1.6 implemented and locally verified: backend pytest 60 passed, 12 PostgreSQL tests skipped because Docker and `TEST_DATABASE_URL` were unavailable. CI must verify those tests. Task 1.5 is committed and CI-green, including PostgreSQL tests. | 1.6; next 1.7 | CI PostgreSQL integration verification for task 1.6. |
| 2026-10-19 | Task 1.5 implemented and locally verified: backend pytest 59 passed, 9 PostgreSQL tests skipped because `TEST_DATABASE_URL` was unavailable. CI must provide the dedicated database and verify those tests. Host-only cookie approved. | 1.5; next 1.6 | CI PostgreSQL integration verification. |
| 2026-10-19 | Task 1.4 auth routes implemented and verified; awaiting human commit and CI. Task 1.2 tracking remains deferred to Phase 4. | 1.4; next 1.5 | None |
| 2026-10-19 | Task 1.3 OAuth helpers implemented and verified; awaiting human commit and CI. Task 1.2 tracking remains deferred to Phase 4. | 1.3; 1.2 deferred; next 1.4 | None |
| 2026-10-19 | Recorded task 1.1 implementation and human-verified migration head; awaiting human commit and CI. Task 1.2 planning is next and has not started. | 1.1; 1.2 planning pointer | Human commit and CI for task 1.1. |
| 2026-10-18 | Phase 0 is Done and Gate G0 passed on the human's approval. All section 4 rows for 0.1-0.9.11 marked "awaiting human commit" are now committed; the last two commits are c4645a3 and 9c125fa. | Phase 0 exit review; Phase 1 planning | None |
| 2026-10-17 | Final JM1 feature subset recorded; draft schema and G0 report added; Phase 0 set to Awaiting approval. Schema tests pass; awaiting human exit review and commit. | 0.9.8-0.9.11 | Human re-verification of the four Phase 0 exit criteria. |
| 2026-10-17 | G0 stage 3b aggregates added for five labeled sets, including per-language flags, counts, skipped files, parse errors, and elapsed time; three stdout runs matched. Feature subset remains a proposal; awaiting review. | 0.9.9 | Final JM1 feature use/drop decision before 0.9.10. |
| 2026-10-17 | G0 stage 3a results recorded for three labeled repositories plus combined units. Core 0.26.0 crashed 10/10 baseline runs; 0.25.2 passed 10/10, pip check and 27 ML tests passed, and three full aggregate outputs matched. | 0.9.9 | Final JM1 feature use/drop decision before 0.9.10; update Architecture section 46 verified-wheel row. |
| 2026-10-17 | Started G0 stage 3a; final-set output remained byte-identical, 27 ML tests and Ruff checks passed, but RepoPulse range extraction hit a native Tree-sitter failure. No aggregate results recorded. | 0.9.9 | Continue extractor investigation; use/drop decisions remain pending. |
| 2026-10-17 | G0 stage 2 JavaScript, JSX, TypeScript, and TSX extraction implemented; pytest 27 passed and Ruff checks passed on maintained ML Python files. JM1 checksum unchanged; awaiting review. | 0.9.8 stage 2 | Stage 2 review. |
| 2026-10-17 | G0 stage 1 extractor and fixtures implemented; pytest 17 passed, Ruff checks passed; awaiting review. Tree-sitter pins installed in backend/.venv; JM1 checksum unchanged. | 0.9.8 stage 1 | Approve stage 1 before continuing. |
| 2026-10-17 | Corrected G0 compatibility-rule references and 0.9.6 decision wording; drafted a plan for remaining G0 work without implementation or installs. | 0.9.6; 0.9.8-0.9.11 planning | Final JM1 feature subset; token-count conventions; additional repositories for the range check. |
| 2026-10-17 | Recorded human-confirmed G0 decisions for the matrix, prediction unit, metric method, compatibility rule, and unit boundaries. Gate G0 remains not passed. | 0.9.4-0.9.8 | Final JM1 feature subset; complete 0.9.9 and 0.9.10 validation. |
| 2026-10-14 | Verified Stage A-B commit b670a63; zero-operand v formula fits 19/19 rows; Tree-sitter wheel dry run passed with no installs. Gate G0 remains not passed. | 0.9.4 Stage A-B | 0.9.5-0.9.9 G0 choices: metric method, compatibility rule, unit boundaries, and prototype setup. |
| 2026-10-14 | Revised the provisional JM1 compatibility matrix with the approved decision-point rules, measured line relations, and zero-operand evidence. | 0.9.4 | Confirm zero-operand `v` and zero-vocabulary conventions. |
| 2026-10-14 | Completed the JM1 definitions check and drafted the provisional compatibility matrix; awaiting human approval. No Tree-sitter packages installed. | 0.9.4 Stage A-B | Approve or revise the provisional compatibility matrix. |
| 2026-10-14 | Confirmed tasks 0.9 through 0.9.3b committed as 78aafc3 and decision docs committed as 30251f9; corrected the anomalous-row decision log and started the JM1 definitions check. | 0.9.4 | Compatibility decisions for operator/operand counts, line counting, and branches/decision points. |
| 2026-10-14 | Recorded the confirmed JM1 anomalous-row rules and preprocessing order; added the measured final-set funnel. Gate G0 remains not passed. | 0.9.3a, 0.9.3b | Final JM1 feature subset, metrics library, and prediction-unit rules. |
| 2026-10-14 | Added the read-only JM1 facts reporter and G0 dataset record; confirmed the lOCode anomaly is id=1 and preserved pending anomaly decisions. Gate G0 remains not passed. | 0.9, 0.9.1, 0.9.2, 0.9.3 | Human keep/drop rules for anomalous JM1 rows. |
| 2026-10-14 | Verified task 0.8 CI green on 6aca054; confirmed the JM1 SHA-256 and computed stage-1 dataset facts with Python csv; prepared a G0 plan without applying anomaly decisions. | 0.8, 0.9 planning | JM1 anomaly keep/drop decisions remain open. |
| 2026-10-14 | Reproduced the fresh-checkout `LayoutProps` type-check failure, added `next typegen` before `tsc`, then passed type-check, lint, and build from cleaned frontend outputs. The build emitted Google font assets. | 0.8 | First CI run after the fix must be green before verification. |
| 2026-10-13 | Added the GitHub Actions workflow for backend, frontend, Docker builds, and approved Alembic migrations. Local checks only; first CI run pending. | 0.8 | First CI run must be green before verification. |
| 2026-10-13 | Task 0.7 complete. Built both images; Compose health, HTTP, migration, hostname, backend UID, Git, and image-content checks passed. Containers removed; `repopulse_postgres_data` retained. Correcting note: 0.6 committed as 27b107b. | 0.7 | None |
| 2026-10-13 | Task 0.6 complete. Added exact SQLAlchemy/Alembic/psycopg pins, required `DATABASE_URL`, lazy SQLAlchemy engine/session factory, declarative base, and empty Alembic baseline. PostgreSQL 17 tag resolved to 17.11; migration applied/current at head and only `alembic_version` exists. Container removed; lint, format check, and tests passed. Correcting note: 0.5 committed as e583809. | 0.6 | None |
| 2026-10-13 | Task 0.5 complete. Added the frontend `type-check` script. Lint, type-check, and production builds with and without `.env.local` passed. The local env file was restored and verified; build made no tracked changes beyond `package.json`, and no frontend AGENTS.md appeared. Correcting note: 0.4 committed as 6c8eba6. | 0.5 | PostgreSQL driver decision required before task 0.6. |
| 2026-10-11 | Task 0.3 complete (awaiting human commit). Created backend/requirements-dev.txt, pyproject.toml, tests/conftest.py, tests/test_health.py, tests/test_config.py. Installed pinned pytest==9.1.1, ruff==0.17.0, httpx2==2.13.1 in backend/.venv (httpx replaced with httpx2 to resolve StarletteDeprecationWarning). Verified ruff check, ruff format, and pytest -v (2 passed, 0 warnings). Noted commits for 0.1 (dab2b9b) and 0.2 (de48014), and root .env location. | 0.3 | None |
| 2026-10-12 | Task 0.4 complete. Created the frontend skeleton with exact direct dependency pins, shadcn defaults, Recharts, API base helper, and placeholder page. HTTP 200 verified; dev server stopped and port 3000 confirmed free. No lint/build/tests run (task 0.5). Removed generated frontend AGENTS.md and shadcn button component. Correcting note: 0.3 committed as b0bf50d. | 0.4 | None |
| 2026-10-10 | Housekeeping by reviewer: `Progress.md` re-encoded as ASCII (UTF-8 without BOM, LF line endings) to remove garbled characters. `AGENTS.md` gained section 7.6 (environment and file handling) and a rewritten section 9.1 (the human makes every commit). No code changed. | None | None |
| 2026-10-10 | Task 0.2 complete. Python 3.12 decision recorded in Architecture and Progress.md. Created `backend/requirements.txt`, `backend/app/__init__.py`, `backend/app/main.py`, `backend/app/config.py`, `backend/.env`. Fixed `SESSION_SECRET_KEY` -> `SESSION_SECRET` in `.env.example`. Venv created with `py -3.12`. `/health` verified 200 OK. | 0.2 | Doc issue: `.env.example` had `SESSION_SECRET_KEY`; corrected to `SESSION_SECRET` (Architecture section 41). PostgreSQL driver still open (ask before task 0.6). |
| 2026-10-10 | Task 0.1 complete (awaiting human commit). Created `.gitignore`, `.env.example`, `README.md` stub, `frontend/`, `backend/`, `ml/` `.gitkeep` files. Verified ignore rules with `git check-ignore`. docs/ confirmed untouched. | 0.1 | None |
| 2026-10-09 | Planning complete: `PRD.md`, `Architecture.md`, `Phases.md`, `AGENTS.md`, and this file created and reviewed. **No code written. Nothing started.** | None | See section 5.2 |

---

## 9. How to Update This File (rules for the AI)

1. **After every task:** add a row to section 4, update section 3 to the next task, and update section 1 if the phase or status changed.
2. **At phase boundaries:** set the phase to `Awaiting approval` and list the exit-criteria evidence. Change it to `Done` (and fill the dates and tag) only after the human approves.
3. **When a decision is made:** record the human's answer in section 5.2, then follow `AGENTS.md` section 9.4 to update the decision logs in the documents.
4. **At the end of every session:** add a session-log row and make sure the snapshot is true.
5. **Never delete history.** Add rows; do not rewrite old ones. Fix mistakes by adding a correcting note.
6. **Keep it short.** Reference task IDs and requirement IDs; do not copy text from the other documents.
7. **If this file disagrees with the code or repository, the code wins.** Correct this file and mention it in your report.
8. **Never mark something done that you did not run and verify.**
