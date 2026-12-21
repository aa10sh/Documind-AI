# DocuMind AI v2 — Multilingual Agentic RAG

**[DocuMind AI — Multilingual Document RAG](https://documind-ai-v2.onrender.com/login)**

> Upload PDFs, DOCX, or TXT documents once. Ask grounded questions by **text or voice** in **English, Hindi, or Hinglish**. Get real-time streamed answers with **inline page citations** — hosted at **₹0 cloud infrastructure cost** on Render Free + Supabase Free.

> **Live demo note:** Hosted on Render Free Tier — the first request after ~15 minutes of inactivity may take **20–50 seconds** to wake up (the UI displays a cold-start banner automatically). OpenAI API calls (LLM, embeddings, voice STT) are billed separately by OpenAI.

![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)
![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?logo=typescript&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-1C3C3C)
![pgvector](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)
![Hosting Cost](https://img.shields.io/badge/Cloud%20Hosting-%E2%82%B90%20Free%20Tier-2EA44F)

---

## Table of Contents

- [Highlights](#highlights)
- [System Architecture](#system-architecture)
- [Multilingual & Voice Workflow](#multilingual--voice-workflow)
- [Technology Stack](#technology-stack)
- [Security & Reliability Engineering](#security--reliability-engineering)
- [Quick Start (Local — Single Command)](#quick-start-local--single-command)
- [Manual Development Setup](#manual-development-setup)
- [Project Structure](#project-structure)
- [API Reference (`/api/v1`)](#api-reference-apiv1)
- [Testing, CI & Operations Scripts](#testing-ci--operations-scripts)
- [Zero-Cost Deployment (Render + Supabase)](#zero-cost-deployment-render--supabase)
- [Quotas, Costs & Known Limitations](#quotas-costs--known-limitations)
- [Production Engineering Notes](#production-engineering-notes)
- [Screenshots](#screenshots)
- [Author & License](#author--license)

---

## Highlights

- **Multilingual RAG (English, Hindi & Hinglish):** Ask questions naturally by typing or microphone. Hindi and Hinglish queries preserve technical terms, acronyms, and Devanagari script, translate cleanly for English vector retrieval, and return grounded answers in your language.
- **Editable Voice Transcription:** Audio is recorded via `MediaRecorder`, transcribed via OpenAI STT (`gpt-4o-mini-transcribe` or `whisper-1`), and displayed in an **editable review box** — never auto-submitted — so names or technical terms can be corrected first. Raw audio is deleted immediately after processing.
- **Real-Time SSE Streaming:** `POST /api/v1/threads/{thread_id}/messages/stream` streams live workflow progress stages, incremental English tokens, citations, and completion events (with honest translation-stage updates for Hindi/Hinglish instead of fake streaming).
- **3 Persistent Chat Threads per User:** Enforced directly by PostgreSQL (`UNIQUE(user_id, slot_number)` and `CHECK (slot_number BETWEEN 1 AND 3)`). Each thread maintains independent history, rolling summary, LangGraph checkpoints, and optional document filters.
- **Shared Document Workspace + OCR:** Upload PDF, DOCX, or TXT files once and access them across all 3 threads (or restrict any thread to selected documents). Uses **PyMuPDF** for fast digital extraction and **Tesseract (`eng` + `hin`)** strictly on OCR-eligible scanned pages.
- **Hard 2,000-Token Input Budget:** Actual assembled payload token counting via `tiktoken` (`o200k_base` / `cl100k_base`) with priority-based sentence-safe truncation, headroom reallocation, and a separate **`600`-token output cap**.
- **Grounded Answers & Honest Refusals:** Citations are generated strictly from chunks actually included in the prompt (`[filename, p. N]`). When evidence is insufficient, the system refuses cleanly with zero wasted translation calls and no misleading source badges.
- **Single-Origin Production Security:** React SPA and FastAPI are served from **one Render Free Web Service** using `HttpOnly`, `Secure`, `SameSite=Lax` opaque DB-backed session cookies, Argon2id password hashing, synchronizer CSRF tokens (`X-CSRF-Token`), strict `Origin` checks, and **zero tokens in `localStorage`/`sessionStorage`**.

---

## System Architecture

```text
Browser (React 18 + TypeScript + Vite + React Router 7.18.8)
   │  Same-origin HTTPS · HttpOnly Cookie · In-memory X-CSRF-Token · SSE
   ▼
Single Render Free Web Service (Dockerfile.v2 — Option B)
   ├── Compiled React SPA  (/, /login, /register, /app, /assets/*)
   └── FastAPI v2          (backend/documind/)
        ├── Auth & Security     (Argon2id · SHA-256 hashed DB sessions · CSRF · Origin · Rate Limit)
        ├── Document Pipeline   (Magic-byte check · PyMuPDF · Tesseract eng+hin · Token Chunker)
        ├── AI Core             (9 external prompt files · 2,000-in / 600-out token budget)
        ├── LangGraph Workflows (Chat + SSE Streaming · Map-Reduce Document Summarization)
        ├── Multilingual Voice  (EN / HI / Hinglish STT · Devanagari anchor · Temp-only cleanup)
        └── Pragmatic Repos     (Auth · Conversation · Document · Vector)
                 │                                       │
                 ▼                                       ▼
Supabase Free PostgreSQL + pgvector            Supabase Free Storage (PRIVATE)
(IPv4 Supavisor Pooler · port 6543)            (Original PDF/DOCX/TXT blobs)
users · sessions · chat_threads (1–3) ·        Server-side service-role key only;
messages · thread_summaries · documents ·      never exposed to the React client
document_chunks (VECTOR 1536 + HNSW) ·
LangGraph PostgresSaver checkpoints
```

> **Legacy preservation:** Original v1 backend modules (`backend/app.py`, `backend/api/`, `backend/rag/`, `backend/services/`, `backend/utils/`, `Dockerfile`, `docker-compose.yml`, `requirements.txt`) remain untouched in the repository until cutover retirement. The original v1 frontend is archived under `docs/legacy_frontend/`.

---

## Multilingual & Voice Workflow

```mermaid
flowchart LR
    A["Voice / Text Input"] --> B{"Audio?"}
    B -- Yes --> C["STT (temp file only)<br/>EN / HI (Devanagari) / Hinglish"]
    C --> D["Editable Transcript<br/>(User reviews & sends)"]
    B -- No --> E["Language Detection<br/>en | hi | mixed_hi_en"]
    D --> E
    E -- "hi / mixed_hi_en" --> F["Translate to English<br/>(idiom & tech-term safe)"]
    E -- en --> G["Optional Query Rewrite"]
    F --> G
    G --> H["Embed (1536-dim) &<br/>pgvector HNSW Search"]
    H --> I["2,000-Token Budget<br/>Context Assembly"]
    I --> J{"Evidence Found?"}
    J -- No --> K["Deterministic Refusal<br/>(no wasted LLM call)"]
    J -- Yes --> L["Streamed Grounded LLM<br/>(600-token output cap)"]
    L -- "hi / mixed_hi_en" --> M["Translate Answer to Hindi<br/>(keep citations & tech terms)"]
    L -- en --> N["Persist Message & Citations"]
    M --> N
    K --> N
```

- **English (`en`):** Streams answer tokens directly with zero unnecessary translation calls.
- **Hindi (`hi`) & Hinglish (`mixed_hi_en`):** Preserves Devanagari script (explicitly anchored against Urdu/Perso-Arabic drift), understands natural Indian Hindi idioms (e.g., `"सवाल लगाए हैं"` → *solved problems*), translates the final grounded answer into Hindi, and preserves inline `[filename, p. N]` citations.
- **Privacy:** Raw audio is written to a temporary file only and deleted on success, failure, or cancellation. No browser TTS is bundled.

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 18, TypeScript 5.7, Vite 6, React Router `7.18.8` (0 `npm audit` vulnerabilities), Lucide Icons |
| **Backend** | Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Loguru, `tini` PID 1 |
| **AI & RAG** | LangGraph, LangChain OpenAI, OpenAI (`gpt-4o-mini`, `text-embedding-3-small` 1536-dim, optional `gpt-4o-mini-transcribe` / `whisper-1`), `tiktoken` (`o200k_base` & `cl100k_base`) |
| **Extraction & OCR** | PyMuPDF (`pymupdf`), `python-docx`, Tesseract OCR (`eng` + `hin`), disabled Vision adapter |
| **Database & Vectors** | SQLite (lightweight local dev/tests) · PostgreSQL 16 + `pgvector` HNSW cosine index (GitHub Actions CI & Supabase Free prod) |
| **Storage** | Local filesystem (dev/tests) · Private Supabase Storage bucket (prod) |
| **Auth & Security** | Argon2id (`pwdlib`), SHA-256 hashed opaque DB sessions, `HttpOnly; Secure; SameSite=Lax` cookies, synchronizer CSRF, strict `Origin` check |
| **DevOps & CI** | Multi-stage `Dockerfile.v2`, `render.yaml` (`plan: free`), GitHub Actions (`.github/workflows/ci.yml`) |

---

## Security & Reliability Engineering

| Area | Design |
|---|---|
| **Authentication** | Opaque random session tokens stored **hashed** in PostgreSQL; rotated on login; idle (60m) and absolute (168h) expiration; login rate limiting & generic errors |
| **Browser Storage** | **Zero** auth or CSRF tokens in `localStorage` or `sessionStorage` — CSRF token lives in JS memory only |
| **Authorization** | Backend-enforced user ownership on every document, download, thread, message, voice, and SSE endpoint |
| **Cross-Process Concurrency** | PostgreSQL `pg_try_advisory_xact_lock` serializes job claims; global active-job limit (`1`) takes precedence over per-user limit (`2`), plus stale-job recovery |
| **Document Lifecycle** | Explicit states: `UPLOADED`, `PROCESSING`, `COMPLETED`, `PARTIALLY_PROCESSED`, `FAILED`, `DELETED` (upload orphan cleanup + tombstone retention + retained chat citations marked `document_deleted=true`) |
| **Supavisor Compatibility** | Uses `psycopg3` `prepare_threshold=None` (disables prepared statements on transaction pooler port `6543`) and small pools (`DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2`) |
| **Dependency Hygiene** | Upgraded `react-router-dom` from `6.x` → `7.18.8` to resolve all high/moderate advisories (`npm audit --omit=dev`: **0 vulnerabilities**) |
| **Safe Error Handling** | Correlation `X-Request-ID`, security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, prod `HSTS`), and secret-free structured logs |

---

## Quick Start (Local — Single Command)

**No Docker required locally** — defaults to SQLite + local file storage.

1. Ensure Python **3.11** `.venv` and `frontend/node_modules` are installed.
2. Copy `backend/.env.example` → `backend/.env` and set your `OPENAI_API_KEY` *(or keep `OPENAI_API_KEY` in root `.env`; `run.ps1` reads it automatically without printing secrets)*.
3. Start both React + FastAPI from one origin on Windows PowerShell:

```powershell
.\run.ps1
```

Open **http://127.0.0.1:8000** *(API docs in dev mode: `http://127.0.0.1:8000/api/docs`)*.

What `.\run.ps1` ([scripts/run_local.py](scripts/run_local.py)) does automatically:
- Applies Alembic migrations (`upgrade head`) to `data/documind_v2_dev.db`.
- Builds `frontend/dist` if missing *(pass `.\run.ps1 -Rebuild` after frontend edits)*.
- Auto-disables OCR when Tesseract isn't installed on Windows so digital PDFs, DOCX, and TXT work cleanly.
- Accepts both `http://127.0.0.1:8000` and `http://localhost:8000`.

Optional flags: `.\run.ps1 -Rebuild`, `.\run.ps1 -Port 8080`, `.\run.ps1 -NoReload`.

---

## Manual Development Setup

### Backend
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r backend/requirements-dev.txt
cp backend/.env.example backend/.env

python -m alembic -c backend/alembic.ini upgrade head
uvicorn backend.documind.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend (Vite Hot Reload)
```bash
cd frontend
npm ci
npm run dev                        # http://localhost:5173 (proxies /api -> :8000)
```
*(Add `"http://localhost:5173"` to `EXTRA_ALLOWED_ORIGINS` or set `PUBLIC_BASE_URL=http://localhost:5173` in `backend/.env`.)*

---

## Project Structure

```text
Documind-AI/
├── backend/
│   ├── alembic/                    # Migrations (0001 → 0004_msg_idempotency_locks)
│   ├── documind/                   # v2 application package (zero legacy collision)
│   │   ├── ai/
│   │   │   ├── graphs/             # LangGraph chat & summary state/nodes/graphs
│   │   │   ├── memory/             # tiktoken counter, 2,000-token allocator, summarizer
│   │   │   ├── prompts/            # 9 standalone markdown prompt templates
│   │   │   ├── providers/          # Injectable OpenAI LLM & 1536d embedding adapters
│   │   │   └── rag/                # Language detector, translator, rewriter, retriever, generator, eval
│   │   ├── api/                    # deps.py, router.py, v1/{auth,health,documents,threads,messages,voice,workspace}
│   │   ├── core/                   # config.py, constants.py, exceptions.py, logging.py, security.py
│   │   ├── db/                     # models/, repositories/ (auth, conversation, document, vector), checkpointer.py
│   │   ├── documents/              # validators, PyMuPDF/DOCX/TXT extractors, Tesseract OCR, preprocessor, chunker
│   │   ├── schemas/                # Pydantic v2 request/response contracts
│   │   ├── services/               # Transaction-owning business logic services
│   │   ├── storage/                # Local & private Supabase Storage REST providers
│   │   ├── voice/                  # Audio magic-byte validator & OpenAI STT adapter
│   │   └── main.py                 # FastAPI factory & single-origin SPA mounting
│   ├── .env.example
│   ├── requirements-v2.txt
│   └── requirements-dev.txt
├── frontend/
│   └── src/                        # React 18 + TypeScript + Vite + React Router 7.18.8
├── scripts/                        # run_local.py, backup_db.sh, export_user_data.py, reconcile_storage.py, prune_checkpoints.py
├── tests/                          # Unit + integration (auth, docs, chat/SSE, voice, SPA, parity, pgvector)
├── docs/
│   ├── architecture/screenshots/   # Sanitized v2 & legacy v1 reference screenshots
│   ├── deployment/render_supabase_guide.md
│   └── legacy_frontend/            # Archived v1 static frontend
├── .github/workflows/ci.yml        # Ruff, pytest + pgvector/pgvector:pg16, npm audit, tsc, Vite build
├── Dockerfile.v2                   # Multi-stage Node 22 + Python 3.11 + Tesseract (eng+hin) + tiktoken cache
├── render.yaml                     # Render Blueprint (Free tier, single origin, autoDeploy: false)
└── run.ps1                         # One-command local launcher (Windows PowerShell)
```

---

## API Reference (`/api/v1`)

| Group | Endpoints |
|---|---|
| **Health** | `GET /health` *(shallow liveness)* · `GET /health/ready` *(PostgreSQL + `pgvector` check)* |
| **Auth** | `POST /auth/register` · `POST /auth/login` · `POST /auth/logout` · `GET /auth/me` · `GET /auth/csrf` |
| **Workspace** | `GET /workspace/usage` |
| **Documents** | `GET /documents` · `POST /documents` · `GET /documents/{id}` · `GET /documents/{id}/download` · `POST /documents/{id}/retry` · `POST /documents/{id}/summarize` · `DELETE /documents/{id}` |
| **Threads** | `GET /threads` · `POST /threads` · `PATCH /threads/{id}` · `POST /threads/{id}/reset` · `PUT /threads/{id}/filters` · `DELETE /threads/{id}` |
| **Chat & SSE** | `GET /threads/{id}/messages` · `POST /threads/{id}/messages` *(REST fallback)* · `POST /threads/{id}/messages/stream` *(SSE)* |
| **Voice** | `POST /voice/transcribe` *(returns editable transcript + detected language; never auto-submits)* |

Unknown `/api/*` paths always return structured JSON `404` (never the React HTML fallback).

---

## Testing, CI & Operations Scripts

### Automated Checks (Zero Real OpenAI API Calls)
```bash
ruff check scripts backend/documind backend/alembic tests/unit tests/integration
pytest tests/unit tests/integration -v -rs
npm --prefix frontend audit --omit=dev
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

- **GitHub Actions CI ([ci.yml](.github/workflows/ci.yml)):** Runs **green** on `main` and `v2-upgrade` against a live **`pgvector/pgvector:pg16`** service container — covering Alembic `upgrade → downgrade → upgrade`, native HNSW `<=>` vector search, user/document isolation, advisory-lock job claiming, 3-thread constraints, idempotency, `PostgresSaver` checkpoints, Ruff, `npm audit --omit=dev`, `tsc`, and Vite production build.
- **Local parity:** Verified read-only against `ML_Book.pdf` (PyMuPDF extraction `0.446s` vs. legacy `pypdf` `9.1s–38.6s`, 31 pages, 34 token-aware chunks, cached summaries, grounded citations, `<= 2,000` input tokens).

### Maintenance & Backup Scripts (Dry-Run by Default)

| Script | Purpose |
|---|---|
| `scripts/backup_db.sh` | Compressed `pg_dump -Fc` backup (`chmod 600`) for Supabase Free PG — add `--execute` to run |
| `scripts/export_user_data.py` | Read-only single-user JSON workspace export (excludes `password_hash` and secrets) |
| `scripts/reconcile_storage.py` | Reports missing active blobs & local orphans; `--execute` cleans **`DELETED` tombstones only** |
| `scripts/prune_checkpoints.py` | Controlled LangGraph retention preserving latest, window, parent chains, incomplete runs & active locks |

---

## Zero-Cost Deployment (Render + Supabase)

Render builds **`Dockerfile.v2`** directly from GitHub — **no local Docker installation required**.

See the complete step-by-step guide in **[docs/deployment/render_supabase_guide.md](docs/deployment/render_supabase_guide.md)** covering:
- Supabase Free project setup, `CREATE EXTENSION IF NOT EXISTS vector;`, IPv4 Supavisor pooler URI (`6543`), and private `documind-documents` bucket.
- Running Alembic migrations + `PostgresSaver` table initialization.
- Render Free Blueprint ([render.yaml](render.yaml)) setup with the 5 `sync: false` secrets (`PUBLIC_BASE_URL`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `OPENAI_API_KEY`).
- Post-deploy health checks, manual backup cadence, and free-tier recovery limits.

---

## Quotas, Costs & Known Limitations

| Category | Setting / Limit |
|---|---|
| **Cloud hosting cost** | **₹0** (Render Free Web Service + Supabase Free PostgreSQL & Storage) |
| **External AI API cost** | Separate OpenAI pay-as-you-go billing (`gpt-4o-mini`, `text-embedding-3-small`, optional `gpt-4o-mini-transcribe`) |
| **Approved quotas** | `10 MB`/file · `10` docs/user · `100 MB` total/user · `15` OCR-eligible pages/doc · `3` threads/user · `2` concurrent jobs/user · `1` global concurrent job |
| **Token budget** | Hard `2,000` input tokens + separate `600` output tokens (`tiktoken` message-framing estimate) |
| **Free-tier behavior** | Render sleeps after idle (~20–50s cold start, 512 MB RAM); Supabase Free pauses after ~7 days inactivity & has no automated backups |

**Known limitations:**
- Non-WAV voice duration checks rely on the `10 MB` upload cap (and `whisper-1` metadata when used) to avoid adding `ffmpeg` to the 512 MB container.
- Hinglish answers currently default to natural Devanagari Hindi with English technical terms preserved; Roman-script Hinglish output is deferred.
- Upstream `langgraph` `allowed_objects` deprecation warning (non-blocking).

---

## Production Engineering Notes

Real issues uncovered and resolved through live testing, GitHub Actions `pgvector/pgvector:pg16`, and Supabase/Render deployment:

1. **Alembic `VARCHAR(32)` revision limit:** Shortened `0004_message_idempotency_and_locks` (34 chars) → `0004_msg_idempotency_locks` (26 chars) after real Supabase PostgreSQL rejected it during transactional DDL.
2. **`pgvector` SQLAlchemy `comparator_factory`:** Exposed `Vector.comparator_factory` on `EmbeddingVectorType` so native `embedding <=> query` HNSW index queries compile and execute on PostgreSQL instead of raising `TDComparator` `AttributeError`.
3. **`psycopg3` Supavisor transaction pooling:** Fixed `prepare_threshold` from `0` (which in `psycopg3` *prepares on the 1st call!*) to **`None`** (truly disables prepared statements), eliminating `InvalidSqlStatementName: prepared statement "_pg3_*" does not exist`.
4. **Embedding similarity calibration:** Lowered default `MIN_SIMILARITY_SCORE` from `0.35` → **`0.20`** based on real `text-embedding-3-small` resume cosine scores (`0.15–0.34`), and added an overview-query fallback for broad document meta-questions.
5. **Multilingual STT & Hindi idioms:** Anchored Hindi STT with Devanagari seed prompting to prevent Urdu/Perso-Arabic output, updated `translate_hi_to_en.md` for Indian Hindi idioms (e.g., `"सवाल लगाए हैं"` = *solved problems*), suppressed misleading source citations under refusals, and short-circuited redundant refusal translations.
6. **UI & timezone fixes:** Tagged naive SQLite timestamps as UTC `Z` for accurate local browser time display and restricted the `Voice` mic badge strictly to user voice messages.

---

## Screenshots

All screenshots are sanitized (no credentials, API keys, PII, or health documents) and stored under `docs/architecture/screenshots/`:

| v2 Login Screen | v2 Authenticated Workspace (`/app`) |
|---|---|
| ![v2 Login Screen](docs/architecture/screenshots/v2_login_screen.png) | ![v2 Workspace](docs/architecture/screenshots/v2_workspace_screen.png) |

<details>
<summary>Legacy v1 reference screenshots (<code>ML_Book.pdf</code>)</summary>

| Upload | Summary Loading |
|---|---|
| ![Legacy v1 Upload](docs/architecture/screenshots/legacy_v1_upload.png) | ![Legacy v1 Summary Loading](docs/architecture/screenshots/legacy_v1_summary_loading.png) |

| Summary Output | Chat |
|---|---|
| ![Legacy v1 Summary Output](docs/architecture/screenshots/legacy_v1_summary_output.png) | ![Legacy v1 Chat](docs/architecture/screenshots/legacy_v1_chat.png) |

</details>

---

## Author & License

**Adarsh Singh** — Technocrat · ML & Systems Builder  
Building modular, production-oriented AI systems with engineering discipline.

Licensed under the terms in [LICENSE](LICENSE).
