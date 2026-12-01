#!/usr/bin/env bash
# Creates .env from .env.example, or repairs an existing one, so the stack starts and can store credentials:
#   - fills in variables missing from .env (template values; existing values are never changed),
#   - generates APP_SECRET_KEY when blank or a development default,
#   - sets TOKEN_ENCRYPTION_KEY when blank or not a valid Fernet key (keeping credentials saved under the APP_SECRET_KEY-derived key
#     readable), and backs the previous file up to .env.backup-<timestamp> first.
# Details: scripts/ensure_env.py. Prints variable names only, never values. .env is git-ignored.
set -euo pipefail
cd "$(dirname "$0")/.."
if command -v python3 >/dev/null 2>&1; then
  exec python3 scripts/ensure_env.py
fi
# No Python: create a new .env only (an existing one cannot be checked without Python).
if [ -f .env ]; then
  echo ".env already exists and python3 is not available to check it — leaving it unchanged." >&2
  exit 0
fi
cp .env.example .env
chmod 600 .env
secret="$(openssl rand -hex 32)"
enc_key="$(openssl rand -base64 32 | tr '+/' '-_')"
sed -i "s|^APP_SECRET_KEY=$|APP_SECRET_KEY=${secret}|" .env
sed -i "s|^TOKEN_ENCRYPTION_KEY=$|TOKEN_ENCRYPTION_KEY=${enc_key}|" .env
echo "Created .env (GOOGLE_ADS_WRITES_ENABLED=false) with random APP_SECRET_KEY and TOKEN_ENCRYPTION_KEY."
echo "Back up TOKEN_ENCRYPTION_KEY: stored integration credentials cannot be decrypted without it."
