#!/usr/bin/env bash
# =====================================================================
# DocuMind AI v2 — Manual PostgreSQL Backup Script (Dry-Run by Default)
#
# Creates a compressed custom-format pg_dump archive (.dump) suitable for
# manual off-site backups of Supabase Free PostgreSQL (no automated free backups).
#
# Usage:
#   DATABASE_URL="postgresql+psycopg://..." ./scripts/backup_db.sh
#   DATABASE_URL="postgresql+psycopg://..." ./scripts/backup_db.sh --execute
#   DATABASE_URL="..." ./scripts/backup_db.sh --execute --output-dir ./backups
# =====================================================================

set -euo pipefail

EXECUTE=false
OUTPUT_DIR="./backups"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --execute)
      EXECUTE=true
      shift
      ;;
    --dry-run)
      EXECUTE=false
      shift
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      if [[ -z "${OUTPUT_DIR}" ]]; then
        echo "ERROR: --output-dir requires a path." >&2
        exit 2
      fi
      shift 2
      ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "ERROR: DATABASE_URL environment variable is required." >&2
  exit 1
fi

# Normalize SQLAlchemy driver prefix to plain libpq URI for pg_dump.
LIBPQ_URL="${DATABASE_URL/#postgresql+psycopg:\/\//postgresql://}"
LIBPQ_URL="${LIBPQ_URL/#postgres:\/\//postgresql://}"

if [[ "${LIBPQ_URL}" != postgresql://* ]]; then
  echo "ERROR: backup_db.sh supports PostgreSQL URLs only (got non-PostgreSQL scheme)." >&2
  exit 1
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${OUTPUT_DIR}/documind_${TIMESTAMP}.dump"

echo "Mode: $( [[ "${EXECUTE}" == "true" ]] && echo "EXECUTE" || echo "DRY-RUN (no dump written)" )"
echo "Target file: ${BACKUP_FILE}"
echo "Command: pg_dump --format=custom --no-owner --no-acl --file=\"${BACKUP_FILE}\" \"<DATABASE_URL redacted>\""

if [[ "${EXECUTE}" != "true" ]]; then
  echo "Dry-run complete. Re-run with --execute to perform the backup."
  exit 0
fi

if ! command -v pg_dump >/dev/null 2>&1; then
  echo "ERROR: pg_dump is not installed on PATH." >&2
  exit 1
fi

mkdir -p "${OUTPUT_DIR}"
chmod 700 "${OUTPUT_DIR}" 2>/dev/null || true

pg_dump \
  --format=custom \
  --no-owner \
  --no-acl \
  --file="${BACKUP_FILE}" \
  "${LIBPQ_URL}"

chmod 600 "${BACKUP_FILE}" 2>/dev/null || true
echo "Backup created successfully: ${BACKUP_FILE}"
echo "Restore example: pg_restore --no-owner --no-acl --dbname=\"<TARGET_URL>\" \"${BACKUP_FILE}\""
