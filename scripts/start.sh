#!/usr/bin/env bash
# Builds and starts the whole stack with Docker Compose, waits for the API, then makes sure the first Super Admin exists (no demo data).
#   bash scripts/start.sh
# Web app: port 5173 · API: port 8000 (/readyz, /api/docs)
# Services: postgres, redis, backend (runs Alembic migrations on start), worker, beat, frontend.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo; echo "ERROR: $*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. Docker available?
if ! command -v docker >/dev/null 2>&1; then
  if [ -f /etc/alpine-release ] || [ -n "${CODESPACES:-}" ]; then
    fail "Docker is not installed in this container. This usually means GitHub Codespaces fell back to a
recovery container because the dev container failed to build. Open the Command Palette (F1) and run
'Codespaces: View Creation Log' to see why, then 'Codespaces: Rebuild Container' (or 'Full Rebuild Container').
The repository's .devcontainer uses mcr.microsoft.com/devcontainers/universal, which includes Docker."
  fi
  fail "Docker is not installed. Install Docker Desktop / Docker Engine (with Compose v2) and retry."
fi
if docker compose version >/dev/null 2>&1; then
  compose() { docker compose "$@"; }
elif command -v docker-compose >/dev/null 2>&1; then
  compose() { docker-compose "$@"; }
else
  fail "Docker Compose v2 is not available ('docker compose version' failed)."
fi

# ---------------------------------------------------------------- 2. Docker daemon reachable?
# In Codespaces the daemon is started by the image entrypoint and may need a few seconds after container start.
echo "==> Waiting for the Docker daemon…"
daemon=0
for _ in $(seq 1 90); do
  if docker info >/dev/null 2>&1; then daemon=1; break; fi
  sleep 2
done
if [ "$daemon" != 1 ]; then
  docker info 2>&1 | tail -5 >&2 || true
  fail "The Docker daemon did not start within 3 minutes. In Codespaces: run 'Codespaces: Rebuild Container'.
Locally: start Docker Desktop / 'sudo systemctl start docker'."
fi
echo "    Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '?') · $(docker compose version --short 2>/dev/null || echo compose)"

# ---------------------------------------------------------------- 3. .env (writes disabled)
bash scripts/create-env.sh
if grep -qE '^GOOGLE_ADS_WRITES_ENABLED=true' .env; then
  echo "WARNING: .env sets GOOGLE_ADS_WRITES_ENABLED=true. The app is meant to run with real writes disabled." >&2
fi

# ---------------------------------------------------------------- 3b. Pre-download the Python packages on this machine
# Inside `docker build` the connection to PyPI can be far slower than this machine's own (seen in Codespaces: the build stalled for
# minutes, while the same download here took seconds). Fetching the locked, hash-checked wheels into backend/wheelhouse first lets
# the image build install offline. Files already there are reused. Not fatal: if it fails, the build downloads them itself.
if command -v make >/dev/null 2>&1 && python3 -m pip --version >/dev/null 2>&1; then
  echo "==> Pre-downloading the locked Python packages into backend/wheelhouse…"
  if make --no-print-directory wheelhouse >/tmp/wheelhouse.log 2>&1; then
    echo "    done ($(find backend/wheelhouse -maxdepth 1 -type f ! -name README.md | wc -l | tr -d ' ') files)"
  else
    tail -5 /tmp/wheelhouse.log >&2 || true
    echo "    WARNING: pre-download failed (log: /tmp/wheelhouse.log); the image build will download the packages itself." >&2
  fi
fi

# ---------------------------------------------------------------- 4. Build + start the six services
echo "==> Building and starting containers (first run takes several minutes)…"
compose up --build -d

# ---------------------------------------------------------------- 5. API health (migrations run before the API starts)
echo "==> Waiting for the API to become ready (migrations run first)…"
ready=0
for _ in $(seq 1 150); do
  if curl -fsS http://localhost:8000/readyz >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
if [ "$ready" != 1 ]; then
  echo "API did not become ready. Service status and last backend logs:" >&2
  compose ps >&2 || true
  compose logs --tail=100 backend >&2 || true
  fail "Backend not ready. Re-run 'bash scripts/start.sh' (Postgres may still have been starting)."
fi
curl -fsS http://localhost:8000/readyz; echo

# ---------------------------------------------------------------- 6. First administrator (idempotent, no data is created)
admin_email="$(grep -E '^BOOTSTRAP_ADMIN_EMAIL=' .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"'"'"' ' || true)"
if [ -n "$admin_email" ]; then
  echo "==> Making sure $admin_email is a Super Admin…"
  compose exec -T backend python -m app.cli create-super-admin "$admin_email"
else
  echo "==> No BOOTSTRAP_ADMIN_EMAIL in .env. Create the first Super Admin with:"
  echo "      docker compose exec backend python -m app.cli create-super-admin you@example.com"
fi

echo
compose ps
echo
echo "==> Configuration check (prints no secret values; warnings do not stop the start-up)…"
compose exec -T backend python -m app.cli check-env --brief || echo "    ^ fix the errors above, or run: bash scripts/check-env.sh"
echo
echo "Ready. Open the forwarded port 5173 (Ports tab → globe icon), sign in, then open Integrations to connect Google Ads, Groq and the rest."
echo "The app starts EMPTY: no demo data exists. Features that need an integration say so until you configure it. Google Ads writes are disabled."
