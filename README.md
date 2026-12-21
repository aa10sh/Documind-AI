# DocuMind AI v2

Modular, persistent, multilingual (**English, Hindi & Hinglish**) Agentic RAG application built with **React + TypeScript + Vite**, **FastAPI**, **LangGraph**, **PostgreSQL + `pgvector`**, and **private Supabase Storage**, designed for **₹0 cloud hosting** (single Render Free Web Service + Supabase Free).

> **Legacy preservation:** The original v1 backend (`backend/app.py`, `backend/api/`, `backend/rag/`, `backend/services/`, `backend/utils/`, `requirements.txt`, `docker-compose.yml`, `Dockerfile`) remains intact in the repo until live cutover approval. The original frontend is archived at `docs/legacy_frontend/`.

---

## 1. Architecture Overview

```text
Browser (React 18 + TypeScript + Vite + React Router 7.18.8)
   │  Same-origin HTTPS · HttpOnly cookie · In-memory X-CSRF-Token · SSE
   ▼
Single Render Free Web Service (Dockerfile.v2 — Option B)
   ├── Serves compiled React SPA (/, /login, /register, /app, /assets/*)
   └── FastAPI v2 (backend/documind/)
        ├── Auth & Sessions (Argon2id + SHA-256 hashed opaque DB sessions + CSRF + Origin)
        ├── Document Pipeline (Validation → PyMuPDF → Tesseract eng+hin OCR → Token Chunker)
        ├── AI Core (9 prompt files · 2,000-token hard input budget · 600-token output cap)
        ├── LangGraph Workflows (Chat + SSE Streaming + Map-Reduce Summary)
        ├── Multilingual Voice STT (EN / HI / Hinglish, editable transcript before submit)
        └── Repositories (Auth, Conversation, Document, Vector)
             │                                  │
             ▼                                  ▼
Supabase Free PostgreSQL + pgvector      Supabase Free Storage (PRIVATE)
(IPv4 Supavisor pooler · port 6543)      (Original files · service-role server-side only)
Users · Sessions · Threads (1–3) ·
Messages · Summaries · Documents ·
Chunks/Vectors (1536-dim) · Checkpoints
```

---

## 2. Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | React 18, TypeScript 5.7, Vite 6, React Router `7.18.8`, Lucide Icons |
| **Backend** | Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Loguru |
| **AI Orchestration** | LangGraph, LangChain OpenAI, OpenAI (`gpt-4o-mini`, `text-embedding-3-small` 1536-dim, optional `gpt-4o-mini-transcribe`), `tiktoken` (`o200k_base` / `cl100k_base`) |
| **Extraction & OCR** | PyMuPDF (`pymupdf`), `python-docx`, Tesseract OCR (`eng` + `hin`), disabled Vision adapter |
| **Database & Vectors** | SQLite (local lightweight dev/tests) · PostgreSQL 16 + `pgvector` (Docker CI & Supabase Free prod) |
| **File Storage** | Local filesystem (dev/tests) · Private Supabase Storage bucket (prod) |
| **Auth & Security** | Opaque DB-backed sessions, `HttpOnly; SameSite=Lax; Secure (prod)` cookies, Argon2id (`pwdlib`), synchronizer CSRF (`X-CSRF-Token`), strict `Origin` check |
| **CI & Packaging** | GitHub Actions (`.github/workflows/ci.yml`), multi-stage `Dockerfile.v2`, `render.yaml` |

---

## 3. Multilingual & Voice Workflow

- **English (`en`)**: Audio → STT → editable transcript → user submits → embedding → retrieval → 2,000-token context builder → streamed EN response with inline `[filename, p. N]` citations.
- **Hindi (`hi`) & Hinglish (`mixed_hi_en`)**: Audio → STT (preserves natural code-switching & technical terms) → editable transcript → user submits → language detection → HI/Hinglish → EN translation → retrieval → 2,000-token context builder → EN draft → EN → HI translation (with honest progress stage, not fake streaming) → final response persisted.
- Raw audio is processed in temporary files only and deleted on success, failure, or cancellation.
- **No browser TTS** is included in the current scope.

---

## 4. Key Engineering Safeguards

- **Hard 2,000-token input budget** (+ separate `600`-token output cap) counting the assembled message payload with `tiktoken`, priority-based sentence-safe truncation, and headroom reallocation.
- **Three persistent chat threads per user** enforced by PostgreSQL `UNIQUE(user_id, slot_number)` and `CHECK (slot_number BETWEEN 1 AND 3)`.
- **Shared document workspace** with optional per-thread document filters.
- **Cross-process DB-backed job claiming** (`pg_try_advisory_xact_lock` on PostgreSQL; global limit `1` takes precedence over per-user limit `2`), stale-job recovery, and SHA-256 per-user deduplication.
- **Document lifecycle states:** `UPLOADED`, `PROCESSING`, `COMPLETED`, `PARTIALLY_PROCESSED`, `FAILED`, `DELETED` (tombstone retention + historical chat citations marked `document_deleted=true`).
- **SSE streaming + idempotency:** `POST /api/v1/threads/{thread_id}/messages/stream` emits `progress`, `token`, `citation`, `completed`, and `error` events; REST fallback remains available.

---

## 5. Local Development Setup

