> **Note:** the app is real-integration-only (no mock mode, no demo users, no seed command). See [REAL_DATA_ONLY.md](REAL_DATA_ONLY.md).

# Deployment & Setup Guide

Production target: one Oracle Cloud VM running Docker Compose, a Supabase Postgres database, real SMTP, and Caddy for HTTPS.
Local development and a quick single-server trial use `docker-compose.yml` alone (section 1).

## 1. Local / trial start (no production safeguards)
```bash
cp .env.example .env     # or: bash scripts/create-env.sh  (generates APP_SECRET_KEY and TOKEN_ENCRYPTION_KEY)
docker compose up --build -d      # postgres, redis, backend (runs migrations), worker, beat, auth, mailpit, frontend
```
Open http://localhost:5173 and sign up (verification emails land in Mailpit, http://localhost:8025). The account whose email equals
`BOOTSTRAP_ADMIN_EMAIL` becomes the platform Super Admin. Development without Docker: see the `Makefile` (`make dev-backend`, `dev-worker`, `dev-beat`, `dev-frontend`).

## 2. Production deploy checklist (Oracle VM + Supabase)

The production stack is `docker-compose.yml` + `docker-compose.prod.yml`. The override forces `APP_ENV=production`, publishes **only**
Caddy (ports 80/443), does not start the bundled Postgres or Mailpit, and adds restart policies, health checks, log rotation and a Redis
append-only file. The backend, auth service, Redis and nginx are reachable only inside the Docker network.

### 2.1 One-time preparation (owner)
1. **VM**: Ubuntu with Docker Engine and Compose v2 >= 2.24 (the override uses `!reset` / `!override`). Open inbound TCP **80 and 443** in the Oracle
   VCN security list **and** in the VM firewall (Oracle Ubuntu images ship iptables rules that block them). Do not open 5432, 6379, 8000 or 3001.
2. **DNS**: an A record for your host name (e.g. `app.example.com`) pointing at the VM's public IP. Caddy cannot get a certificate until it resolves.
3. **Supabase**: Project Settings > Database: set the database password, then copy the **Session pooler** URL (port 5432) from Connect.
   Percent-encode special characters in the password (`@` -> `%40`).
4. **SMTP**: a real mail account (Resend, Postmark, SES, Google Workspace SMTP ...). Sign-up verification and password-reset emails cannot be sent without it, and the auth
   service refuses to start in production without `SMTP_HOST`.
5. **Google Cloud OAuth Web client** (one client serves sign-in and the Google Ads / GA4 / Search Console connections). Authorized redirect URIs:
   - `https://<your-domain>/api/auth/callback/google`
   - `https://<your-domain>/api/v1/integrations/google/callback`

   Enable the Google Ads API (and the GA4 / Search Console APIs you use) in that Cloud project.
6. **Creem** (only if you sell plans): live API key and webhook secret; webhook URL `https://<your-domain>/api/v1/billing/webhooks/creem`.

### 2.2 Configure `.env` on the VM
```bash
git clone <repo> && cd <repo>
bash scripts/create-env.sh        # creates .env with a random APP_SECRET_KEY and a valid TOKEN_ENCRYPTION_KEY; never prints them
chmod 600 .env                    # never commit it
```
Then edit `.env`. Required for production:

