#!/usr/bin/env bash
# Live verification from a Codespace (see docs/LIVE_VERIFICATION.md). Read-only toward the websites and Google Ads.
#   scripts/verify-live.sh db-check   which database the containers use (run this first; never restart onto production)
#   scripts/verify-live.sh websites   extraction acceptance checks on napollo.net, softwaredeveloperspro.com and clean-leash.dog
#   scripts/verify-live.sh mcc        MCC report: refresh the hierarchy, read-only sync, checks for every eligible account
set -u
cd "$(dirname "$0")/.."
DC="docker compose"

db_target() {
  local url
  url=$(grep -E '^COMPOSE_DATABASE_URL=' .env 2>/dev/null | tail -1 | cut -d= -f2-)
  echo "${url:-bundled postgres (postgres:5432/google_ads_agent)}" | sed -E 's#(://[^:/@]+):[^@]*@#\1:***@#'
}

case "${1:-}" in
  db-check)
    t=$(db_target)
    echo "Containers use: $t"
    if echo "$t" | grep -qiE 'supabase|pooler'; then
      echo "STOP: this is a Supabase database. The backend container runs 'alembic upgrade head' when it starts, which would apply"
      echo "the pending migrations (up to 0022) there. Do not restart or rebuild the backend until the owner approves applying them to that database,"
      echo "or point COMPOSE_DATABASE_URL at a non-production database (or remove it to use the bundled Postgres)."
      exit 2
    fi
    echo "OK: not a Supabase database. Restarting the backend applies the pending migrations (up to 0022) to this database only."
    ;;
  websites)
    rc=0
    $DC exec -T backend python -m app.cli website-preview https://napollo.net/ --check --expect-name "Napollo" || rc=1
    echo "------------------------------------------------------------------------"
    $DC exec -T backend python -m app.cli website-preview https://softwaredeveloperspro.com/ --check --expect-name "Software Developers Pro" || rc=1
    echo "------------------------------------------------------------------------"
    $DC exec -T backend python -m app.cli website-preview https://clean-leash.dog/ --check || rc=1   # e-commerce: business model, store, forms
    exit $rc
    ;;
  mcc)
    $DC exec -T backend python -m app.cli mcc-report --refresh --sync
    ;;
  *)
    sed -n 2,6p "$0"; exit 1 ;;
esac