### Prerequisites
- Python **3.11**
- Node.js **22.14+** (LTS)
- Optional: Docker Desktop (for local PostgreSQL + `pgvector`)
- Optional: Tesseract OCR with `eng` and `hin` data packs

### Backend
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r backend/requirements-dev.txt
cp .env.example backend/.env   # Fill in OPENAI_API_KEY for live AI calls

# Run Alembic migrations (SQLite default)
alembic -c backend/alembic.ini upgrade head

# Start FastAPI dev server
uvicorn backend.documind.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm ci
npm run dev      # http://localhost:5173 (proxies /api -> http://127.0.0.1:8000)
```

### Tests & Linting (zero real OpenAI API calls)
```bash
ruff check scripts backend/documind backend/alembic tests/unit tests/integration
pytest tests/unit tests/integration -v -rs
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

### Local PostgreSQL + `pgvector` Integration Tests
```bash
docker compose -f docker-compose.v2.yml up -d postgres
TEST_POSTGRES_URL="postgresql+psycopg://documind:documind_dev@localhost:5432/documind" \
  pytest tests/integration/test_pgvector_retrieval.py -v
```

---

## 6. Docker & Zero-Cost Deployment (Render + Supabase)

Build the single-origin v2 production image (keeps legacy `Dockerfile` untouched):
```bash
docker build -f Dockerfile.v2 -t documind-v2 .
docker run --rm -p 8000:8000 --env-file backend/.env documind-v2
```

For full step-by-step Render Blueprint (`render.yaml`), Supabase Supavisor IPv4 pooler, private bucket setup, Alembic migration, post-deploy checklist, and manual backup/pruning commands, see **[docs/deployment/render_supabase_guide.md](docs/deployment/render_supabase_guide.md)**.

---

## 7. Major API Endpoints (`/api/v1`)

| Group | Endpoints |
|---|---|
| **Health** | `GET /health`, `GET /health/ready` |
| **Auth** | `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `GET /auth/csrf` |
| **Workspace** | `GET /workspace/usage` |
| **Documents** | `GET /documents`, `POST /documents/upload`, `GET /documents/{id}`, `GET /documents/{id}/download`, `POST /documents/{id}/retry`, `POST /documents/{id}/summarize`, `DELETE /documents/{id}` |
| **Threads** | `GET /threads`, `POST /threads`, `PATCH /threads/{id}`, `POST /threads/{id}/reset`, `PUT /threads/{id}/filters`, `DELETE /threads/{id}` |
| **Chat / SSE** | `GET /threads/{id}/messages`, `POST /threads/{id}/messages`, `POST /threads/{id}/messages/stream` |
| **Voice** | `POST /voice/transcribe` (returns editable transcript + detected language; never auto-submits) |

---

## 8. Operations & Maintenance Scripts (Dry-Run by Default)

| Script | Purpose |
|---|---|
| `scripts/backup_db.sh` | Compressed `pg_dump` backup for Supabase Free PostgreSQL (add `--execute` to run) |
| `scripts/export_user_data.py` | Single-user workspace JSON export (excludes `password_hash` and secrets) |
| `scripts/reconcile_storage.py` | Reports missing active blobs & local orphans; `--execute` cleans `DELETED` tombstones only |
| `scripts/prune_checkpoints.py` | Controlled LangGraph retention preserving latest, window, parent chains, incomplete runs & active locks |

---

## 9. Costs, Quotas & Known Limitations

- **Hosting cost:** **₹0** (Render Free Web Service + Supabase Free PostgreSQL/Storage). Cold starts (~20–50s after idle) and Supabase ~7-day inactivity pauses are expected free-tier behavior.
- **External AI cost (separate):** OpenAI API usage (`gpt-4o-mini`, `text-embedding-3-small`, optional `gpt-4o-mini-transcribe`) is billed directly by OpenAI and is **not** free.
- **Default quotas:** `10 MB`/file, `10` docs/user, `100 MB` total/user, `15` OCR-eligible pages/doc, `3` threads/user, `2` concurrent jobs/user, `1` global concurrent job.
- **Known limitations:**
  - Non-WAV voice duration checks rely on the `10 MB` size cap (and `whisper-1` response metadata when used) to avoid adding `ffmpeg` to the 512 MB container.
  - Hinglish output defaults to natural Hindi (Devanagari) with English technical terms preserved; Roman-script Hinglish output is deferred.
  - `tiktoken` message-framing counts are a conservative local estimate, not a guarantee of server-side provider token accounting.
  - Live Supabase storage, PostgreSQL/`pgvector`, Tesseract OCR, and live OpenAI/Hinglish microphone checks must be run prior to public traffic.

---

## 10. Screenshots

Sanitized screenshots (no credentials, API keys, PII, or health documents) are stored under `docs/architecture/screenshots/`:

| v2 Login Screen | v2 Authenticated Workspace (`/app`) |
|---|---|
| ![v2 Login Screen](docs/architecture/screenshots/v2_login_screen.png) | ![v2 Workspace](docs/architecture/screenshots/v2_workspace_screen.png) |

Legacy v1 reference screenshots (`ML_Book.pdf`): `legacy_v1_upload.png`, `legacy_v1_summary_loading.png`, `legacy_v1_summary_output.png`, and `legacy_v1_chat.png`.

---

## License

See [LICENSE](LICENSE).
