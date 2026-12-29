#!/usr/bin/env bash
# Generate a minimal, ready-to-run `.env` for self-hosting Myntos with Docker Compose.
# Never overwrites an existing `.env` file.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/.env"

usage() {
  cat <<'USAGE'
Usage: ./scripts/init-selfhost.sh [--behind-proxy] [SITE_URL]

Generate a minimal `.env` with a random PostgreSQL password and 6 dedicated
Fernet encryption keys for self-hosting Myntos with Docker Compose.

Examples:
  ./scripts/init-selfhost.sh
      Local HTTP stack on http://localhost:8080 (ENVIRONMENT=development).

  ./scripts/init-selfhost.sh http://192.168.1.50:9090
      LAN HTTP stack on port 9090 (ENVIRONMENT=development).

  ./scripts/init-selfhost.sh https://regnskap.example.no
      Direct public HTTPS with automatic Let's Encrypt via Caddy on ports 80/443
      (enables docker-compose.https.yml via COMPOSE_FILE; no manual YAML edits).

  ./scripts/init-selfhost.sh --behind-proxy https://regnskap.example.no
      Production HTTPS behind an existing host reverse proxy (Nginx, Traefik,
      or host Caddy); binds Docker Caddy to 127.0.0.1:8080.
USAGE
}

BEHIND_PROXY=0
SITE_URL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --behind-proxy)
      BEHIND_PROXY=1
      shift
      ;;
    -*)
      echo "ERROR: Unknown option '$1'. Run with --help for usage." >&2
      exit 1
      ;;
    *)
      if [[ -n "${SITE_URL}" ]]; then
        echo "ERROR: Unexpected extra argument '$1'. Run with --help for usage." >&2
        exit 1
      fi
      SITE_URL="$1"
      shift
      ;;
  esac
done

SITE_URL="${SITE_URL:-http://localhost:8080}"
SITE_URL="${SITE_URL%/}"

if [[ -e "${ENV_FILE}" || -L "${ENV_FILE}" ]]; then
  echo "ERROR: ${ENV_FILE} already exists. Refusing to overwrite it." >&2
  echo "Delete or move .env first if you want to regenerate a fresh config." >&2
  exit 1
fi

gen_hex() {
  local bytes="$1"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "${bytes}" | tr -d '\r\n'
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets, sys; print(secrets.token_hex(int(sys.argv[1])))' "${bytes}"
  else
    echo "ERROR: openssl or python3 is required to generate random secrets." >&2
    exit 1
  fi
}

gen_fernet() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand 32 | base64 | tr '+/' '-_' | tr -d '\r\n'
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
  else
    echo "ERROR: openssl or python3 is required to generate Fernet keys." >&2
    exit 1
  fi
}