| Variable | Value |
|---|---|
| `APP_ENV` | `production` (also forced by the override) |
| `APP_URL` | `https://<your-domain>` (https, no trailing slash, not localhost); also Caddy's site address |
| `CORS_ORIGINS` | the same value as `APP_URL` |
| `SESSION_COOKIE_SECURE` | `true` |
| `APP_SECRET_KEY` | 32+ random characters (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `TOKEN_ENCRYPTION_KEY` | a Fernet key. **Back it up with the database**: losing or changing it makes every saved credential (Google, OpenRouter ...) unreadable |
| `BETTER_AUTH_SECRET` | optional; blank = `APP_SECRET_KEY`. If set: 32+ characters |
| `DATABASE_URL` and `COMPOSE_DATABASE_URL` | the Supabase Session pooler URL, `postgresql+psycopg://...?sslmode=require` (the containers read `COMPOSE_DATABASE_URL`) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | your mail server |
| `BOOTSTRAP_ADMIN_EMAIL` | the owner's email: the first account created with it becomes Super Admin |
| `GOOGLE_ADS_WRITES_ENABLED` | `false` until section 2.6 |
| `CELERY_TASK_ALWAYS_EAGER` | `false` (blank is fine) |

Optional: `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` (fallback; normally entered once on the Integrations page), `CREEM_*`, `SALES_CONTACT`, `ALLOWED_LOGIN_DOMAINS`,
`TAVILY_API_KEY` and the other research keys. Full list: [ENVIRONMENT_VARIABLES.md](ENVIRONMENT_VARIABLES.md).

What production refuses at startup (backend, worker and beat fail with a message naming the problem; the auth service has the matching checks): a weak `APP_SECRET_KEY`,
`SESSION_COOKIE_SECURE` not true, `APP_URL` not https or localhost, a missing or invalid `TOKEN_ENCRYPTION_KEY`, `CORS_ORIGINS` listing only localhost, `DATABASE_URL` still the
local `app:app@...` default, `CELERY_TASK_ALWAYS_EAGER=true`, and (auth service) a missing `SMTP_HOST`. API docs and the OpenAPI document are switched off in production, the
development mail catcher is never used, and secrets are redacted from logs.

Check the file without printing any value:
```bash
bash scripts/check-env.sh          # expect 0 errors
```

### 2.3 Start
```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml     # or add -f docker-compose.yml -f docker-compose.prod.yml to every command
docker compose up -d --build
docker compose ps                  # backend, auth and frontend report "healthy"
```
The backend container runs `alembic upgrade head` on start before it serves; worker and beat do not migrate.

### 2.4 Database migrations (production is at 0016, code is at 0027)
Back up first (Supabase dashboard > Database > Backups, or `pg_dump`). Look without changing anything:
```bash
docker compose run --rm --no-deps backend python -m app.cli db-status    # database revision, code head, pending migrations
```
The backend applies the pending migrations itself on its first start. Verified on throwaway local databases (no production access): a single head (0027); an empty
database upgrades to head; 0016 upgrades stepwise to head; `alembic check` reports no drift; RLS is on every table.

| Migration | What it does | Safe? |
|---|---|---|
| 0017 website onboarding, field provenance | new table `onboarding_sessions`; new `businesses.field_provenance` (default `{}`) | additive |
| 0018 weekly reporting preferences | new defaulted columns on `clients`, `weekly_reports`, `recommendations`; unique index on `weekly_reports.schedule_key` (NULL allowed) | additive |
| 0019 account monitoring status, GA4 association | new defaulted columns on `google_ads_accounts` | additive |
| 0020 business research customer | new defaulted column `businesses.research_customer_id` | additive |
| 0021 snapshot conversion value | new nullable column on `performance_snapshots` | additive |
| 0022 snapshot unique per account | replaces a unique constraint by a superset (adds the account to the key); no row can violate it | constraint change only, no data change; brief table lock |
| 0023 RLS on remaining tables | `ENABLE ROW LEVEL SECURITY` on tables created without it | security only |
| 0024 SaaS tenancy, auth, billing | adds `workspace_id` to every tenant table and fills it with the `default` workspace (nothing moved or deleted); new Better Auth, plans, billing, AI catalogue and usage tables; **drops the old `sessions` table** (login sessions only: everyone signs in again once) | additive except `sessions`; existing users sign in with "Forgot password" or Google |
| 0025 remove Challenger AI | deletes `ai_role_configs` rows with role `challenger`; deactivates challenger models | data cleanup, not reversible |
| 0026 Business plan limits | updates the `business` plan's limits only if they still carry the old starting values | conditional data change |
| 0027 AI light model | two defaulted columns on `ai_role_configs` | additive |

Downgrades are not part of the plan; restore the backup if a migration must be undone.

### 2.5 First admin, integrations and AI
1. Open `https://<your-domain>`, **Sign up** with the `BOOTSTRAP_ADMIN_EMAIL` address, verify the email, sign in. That account is the platform Super Admin.
   If that email was already registered, run `docker compose exec backend python -m app.cli create-super-admin you@company.com`.
2. **Integrations > Google Ads**: save the OAuth client ID and secret (encrypted in the database), **Connect with Google**, choose the manager (MCC), run **Test Connection**.
3. **Platform admin > AI models**: paste the **OpenRouter API key** and choose the model. The key is stored encrypted and never goes in `.env`. AI features stay off until this is done.
4. Optional: GA4 / Search Console connections, Creem product IDs (Platform admin > Billing).

### 2.6 Enabling Google Ads writes (do this last)
Real writes need every key; nothing publishes until all are on, and every change still needs its own approval.
1. Set `GOOGLE_ADS_WRITES_ENABLED=true` in `.env`, then `docker compose up -d backend worker beat`.
2. Integrations > Operating mode > **Validated execution** (needs a passing Google Ads connection test).
3. Super Admin: Settings > `real_writes_authorized`, with a written reason (audited).
4. Google Ads accounts page > **Allow writes** for the specific advertiser account (Super Admin, with a reason).
5. Google decides whether the Cloud project's API access level allows campaign management; the app shows it as unverified until a validate-only or real mutate succeeds.

### 2.7 Keyword Planner (switches on by itself with Basic access)
Keyword Planner needs Basic or Standard API access on the Google Cloud project that owns the OAuth client. With Explorer access Google refuses it: research then has no search
volume or CPC, the monthly budget is the figure the team enters, and the research report says why. **No code or setting change is needed when Basic access arrives**: every
research run calls Keyword Planner first, so the next run uses it; a successful call also clears the stored "restricted" state on the Google Ads card (or press **Test Keyword
Planner** to check immediately). Explorer's daily operations quota is reported separately as "quota used up" (resets daily), not as an access refusal.

### 2.8 Smoke tests
```bash
curl -s https://<your-domain>/healthz                       # {"status":"ok"}
curl -s https://<your-domain>/api/v1/auth/config            # "app_env":"production"
docker compose exec backend python -m app.cli db-status     # Migrations: ok (database 0027, code 0027); RLS: every table
docker compose exec backend python -m app.cli check-env     # no errors
```
Then in the browser: sign up and verify an email (proves SMTP and cookies), Google sign-in (proves the redirect URI), Integrations > Test Connection, run research on a client and
confirm a draft reaches Approvals. Check `docker compose logs --tail=100 backend worker beat auth` for errors. From outside the VM confirm only 80/443 answer and `http://<ip>:8000` is closed.

### 2.9 Updates, backups, rollback
- Update: `git pull`, then `docker compose up -d --build` (migrations apply on backend start).
- Backups: Supabase backups (restore-test them) plus a copy of `.env`, especially `TOKEN_ENCRYPTION_KEY`, in a password manager.
- Rollback: redeploy the previous git revision. Schema changes are additive, so an older image keeps working against the newer schema except for the dropped `sessions` table and the removed challenger rows noted above.

### 2.10 Needs the owner's action
- DNS record; Oracle security list and VM firewall for 80/443.
- Supabase database password and the Session pooler URL.
- SMTP provider account and credentials.
- Google Cloud OAuth client with the two redirect URIs; Google Ads manager access.
- OpenRouter API key (entered in Platform admin > AI models, not in `.env`).
- Basic API access for Keyword Planner (Google decides; nothing to change in the app when it arrives).
- A USD Google Ads account and the write keys of section 2.6 when going live; Creem live keys if selling plans.

## 3. Supabase notes
Project **updated-google-ads** (ref `azzomnijlzvqaeogmoto`, Mumbai `ap-south-1`, PostgreSQL 17). RLS is on every table with no policies and the `anon` / `authenticated`
roles have no grants, so the public Data API cannot read anything; the backend connects as the table owner and enforces authorization itself.
```bash
docker compose exec backend python -m app.cli db-status     # Migrations: ok; RLS: every table
docker compose exec backend alembic check                   # No new upgrade operations detected.
```
Future schema changes: `alembic revision --autogenerate -m "..."`, review it, and enable row-level security on any new table (`tests/integration/test_database_schema.py` fails otherwise).
