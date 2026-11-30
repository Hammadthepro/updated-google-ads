#!/usr/bin/env bash
# Creates a local .env from .env.example (Google Ads writes disabled) with a random APP_SECRET_KEY and TOKEN_ENCRYPTION_KEY.
# Never overwrites an existing .env. The .env file is git-ignored.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  echo ".env already exists — leaving it unchanged."
  exit 0
fi
cp .env.example .env
if command -v python3 >/dev/null 2>&1; then
  secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
elif command -v openssl >/dev/null 2>&1; then
  secret="$(openssl rand -hex 32)"
else
  secret="$(head -c 48 /dev/urandom | od -An -tx1 | tr -d ' \n')"
fi
sed -i "s|^APP_SECRET_KEY=$|APP_SECRET_KEY=${secret}|" .env
# A separate key for the integration credentials stored in the database (Fernet: 32 random bytes, URL-safe base64). Without it the
# key is derived from APP_SECRET_KEY, so rotating the session secret later would make every stored credential unreadable.
# Only a NEW .env gets one: an existing .env is never touched, so credentials already encrypted under it stay readable.
if command -v python3 >/dev/null 2>&1; then
  enc_key="$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
else
  enc_key="$(openssl rand -base64 32 | tr '+/' '-_')"
fi
sed -i "s|^TOKEN_ENCRYPTION_KEY=$|TOKEN_ENCRYPTION_KEY=${enc_key}|" .env
echo "Created .env (GOOGLE_ADS_WRITES_ENABLED=false) with random APP_SECRET_KEY and TOKEN_ENCRYPTION_KEY."
echo "Back up TOKEN_ENCRYPTION_KEY: stored integration credentials cannot be decrypted without it."