if [[ ! "${SITE_URL}" =~ ^(https?)://([A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?)(:([0-9]+))?$ ]] || [[ "${SITE_URL}" == *".."* ]]; then
  echo "ERROR: SITE_URL must be a bare http:// or https:// origin without a path (e.g. https://regnskap.example.no)." >&2
  exit 1
fi

SCHEME="${BASH_REMATCH[1]}"
HOST="${BASH_REMATCH[2]}"
EXPLICIT_PORT="${BASH_REMATCH[5]:-}"

if [[ -n "${EXPLICIT_PORT}" ]]; then
  if [[ "${#EXPLICIT_PORT}" -gt 5 ]] || [[ "${EXPLICIT_PORT}" =~ ^0 ]] || [[ "${EXPLICIT_PORT}" -lt 1 ]] || [[ "${EXPLICIT_PORT}" -gt 65535 ]]; then
    echo "ERROR: Invalid port '${EXPLICIT_PORT}' in SITE_URL (must be 1-65535)." >&2
    exit 1
  fi
fi

# Strip redundant default ports so CORS_ORIGINS matches the browser Origin header.
if [[ "${SCHEME}" == "http" && "${EXPLICIT_PORT}" == "80" ]] || [[ "${SCHEME}" == "https" && "${EXPLICIT_PORT}" == "443" ]]; then
  SITE_URL="${SCHEME}://${HOST}"
  EXPLICIT_PORT=""
fi

HOST_LOWER="$(printf '%s' "${HOST}" | tr '[:upper:]' '[:lower:]')"
IS_LOOPBACK=0
if [[ "${HOST_LOWER}" == "localhost" || "${HOST_LOWER}" == 127.* || "${HOST_LOWER}" == "0.0.0.0" || "${HOST_LOWER}" == *.localhost ]]; then
  IS_LOOPBACK=1
fi
if [[ "${SCHEME}" == "https" ]]; then
  if [[ "${IS_LOOPBACK}" -eq 1 ]]; then
    echo "ERROR: Production HTTPS mode rejects loopback origins (${HOST}). Use http://localhost:8080 for local testing or a real domain for HTTPS." >&2
    exit 1
  fi
  ENVIRONMENT="production"
  if [[ "${BEHIND_PROXY}" -eq 1 ]]; then
    SITE_ADDRESS=":80"
    HTTP_PORT="8080"
    BIND_IP="127.0.0.1"
    COMPOSE_FILE_LINE=""
  else
    if [[ -n "${EXPLICIT_PORT}" ]]; then
      echo "ERROR: Direct Let's Encrypt HTTPS requires standard ports 80 and 443. For custom HTTPS ports, terminate TLS on a host reverse proxy and pass --behind-proxy." >&2
      exit 1
    fi
    SITE_ADDRESS="${HOST}"
    HTTP_PORT="80"
    BIND_IP="0.0.0.0"
    COMPOSE_FILE_LINE="COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml"
  fi
else
  if [[ "${BEHIND_PROXY}" -eq 1 ]]; then
    echo "ERROR: --behind-proxy requires an https:// SITE_URL (e.g. --behind-proxy https://regnskap.example.no)." >&2
    exit 1
  fi
  ENVIRONMENT="development"
  SITE_ADDRESS=":80"
  HTTP_PORT="${EXPLICIT_PORT:-80}"
  if [[ "${IS_LOOPBACK}" -eq 1 && "${HOST_LOWER}" != "0.0.0.0" ]]; then
    BIND_IP="127.0.0.1"
  else
    BIND_IP="0.0.0.0"
  fi
  COMPOSE_FILE_LINE=""
fi

DB_PASSWORD="$(gen_hex 24)"
TOTP_KEY="$(gen_fernet)"
GOV_KEY="$(gen_fernet)"
PAYROLL_KEY="$(gen_fernet)"
STORAGE_KEY="$(gen_fernet)"
DATA_KEY="$(gen_fernet)"
WEBHOOK_KEY="$(gen_fernet)"

RAW_UID="$(id -u)"
RAW_GID="$(id -g)"
if [[ "${RAW_UID}" -eq 0 && "${SUDO_UID:-}" =~ ^[0-9]+$ && "${SUDO_GID:-}" =~ ^[0-9]+$ ]]; then
  RAW_UID="${SUDO_UID}"
  RAW_GID="${SUDO_GID}"
fi

HOST_UID="${RAW_UID}"
HOST_GID="${RAW_GID}"
# System UIDs/GIDs (<1000, especially root=0) and 65534 (nobody/nogroup) collide
# with existing accounts in python:3.12-slim-bookworm during groupadd/useradd.
if [[ "${HOST_UID}" -lt 1000 || "${HOST_UID}" -eq 65534 ]]; then
  HOST_UID=1000
fi
if [[ "${HOST_GID}" -lt 1000 || "${HOST_GID}" -eq 65534 ]]; then
  HOST_GID=1000
fi

umask 077
set -o noclobber
mkdir -p "${ROOT_DIR}/data/bilag" "${ROOT_DIR}/data/working" "${ROOT_DIR}/secrets"
if [[ "$(id -u)" -eq 0 ]]; then
  chown -R "${HOST_UID}:${HOST_GID}" "${ROOT_DIR}/data" "${ROOT_DIR}/secrets"
elif [[ "${RAW_UID}" -ne "${HOST_UID}" ]]; then
  echo "NOTE: Your host UID (${RAW_UID}) is mapped to container UID ${HOST_UID}; ensure ./data is writable by UID ${HOST_UID} on Linux." >&2
fi

cat > "${ENV_FILE}" <<EOF
# Minimal self-hosted Myntos configuration (generated by scripts/init-selfhost.sh)
# Full reference of optional integrations (SMTP, EEA doc mail, R2/S3, OAuth,
# Maskinporten, Peppol, ZTL): see .env.example and docs/self-hosting.md

ENVIRONMENT=${ENVIRONMENT}
LOG_LEVEL=INFO
${COMPOSE_FILE_LINE}

# --- Database (used by docker-compose.yml) ---
# Keep POSTGRES_PASSWORD alphanumeric/hex (avoid unescaped '@', ':', '/', '#', '?', '%').
POSTGRES_DB=myntos
POSTGRES_USER=myntos
POSTGRES_PASSWORD=${DB_PASSWORD}
# Override POSTGRES_PORT if host port 5432 is already in use by another PostgreSQL instance.
# POSTGRES_PORT=5432
DATABASE_URL=postgresql+asyncpg://myntos:${DB_PASSWORD}@127.0.0.1:5432/myntos

# --- Public URL & Caddy ---
FRONTEND_BASE_URL=${SITE_URL}
CORS_ORIGINS=["${SITE_URL}"]
MYNTOS_SITE_ADDRESS=${SITE_ADDRESS}
MYNTOS_BIND_IP=${BIND_IP}
MYNTOS_HTTP_PORT=${HTTP_PORT}

# --- Storage (local disk mounted at ./data in Docker) ---
MYNTOS_UID=${HOST_UID}
MYNTOS_GID=${HOST_GID}
STORAGE_BACKEND=local
LOCAL_STORAGE_PATH=./data/bilag
LOCAL_WORKING_PATH=./data/working

# --- Encryption keys (Fernet, 32-byte urlsafe base64) ---
# Dedicated keys for 2FA (TOTP), ID-porten tokens, payroll fødselsnummer,
# stored bilag blobs, encrypted database columns, and outbound webhook secrets.
# Keep a secure backup of these keys alongside your PostgreSQL and ./data/bilag backups!
TOTP_ENCRYPTION_KEY=${TOTP_KEY}
GOVERNMENT_TOKEN_KEY=${GOV_KEY}
PAYROLL_PII_ENCRYPTION_KEY=${PAYROLL_KEY}
STORAGE_ENCRYPTION_KEY=${STORAGE_KEY}
STORAGE_ENCRYPTION_REQUIRED=true
DATA_ENCRYPTION_KEY=${DATA_KEY}
DATA_ENCRYPTION_REQUIRED=true
WEBHOOK_ENCRYPTION_KEY=${WEBHOOK_KEY}

# --- Optional: operator console (/drift/) ---
# Generate an operator key inside the backend container, paste OPERATOR_KEY_SHA256
# here, then reload the container with 'docker compose up -d backend':
#   docker compose exec backend python -m myntos.auth.operator
# OPERATOR_KEY_SHA256=

# --- Optional: account email (verification, password reset, invitations) ---
# SMTP_HOST=
# SMTP_PORT=587
# SMTP_USERNAME=
# SMTP_PASSWORD=
# SMTP_TLS_MODE=starttls
# MAIL_FROM=

# --- Optional: EEA document email (invoices, quotes, reminders, payslips) ---
# Separate from account SMTP so accounting documents only travel via an EEA relay.
# EEA_DOC_MAIL_SMTP_HOST=
# EEA_DOC_MAIL_SMTP_PORT=587
# EEA_DOC_MAIL_SMTP_USERNAME=
# EEA_DOC_MAIL_SMTP_PASSWORD=
# EEA_DOC_MAIL_SMTP_FROM=
# EEA_DOC_MAIL_SMTP_USE_TLS=true
EOF

if [[ "$(id -u)" -eq 0 && "${SUDO_UID:-}" =~ ^[0-9]+$ && "${SUDO_GID:-}" =~ ^[0-9]+$ ]]; then
  chown "${SUDO_UID}:${SUDO_GID}" "${ENV_FILE}"
fi

echo "Created ${ENV_FILE} for ${SITE_URL} (ENVIRONMENT=${ENVIRONMENT})."
echo ""
echo "Next steps:"
if [[ "${ENVIRONMENT}" == "production" && "${BEHIND_PROXY}" -eq 0 ]]; then
  echo "  1. Ensure DNS A/AAAA for ${HOST} points to this server and ports 80 & 443 are open."
  echo "  2. Start Myntos:  docker compose up -d --build"
  echo "  3. Open:          ${SITE_URL}"
elif [[ "${ENVIRONMENT}" == "production" && "${BEHIND_PROXY}" -eq 1 ]]; then
  echo "  1. Start Myntos:  docker compose up -d --build"
  echo "  2. Proxy ${SITE_URL} from your host reverse proxy to http://127.0.0.1:${HTTP_PORT}"
  echo "     (forwarding Host, X-Forwarded-For, and X-Forwarded-Proto: https)."
  echo "  3. Open:          ${SITE_URL}"
else
  echo "  1. Start Myntos:  docker compose up -d --build"
  echo "  2. Open:          ${SITE_URL}"
fi
echo ""
echo "IMPORTANT: Back up .env (encryption keys), PostgreSQL, and ./data/bilag together."
