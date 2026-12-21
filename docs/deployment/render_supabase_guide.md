# DocuMind AI v2 — Render + Supabase Zero-Cost Deployment Guide

This guide deploys DocuMind AI v2 at **₹0 cloud hosting cost** using:

- **One Render Free Web Service** (Option B: single origin serving compiled React SPA + FastAPI)
- **Supabase Free PostgreSQL + `pgvector`** (via **IPv4 Supavisor Shared Pooler**)
- **Supabase Free Private Storage** (server-side service-role access only)

> **Important:** OpenAI API usage (`gpt-4o-mini`, `text-embedding-3-small`, optional `gpt-4o-mini-transcribe`) is a **separate paid API expense** billed directly by OpenAI — it is **not** included in the ₹0 hosting tier.

---

## 1. Free-Tier Limits & Operational Expectations

Verify current limits in the vendor dashboards before relying on them; free tiers may change.

| Platform | Typical Free Limits | Practical Impact |
|---|---|---|
| **Render Free Web Service** | 512 MB RAM, 0.1 CPU, spins down after ~15 min idle, ephemeral filesystem | First request after sleep takes **20–50s** (cold start banner handles this). Single Uvicorn worker (`--workers 1`) avoids OOM. Never store user files on local disk. |
| **Supabase Free PostgreSQL** | ~500 MB database storage, pauses after ~7 days of inactivity, no automated backups | Keep `DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2`, `DB_PREPARE_THRESHOLD=0`. Run periodic manual `pg_dump` backups via `scripts/backup_db.sh`. |
| **Supabase Free Storage** | ~1 GB file storage, private buckets supported | App enforces `MAX_DOCS_PER_USER=10`, `MAX_FILE_SIZE_MB=10`, `MAX_TOTAL_STORAGE_MB_PER_USER=100`, `GLOBAL_STORAGE_WARNING_MB=800`. |
| **External OpenAI API** | Pay-as-you-go token / audio pricing | LLM responses are hard-capped at `2,000` input + `600` output tokens per request. Voice STT is optional and only called when users record/upload audio. |

---

## 2. Supabase Setup

1. Create a new Supabase project (Free tier) in a region closest to your Render service (e.g., Singapore `ap-southeast-1` or Frankfurt `eu-central-1`).
2. **Enable `pgvector`** in SQL Editor:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
3. **Copy the IPv4 Supavisor Shared Pooler connection string** (Render Free does not reliably route direct IPv6-only DB hosts):
   - Dashboard → **Connect** → **Session pooler** or **Transaction pooler** (port `6543`).
   - Change prefix from `postgresql://` to `postgresql+psycopg://`.
   - Example:
     ```
     postgresql+psycopg://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres
     ```
   - Keep `DB_PREPARE_THRESHOLD=0` when using Supavisor transaction pooling (`6543`).
4. **Create a PRIVATE Storage bucket:**
   - Storage → New bucket → name `documind-documents` → **Public bucket: OFF**.
   - Never expose `SUPABASE_SERVICE_ROLE_KEY` to React or commit it to Git.
5. **Run Alembic migrations once from a trusted machine (or one-off CI/shell job):**
   ```bash
   DATABASE_URL="postgresql+psycopg://..." alembic -c backend/alembic.ini upgrade head
   ```
6. **Initialize LangGraph checkpointer tables once on PostgreSQL:**
   ```bash
   DATABASE_URL="postgresql+psycopg://..." python -c "from backend.documind.core.config import get_settings; from backend.documind.db.checkpointer import open_checkpointer; \
   with open_checkpointer(get_settings(), run_setup=True): pass"
   ```

---

## 3. Render Deployment (Single Web Service — Option B)

> **Build strategy:** No local Docker installation or local Docker build is required. Render builds `Dockerfile.v2` directly from GitHub and prints explicit build-log verification for Tesseract (`eng` + `hin`) and `tiktoken` (`o200k_base` + `cl100k_base`). PostgreSQL/`pgvector` integration tests run in GitHub Actions (`.github/workflows/ci.yml`) using `pgvector/pgvector:pg16`.

1. Push the approved branch (e.g., `v2-upgrade`) to GitHub (confirm `.env`, `node_modules/`, `frontend/dist/`, and `*.db` are **not** committed) and verify GitHub Actions passes all jobs including `pgvector/pgvector:pg16` integration tests.
2. In Render → **New → Blueprint** (reads [render.yaml](../../render.yaml)) or **New → Web Service → Docker**:
   - **Plan:** `Free`
   - **Dockerfile Path:** `./Dockerfile.v2`
   - **Health Check Path:** `/api/v1/health`
3. Set the `sync: false` secrets in Render's **Environment** tab:
   - `PUBLIC_BASE_URL` → `https://<your-service>.onrender.com` (exact origin, no trailing slash)
   - `DATABASE_URL` → Supabase IPv4 Supavisor pooler URI (`postgresql+psycopg://...`)
   - `SUPABASE_URL` → `https://<project-ref>.supabase.co`
   - `SUPABASE_SERVICE_ROLE_KEY` → Supabase service-role secret
   - `OPENAI_API_KEY` → Your OpenAI API key
4. Leave `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, `COOKIE_DOMAIN=` (empty = host-only cookie; custom domains work later just by updating `PUBLIC_BASE_URL`).
5. Trigger the manual deploy (remember `autoDeploy: false` in `render.yaml` until you approve automatic deploys).

---

## 4. Post-Deploy Verification Checklist

1. `GET https://<service>/api/v1/health` → `200 OK`, `status: "healthy"`.
2. `GET https://<service>/api/v1/health/ready` → `200 OK`, `status: "ready"` (confirms PostgreSQL + `pgvector` extension!).
3. `GET https://<service>/api/v1/does-not-exist` → JSON `404` (NOT HTML fallback).
4. Open `/login` in browser → register account → verify session cookie is `HttpOnly`, `Secure`, `SameSite=Lax` and `localStorage` / `sessionStorage` have **zero** tokens.
5. Refresh `/app` → stays signed in.
6. Upload a text PDF and a scanned Hindi/English PDF → verify `COMPLETED` / `PARTIALLY_PROCESSED` OCR reporting and private Supabase Storage download.
7. Run a streamed English query and a Hindi/Hinglish voice query (confirm editable transcript before submit).
8. Log out → verify `/app` redirects back to `/login`.

---

## 5. Backups, Reconciliation & Pruning (Free-Tier Recovery)

Because Supabase Free has **no automated daily backups or point-in-time recovery**, use the included dry-run-by-default scripts:

- **PostgreSQL backup:**
  ```bash
  DATABASE_URL="postgresql+psycopg://..." ./scripts/backup_db.sh            # dry-run
  DATABASE_URL="postgresql+psycopg://..." ./scripts/backup_db.sh --execute  # writes ./backups/documind_<ts>.dump (chmod 600)
  ```
- **Single-user JSON export:**
  ```bash
  python scripts/export_user_data.py --email you@example.com --output export.json
  ```
- **Storage reconciliation** (cleans only `DELETED` tombstones when `--execute` is passed; reports missing active files):
  ```bash
  python scripts/reconcile_storage.py            # dry-run
  python scripts/reconcile_storage.py --execute  # removes lingering DELETED tombstone blobs only
  ```
- **Controlled LangGraph checkpoint retention** (preserves latest checkpoint, recent window, ancestor chains, incomplete executions, and active processing locks):
  ```bash
  python scripts/prune_checkpoints.py --keep-recent 5            # dry-run
  python scripts/prune_checkpoints.py --keep-recent 5 --execute  # prunes safe candidates only
  ```

> **Free-tier recovery limitation:** Backups are only as fresh as your last manual `backup_db.sh --execute` run, and Supabase Storage files must be backed up separately (e.g., manual bucket download) because `pg_dump` captures metadata and embeddings, not raw object-store bytes.
