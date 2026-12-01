# Project Handoff — Google Ads AI Agent V1

Prepared 2026-11-18 for continuing this project in a new Claude Code session (company Claude account). Updated 2026-11-30 after the move to this repository (§0.0).
Repository: `github.com/Hammadthepro/updated-google-ads` (continued from `Hammadthepro/google-ads-ai-agent-v1`) · branch `main`.

Every statement below is marked when it could **not** be verified from this session. "Verified" means checked against the
repository, GitHub, the Supabase project or a test run on 2026-11-17/18. No secret values appear in this document.

---

## 0. Read this first (the five things most likely to bite)

1. **The development workflow is fixed by the owner** (in `CLAUDE.md`): work directly on `main`, no feature branches, no pull
   requests, `git pull --ff-only origin main` first, run all checks, then commit and push to `origin/main`. Never force-push or reset.
   Stop and report if the tree has changes you did not make. (See §11 for the full rule set.)
2. **GitHub CI has been red on `main` since commit `c78b30a`** (9 consecutive runs). Cause, verified: the app imports the `anthropic`
   SDK (`backend/app/adapters/ai/claude.py`) and two tests import `httpx2`, but **neither is declared in `backend/pyproject.toml` or
   `backend/requirements.lock`**. They exist only in the local `.venv`. CI result: 608 passed, 2 failed, 1 skipped. The same gap
   means the **Docker image has no `anthropic` package**, so a Claude-backed AI role will fail in Docker. This is the first fix to make
   (§12, step 1).
   **Fixed 2026-11-23:** `anthropic>=2.0,<3` is now a runtime dependency and `httpx2>=2.0,<3` a dev dependency (anthropic 2.x is
   built on `httpx2`; the tests pass an `httpx2.Client` with a mock transport to the SDK). Lock regenerated (only 6 packages added,
   no existing pin changed); the Docker image includes `anthropic` 2.12.0.
3. **Supabase is 4 migrations behind.** Verified: project `google-ads-ai-agent-v1` (ref `extfrctastbodivhiiei`) has migrations up to
   **0012**. The code is at **0016** (0013 AI run diagnostics, 0014 AI roles, 0015 token caps, 0016 Challenger resolutions and plan
   evidence). If the deployed app points at Supabase, it will fail on those tables and columns.
4. **Google Ads writes are disabled and must stay disabled** unless the owner explicitly says otherwise:
   `GOOGLE_ADS_WRITES_ENABLED=false`, `AUTO_NEGATIVES_MODE=shadow`, `EMERGENCY_BRAKE_WRITE_MODE=simulate`. Never publish campaigns,
   never change billing.
5. **Two external accounts block real keyword data today:** the DataForSEO account must be verified (it returns status 40104), and
   the Google Cloud project has only **Explorer** Google Ads API access, so Keyword Planner is refused. Until both are fixed, keyword
   volume, CPC and bids are honestly reported as "not measured". **Do not claim DataForSEO metrics work until tested with a verified
   account.**

---

## 0.0000 Backend failure "Fernet key must be 32 url-safe base64-encoded bytes" and an empty .env (2026-12-01)

**Root cause.** `TOKEN_ENCRYPTION_KEY` was set to a value that is not a Fernet key (a hex string such as `openssl rand -hex 32`, or the
`APP_SECRET_KEY` recipe `secrets.token_urlsafe(48)`). `cryptography.Fernet()` rejects it, and every credential save (Integrations
page, AI roles, the Google OAuth start) died with a raw `ValueError` and a 500. Separately, `scripts/create-env.sh` (run by the
devcontainer and `scripts/start.sh`) never touched an EXISTING `.env`, so a `.env` holding only comments stayed empty forever: no
`APP_SECRET_KEY`, no `TOKEN_ENCRYPTION_KEY`.

**Fixes.**
- `app/adapters/ads_oauth`: `encryption_key_problem()` names an unusable key (never echoing it); `_fernet()` raises
  `EncryptionKeyError` instead of `ValueError` and never falls back to another key when one is set.
- Saving credentials (`_require_safe_encryption_key`, used by integrations and AI roles) answers 422 with the reason and the command
  that generates a valid key; any other encryption path answers 503 `encryption_key_invalid`. The backend logs the problem at start.
- `/readyz` gains `checks.encryption_key` (`ok` / `derived from APP_SECRET_KEY` / `invalid: ...`). It is reported, not blocking.
- `scripts/ensure_env.py` (called by `scripts/create-env.sh`, so by `scripts/start.sh` and the devcontainer): creates `.env`, or
  repairs an existing one. It fills in variables missing from `.env` (template values), generates `APP_SECRET_KEY` when blank or a
  development default, and sets `TOKEN_ENCRYPTION_KEY` when blank or invalid. When `APP_SECRET_KEY` is strong it uses the key the
  application was already deriving from it, so credentials saved before stay readable. It never changes valid values (a database URL
  included), backs up the previous file to `.env.backup-<timestamp>` (mode 600, git-ignored) and prints names only.
- Tests: `tests/integration/test_encryption_key_config.py` (7).

**Verified with Docker Compose.** Started from a comments-only `.env` with a hex `TOKEN_ENCRYPTION_KEY`; `bash scripts/start.sh`
repaired it, built and started all six services, and ran migrations to 0023. Results:
- `/healthz` returned 200; the backend went to `healthy`; `/readyz` showed database, schema 0023, Redis and the encryption key all ok.
- Through the frontend (port 5173, nginx proxy to `backend:8000`): login, `/auth/me`, the integrations list, a credential save
  (200), a connection test and disconnect all worked.
- `celery inspect ping` answered; beat started; `alembic check` showed no drift.

A backend shown as `health: starting` during its first ~40 s is normal: that is the image's start period.

## 0.000 Integration errors: diagnosis and fixes (2026-12-01)

**How it was reproduced:** the real API ran locally on a freshly migrated database, and a probe drove every integration endpoint the way
the dashboard does (save, Test Connection, Test all, options, OAuth start/callback, all 8 AI providers for both roles, MCC/GA4/Keyword
Planner routes). It used deliberately invalid credentials against the **real** provider APIs, plus three failure scenarios: a changed
TOKEN_ENCRYPTION_KEY, an unreachable database and a database behind the code. The owner's own environment and logs were **not**
reachable from the sandbox; the new Supabase project has 0 users and 0 integration rows, so the running app has not used it yet.

| # | Root cause (reproduced) | Fix |
|---|---|---|
| 1 | API adapter errors replaced the cause with one generic sentence ("The external service returned an error. Please retry…"), e.g. Google's "The OAuth client was not found" was lost | `main.py` handler returns the adapter's message when the adapter marks it written for people (`details.safe_message`), plus a failure category, label and action from a fixed vocabulary; raw vendor text still stays in the log only |
| 2 | Google `invalid_client` / `unauthorized_client` fell through to "rejected the request (RefreshError…)" as invalid input | `google_ads/real.py`: mapped to AuthError naming the Client ID / Secret; curated mappings marked `safe_message` |
| 3 | Every failed test showed "Connection failed" whatever the cause | new `services/integration_errors.py`: Invalid credentials, Authentication failed, Permission denied, API access not enabled, Rate limited, Provider unavailable, Connection test failed, Credentials unreadable (Missing configuration stays "Not configured"); `display.failure = {code,label,detail,action}` |
| 4 | Brave answers a bad key with HTTP 422 `SUBSCRIPTION_TOKEN_INVALID`: shown as "request rejected" | `research/http.py` reads the provider's own error code/message; auth-type 400/422 become AuthError; other rejections quote the provider |
| 5 | SMTP showed `gaierror: [Errno -2] Name or service not known` | readable reason (host not found / timeout / refused / TLS) |
| 6 | Credentials saved under another TOKEN_ENCRYPTION_KEY were reported as "Not configured — missing: api_key" and AI roles as "Enter the API key first" | test and cards report **Credentials unreadable** with the action (restore the key or re-enter); Keyword Planner inherits the Google Ads state |
| 7 | A partly working integration (required part OK, optional part failed) was both "Connected" and CONNECTION_FAILED, and was disabled | status stays CONNECTED and enabled; label **Partly connected** with the failing part |
| 8 | Unreachable database / wrong password: sign-in returned bare 500 "Internal error" | 503 `database_unavailable` naming DATABASE_URL / COMPOSE_DATABASE_URL / password; driver text (host, user) only in the log |
| 9 | Database behind the code (missing table/column): 500 "Internal error" and the keep-alive connection dropped | 503 `database_schema_outdated` with `alembic upgrade head` / `db-status` |
| 10 | OAuth callback (a browser redirect): a network error or an undecryptable PKCE verifier gave a JSON / 500 page | always redirects to the Integrations page with the reason |

Backend logs now record each failed connection test (provider, step and scrubbed provider detail) and adapter errors scrubbed of
credential-looking values. No secret was found in any log during the probes.

**Verified against real providers with invalid credentials** (correct category, never Connected): Google Ads OAuth (`invalid_client`),
GA4, PageSpeed, Places, Tavily, Brave, SerpApi, DataForSEO, Geoapify, SMTP (DNS), and the AI providers Groq, Anthropic, OpenAI, Gemini,
DeepSeek, Mistral, xAI, OpenRouter (all `auth_failure`). Working without credentials: search suggestions, web fetch, crawler, Nominatim;
Overpass unreachable from the sandbox (Partly connected). **No integration was verified as working with real credentials** — none
were available.

**Tests:** `tests/integration/test_integration_diagnostics.py` (28 tests); five existing tests updated from "Connection failed" to the
specific state (they now assert the cause). Full checks: ruff clean · pytest **829 passed, 1 skipped** · tsc clean · vitest 190 passed
· vite build OK · `alembic check` clean · `/readyz` ready (schema 0023, Redis ok) · Celery worker ran a dispatched job.

---

## 0.00 New Supabase production database (2026-11-30)

The old Supabase project `google-ads-ai-agent-v1` is **not accessible** from the Supabase account now connected (it lists no such
project). On the owner's instruction a **new** project was created instead; nothing from the old project was recovered or copied.

| Item | Value |
|---|---|
| Project | `updated-google-ads`, ref **`azzomnijlzvqaeogmoto`**, status ACTIVE_HEALTHY |
| Organization / region | "Hammadthepro's Org" (`gmxaxiqmbexzcfquurgb`) · Mumbai **`ap-south-1`** · PostgreSQL 17.12 |
| Schema | migrations 0001 → **0023** applied in order (Supabase migrations `gaa_v1_0001_…` to `gaa_v1_0023_…`); `alembic_version` = 0023 |
| Verified | catalog fingerprint (66 tables, 919 columns, 138 constraints, 195 indexes, RLS flags) **identical** to a local `alembic upgrade head`; RLS on 66/66 tables; 0 tables reachable by `anon` / `authenticated`; security advisor: only the expected INFO "RLS enabled, no policy" |
| Data | empty except the built-in `default` workspace (created by migration 0006); 0 users, clients, campaigns, keywords, integrations |
| Database password | generated by Supabase at creation and **never seen by anyone**; the owner must set one (Project Settings → Database) |

How the schema was applied: the connector runs SQL, not Alembic, so the exact statements Alembic executes were captured from a real
`alembic upgrade head` on an empty local database (parameters rendered by psycopg, as sent), replayed on a second local database with
Supabase-like `anon` / `authenticated` roles (schemas identical, revoke blocks executed), then applied migration by migration.

**Not verified from the development sandbox** (it has no direct Postgres network access): the app connecting to this project,
`/readyz` against it, and the worker against it. After setting the password and `.env` (DEPLOYMENT_GUIDE §3), run
`python -m app.cli db-status` (expect `Migrations: ok (database 0023, code 0023)`, `RLS: every table`) and `curl localhost:8000/readyz`.
Because the database is already at head, starting the backend container applies no migration.

---

## 0.0 Repository migration and database verification (2026-11-30, `Hammadthepro/updated-google-ads`)

Development moved from `Hammadthepro/google-ads-ai-agent-v1` to this repository. The code arrived complete (single commit `16bdcd2`
"updated", migrations through 0022, all sections 0.1–0.11 below present). The previous conversations were **not** available to this
session; everything here comes from this file and the repository.

**Database: already PostgreSQL + SQLAlchemy 2 + Alembic, verified working from empty.** Nothing was rebuilt. Findings and changes:

| Finding (verified) | Change |
|---|---|
| A fresh, empty PostgreSQL 16 database migrates 0001 → 0022 in ~2 s (65 tables + `alembic_version`) | none needed |
| Six tables had **no row-level security**: `ai_role_configs` (encrypted AI keys), `ai_token_ledger`, `challenger_resolutions`, `measurement_audits`, `onboarding_sessions`, `retired_tracking_overrides`. On Supabase such a table is reachable through the Data API when the anon/authenticated roles hold grants. | Migration **0023**: enables RLS on them and repeats 0002's revoke (security only; no data or column change; reversible) |
| Models and migrations disagreed (`alembic check` failed): four indexes existed only in migrations, and the retained audit objects of 0010 were unmapped. `alembic revision --autogenerate` would have **dropped** `retired_tracking_overrides`, its audit data and live indexes. | Indexes declared in the models (no schema change); `app/db/status.include_object` excludes the retained objects from autogenerate; `alembic check` is clean |
| `/readyz` answered "ready" for an unmigrated or outdated schema; its Redis check only looked at the limiter object | `/readyz` adds `schema` (`ok (0023)` / `behind: … N pending` / `not initialised`; not ready unless at head) and a real Redis ping (Redis still never blocks ready) |
| No read-only way to see which database is configured and its migration state | `python -m app.cli db-status [--json]`, `make db-status`, `make db-status-docker`, `make db-init` |
| `scripts/create-env.sh` generated only `APP_SECRET_KEY`, so credentials were encrypted with a key derived from it (rotating the session secret would make every stored credential unreadable) | A **new** `.env` also gets a random Fernet `TOKEN_ENCRYPTION_KEY`; an existing `.env` is never touched |
| `test_weekly_intelligence` scheduled-report test failed in full runs from 30 Nov: it assumed no other scheduled report for the client, but other tests run the daily cycle with the real clock (now the week 23–29 Nov) | Test asserts the real invariant: one scheduled report per client **and week** (reproduced, then fixed) |

**Verified live on a scratch database:** API `/readyz` ok (schema 0023, Redis ok); a Celery worker ran `gaa.approvals_sweep` and
stored its `job_runs` row; dev sign-in; an integration credential saved through the API is encrypted at rest (plaintext absent from the
row, the API response and the log) and decrypts. Saving credentials is refused until `TOKEN_ENCRYPTION_KEY` (or a strong
`APP_SECRET_KEY`) is set — correct.

**Not verified:** Supabase production. The Supabase connector in this session is refused (`You do not have permission`), so its
revision and RLS state are unknown; earlier notes say 0016. Simulated locally: a database at 0016 is missing 0017–0023 and five of the
six tables above lack RLS. `db-status` against it reports exactly that. Apply only with the owner's approval.

New tests: `tests/integration/test_database_schema.py` (models = migrations, retained objects kept, RLS on every table, fresh install
at head, `/readyz` schema check, behind-state detection, `db-status` output without the password).

**Docker fresh install (verified):** `scripts/create-env.sh` → `docker compose up -d postgres redis backend worker beat` on an empty
`pgdata` volume. The backend applied 0001–0023 on start; `/readyz` ready (schema 0023, Redis ok); `make db-status-docker` at head with
RLS on every table; the worker (connected to Redis) ran a dispatched job and stored it in the containerised Postgres; a restart applied
no migration and kept the data. In this sandbox the images could not download packages through its TLS-intercepting proxy: the
backend image was built with `make wheelhouse` (the documented offline path), and the frontend image's `npm ci` failed for the same
reason, so the frontend container was not started here (the frontend build itself passes on the host).

**Checks on the final tree:** ruff clean · pytest **801 passed, 1 skipped, 0 failed** · tsc clean · vitest 190 passed · vite build OK.

---

## 0.1 Upgrade of 2026-11-23 (six changes, each verified with the full suite before it was pushed)

| Change | What it does | Key files |
|---|---|---|
| Lazy agent conversations | No conversation is saved until the first message (`POST /agent/conversations/start`, idempotent request id); empty legacy threads are hidden, never deleted | `services/agent_service.py`, `pages/Agent.tsx` |
| Advisory Challenger | Challenger findings: accept / reject / defer, audited, never block approval; technical validation blockers named by rule | `services/challenger_resolution.py`, `validation.blocker_message`, `pages/Approvals.tsx` |
| Themed ad groups | 5–20 related keywords per group, near-duplicate / overlap / mixed service or place checks, split by sub-theme only when justified; >20 blocks | `services/ad_group_rules.py`, `competition.py` |
| Budget after drafting | Flow: … draft → budget analysis → challenge → validation → approval; recommendation from the drafted keywords' measured metrics, provisional when unmeasured | `services/budget_analysis.py`, `components/BudgetRecommendation.tsx` |
| Website-first onboarding | One field (website) → researched fields with source + verification → editable review → confirm; provenance kept per field. Verified cities/ZIPs become Google geo target constants (radius only when chosen) | `services/onboarding.py`, `campaign_settings.target_location`, `planner.location_ops`, `pages/Onboarding.tsx` |
| Weekly intelligence | Per-client report day / timezone / goal / cap / target CPA / email; one scheduled report per client and week (unique `schedule_key`); 10 sections; proposals approved / rejected / deferred, never executed by the report | `services/weekly_intelligence.py`, `components/WeeklyIntelligence.tsx` |

**New migrations (additive, preserve existing data): `0017` (onboarding sessions, `businesses.field_provenance`) and `0018` (client
reporting preferences, `weekly_reports.schedule_key` unique, recommendation decisions).** Supabase was already 4 migrations behind; it now
needs 0013–0018. Apply only after confirming with the owner (see §0.3).

---

## 0.2 Remediation of 2026-11-23: website intelligence and MCC architecture (four phases)

### Root causes found

| Problem | Root cause |
|---|---|
| "About Napollo", "About Page", "Main Navigation", "Site Navigation Element" taken as the business name or category | Extraction took the first non-generic JSON-LD node, so `AboutPage` and `SiteNavigationElement` nodes won |
| Navigation, CTA, phone and email items listed as services | Every nav item became a service |
| Unfiltered promotional claims | Every claim sentence became a selling point |
| Duplicated and mixed service areas | Every "City, ST" mention became a service area |
| MCC monitoring showed nothing for unlinked accounts | `run_daily_all` synced only accounts with a `client_id` |
| Monitoring page empty or loading forever | The selector listed clients, not accounts, and the page rendered `!data ? <Spinner/>`, so errors never showed |
| Keyword Planner ignored the client's account | It required one manually configured "research customer" |

### Phase 1: website intelligence (`services/website_intelligence.py`)

- **Business identity:** JSON-LD graph resolution (`@id`, `WebSite.publisher`, `WebPage.about`) with scored organisation selection.
  Page and navigation schema types are never the business.
- **Page roles and evidence:** each page gets a role. Every field carries its value, source URL, method, evidence, confidence and
  conflicts. Verification status is kept separate from machine confidence.
- **Services:** a hierarchy of groups. Nav, CTA, phone, email and legal items are rejected with a reason. Duplicates are merged.
- **Claims:** classified (case-study metric, rating, promotional, years in business, differentiator). Contradictions are flagged.
- **Geography:** typed and de-duplicated, with roles: business location, service area, nationwide claim, case study, SEO mention.
  Only explicit service areas and the business location are proposed.
- **Review:** the onboarding screen stays editable and shows the evidence for each field.

### Phase 2: MCC monitoring (`services/account_monitoring.py`, `components/MccMonitor.tsx`)

- Every discovered eligible advertiser account is synced read-only, linked to a client or not.
- Each account records its sync status (`OK`, `NO_DATA`, `ACCESS_DENIED`, `AUTH_FAILED`, `FAILED`, `SKIPPED`, `NEVER`), and one
  account's failure does not hide the others.
- **Overview:** counts, per-currency totals (never summed across currencies), search, filters and drill-down.
- **Page states:** loading, error, no accounts, not synced, no metrics, partial failure, success.
- **Endpoints:** `GET /monitor/accounts`, `GET /monitor/accounts/{id}`, `POST /monitor/accounts/sync`, `PATCH /monitor/accounts/{id}`.

### Phase 3: Keyword Planner account and GA4

**Keyword Planner** (`services/research_customer.py`): research runs under an advertiser account chosen in this order:
1. the account chosen for this request;
2. the business's saved association;
3. the client's linked account;
4. the optional workspace fallback.

The manager is the login customer.
- Several accounts: the team chooses, and the choice is saved per business.
- No account: the result is "missing", with options.
- A manual ID not linked to the client needs explicit confirmation.
- The choice is request-scoped; it never changes the deployment link or another user's research.
- An Explorer access-level refusal is reported, and DataForSEO provenance is kept.

**GA4** (`services/ga4_association.py`): properties are discovered through the Admin API with GA4's own consent
(`analytics.readonly`).
- A property is suggested only when GA4's `googleAdsLinks` names the Ads customer ID.
- Several matches: the team chooses.
- The UI reports "GA4 not connected", scope missing, or "No matching property".
- Only properties visible to the connected user are accepted. A property is never guessed from a domain or a `G-` ID.
- Monitoring never needs GA4.
- **Endpoints:** `GET`, `PUT` and `DELETE /google-ads/accounts/{id}/ga4`, and `GET`/`PUT /businesses/{id}/research-customer`.

### Phase 4: one account-management view (`components/AccountManager.tsx`, Accounts page)

- **MCC connection header:** manager name and ID, OAuth status, account count, last refresh, refresh button.
- **One Client Accounts table:** status, optional client, monitoring status and last sync, GA4, and write authorization. It
  replaces the two duplicated lists (`AccountSelector` and "Link accounts to clients").
- **Table controls:** search, filters, sorting, paging and collapsible grouping by manager.
- **Expandable rows:** hierarchy, working-account selection, link, read-only sync, the GA4 flow, and write authorization (kept
  separate, with all existing approval controls).
- **Responsive:** no horizontal scroll at 375, 768 or 1280 px (checked in Chromium).

### Live verification tooling (read-only)

- `python -m app.cli website-preview URL --check [--expect-name NAME]`
- `python -m app.cli mcc-report [--refresh] [--sync] [--json]`
- `scripts/verify-live.sh` (`db-check`, `websites`, `mcc`)
- **The Codespaces steps and the MCC checklist are in `docs/LIVE_VERIFICATION.md`.** Phase 1 has so far been tested only against
  reconstructed fixtures (`tests/fakes/mock_world/regression_sites.py`), because this sandbox cannot reach napollo.net or
  softwaredeveloperspro.com.

### Migrations (additive; not applied to Supabase)

- `0019`: `google_ads_accounts` gains `sync_status`, `sync_error`, `sync_attempted_at`, `monitoring_enabled`, `ga4_property_id`,
  `ga4_property_name`, `ga4_association` and `ga4_confirmed_by_id`.
- `0020`: `businesses.research_customer_id`.

Supabase now needs 0013–0020.

**Warning:** the backend container runs `alembic upgrade head` on start. If `COMPOSE_DATABASE_URL` points at Supabase, a
restart applies the pending migrations there. Run `scripts/verify-live.sh db-check` first.

### Test results

Full CLAUDE.md checks on commit `597f6fa` (isolated worktree, disposable database):

| Check | Result |
|---|---|
| `ruff check app tests --select F,E9` | clean |
| `pytest` | **687 passed, 1 skipped** |
| `tsc --noEmit` | clean |
| `vitest` | **171 passed** (29 files) |
| `vite build` | succeeded |

Earlier full runs:
- Phase 1 (`29c37a0`): 670 passed.
- Phase 2 (`f5a1604`): 674 passed.

Two full runs failed before the push and were fixed; nothing failing was pushed:
- **3 tests** still encoded the old single research customer policy. The agent's prerequisite message was updated.
- **1 new test** depended on write settings left by other tests.

New test files:
- `test_website_intelligence.py`
- `test_mcc_monitoring.py`
- `test_research_customer.py`
- `test_ga4_association.py`
- `monitorPage.test.tsx`
- `researchAccount.test.tsx`
- `accountManager.test.tsx`

### Known issue found during verification

Some earlier test in the full suite leaves `operating_mode` or `real_writes_authorized` changed. The new MCC report test now sets
and restores a known state. Which test leaks it is *not yet identified*.

---

## 0.3 Campaign intelligence reliability fix (2026-11-23, Napollo regression)

| Area | Root cause | Fix |
|---|---|---|
| 0 / 68 keywords measured | The Keyword Planner connection test proved only the API access level for the account it tested, not access to the campaign's advertiser. `USER_PERMISSION_DENIED` was reported like any other failure. A fallback research ID was trusted without discovery. DataForSEO's state was not traced. | `research_trace` + `cli research-trace TASK_ID` + `GET /tasks/{id}/research-trace` give a read-only end-to-end trace. Account access and API access level are classified separately. The test checks account access first. The fallback must be a discovered, active advertiser. Measured location, language and timestamp are kept. |
| Draft `length` failures at 4,000 / 6,000 tokens | Claude models that think by default (Opus 5.x, Sonnet 5.x, Haiku 5.5, Fable, Mythos) spent `max_tokens` on reasoning before the JSON. One bad ad group redrafted the whole campaign. | Explicit `output_config.effort` (`AI_ANTHROPIC_EFFORT`, default `low`) plus a reasoning allowance (`AI_REASONING_HEADROOM_TOKENS`). Staged by default: structure, then one request per ad group. Compact retry of only a cut-off group. Validated stages are committed checkpoints reused on retry. Per-draft budget (`AI_DRAFT_MAX_REQUESTS`, `AI_DRAFT_MAX_OUTPUT_TOTAL`). `AI_DRAFT_MODE=auto` keeps one-request mode. |
| Misleading provider labels | Runs stored competition sides ("internal:live", "claude:test"); the UI mapped them to "Groq (internal AI)" / "Claude". | The real provider is stored, with the role in its own field. Old records say "provider not recorded". |
| All-day schedule vs "no business hours" blocker | The AI's 24/7 note was text only, and there was no control to choose all hours. | `POST /tasks/{id}/ad-schedule` (`all_hours` / `business_hours`) re-validates the stored plan into a new approval version. |
| 26 keywords vs group counts | The summary counted keyword + match-type criteria; the groups counted unique keywords. | `ad_group_rules.totals` (keywords and criteria per group, summed). |
| Generic results counted as competitors | Search overlap or an opened page counted as "verified". | Six categories; Verified Competitor needs offerings and market overlap. Publishers, job platforms and software directories are excluded. |
| Unsupported budget | With nothing measured, a planning-assumption figure became the "recommended" budget. | `forecast_status` available / provisional / unavailable. "Forecast unavailable — research incomplete" names the provider failures, and the task asks for the client's budget. |
| Report order | Research came before the campaign. | Campaign-first sections; evidence and logs are last and collapsed. |
| Integrations (owner's correction) | Keyword Planner was a separate card with a research-customer field; GA4 required a property ID. | Keyword Planner is a capability of the existing MCC connection, tested for the actual advertiser. GA4 is connected once and properties are matched per account automatically (choose once only when ambiguous). A disabled Admin API is a GA4 blocker only. `GET /businesses/{id}/accounts-context` resolves the client's account and GA4 property per request. |

No migrations. No Supabase change, deployment, credential change or Google Ads write.

**Real-campaign verification:** follow `docs/LIVE_VERIFICATION.md` §4. Real keyword metrics are restored only when a real provider
response shows them.

**Test results** (full CLAUDE.md checks, isolated worktree with a disposable database):

| Commit | ruff | pytest | tsc / vitest / vite build |
|---|---|---|---|
| `7158c50` (trace, drafting, schedule, integrations, competitors) | clean | 706 passed, 1 skipped | clean / 172 passed / built |
| `f8734ff` (budget forecast, campaign-first report, GA4 blocker, intake tests) | clean | 708 passed, **1 failed**, 1 skipped | clean / 172 passed (30 files) / built |
| `4570c2f` (fix for that one failure) | clean | the fixed file: 10 passed; also under the reproduced full-suite condition | not affected |

The single `f8734ff` failure was test isolation, not product code. A Keyword Planner connection-test assertion assumed only the
seeded `111000000x` advertisers exist, while another test leaves an eligible advertiser that sorts first. Earlier full runs
failed and were fixed before any push:
- 3 tests (environment registry; a regression test leaving the fixture site's domain registered);
- 2 intake tests that expected a budget without measured data.

New tests:
- `test_napollo_campaign_regression.py` (7)
- `test_staged_drafting.py` (7)
- `test_negative_conflicts.py` (2)
- GA4 discovery and client switching (`test_ga4_association.py`, 4 more)
- Keyword Planner capability (`test_research_customer.py`)
- `ga4Coverage.test.tsx`, plus updated report and integrations tests

**Live blockers that remain (owner actions; nothing in code can bypass them):**
1. The real failed Napollo task is in the Codespace database, which this sandbox cannot reach. Run `docs/LIVE_VERIFICATION.md` §4
   (`python -m app.cli research-trace TASK_ID`, then Keyword Planner Test access) to confirm the cause there.
2. Keyword Planner:
   - The authorized Google user must have access to the client's advertiser through the selected manager (account access).
   - The Google Cloud project needs Basic or Standard Google Ads API access; Explorer is refused.
3. DataForSEO: the account must be verified (40104) and funded before it returns metrics.
4. GA4 (optional):
   - enable the Analytics Admin API and the Data API in the OAuth client's Cloud project;
   - authorize once with the analytics.readonly scope;
   - discover properties.
5. Supabase production is at migration 0016. The code was at 0020 then (now 0021, see §0.4; all additive). Apply only with the owner's approval.
   The backend container migrates on start, so run `scripts/verify-live.sh db-check` before any restart.

Real keyword metrics are restored only when a real provider response shows them.

---

## 0.4 Business accuracy, campaign decisions and monitoring (2026-11-24)

| Area | Root cause (verified in code) | Fix |
|---|---|---|
| Monitoring synced 0 of 22 accounts | The client uses `use_proto_plus=False`, so enum fields are plain ints. `row.change_event.change_resource_type.name` etc. raised `AttributeError: 'int' object has no attribute 'name'`. A generic catch-all message hid Google's real error. | `enum_name()` resolves names from the protobuf descriptor. `failure_details()` keeps Google's error code, message, field path, trigger and request ID; the advertiser, manager and resource travel with the error. Search terms, call records and change history are optional reads: their failure gives `PARTIAL` ("Synced with gaps"), not a failed account. Days are the account's own time zone; first sync reads 90 days. |
| Monitoring dashboards | Only totals per account. | Agency summary: 7/30/90-day KPIs per currency with previous-period change, trend charts, active/paused campaigns and an attention list. Account drill-down: KPIs, daily series with gaps (missing days are "no data", never zero), campaign table, pacing, conversion tracking, alerts, empty states. Conversion value is stored (`0021`). |
| SERP evidence from "Ca Mau, Vietnam" for a California business | `city_of` took the second-to-last comma part of "…, Anaheim, CA 92801, USA" ("CA 92801"); SerpApi's location lookup returned Ca Mau first and was used without a country check. | `geo_normalize.parse_address` (street / city / state / ZIP / country); `serp_research.location_for` queries "City, State" and accepts a location only in the business's country and state; place matching is whole-word and never matches a two-letter token alone; out-of-country evidence is excluded and listed. |
| Invented landing pages; consultation keywords; navigation as offerings | The drafting spec accepted any landing-page path; keyword rules did not separate consultation phrases from the offering. | Landing pages must be pages that were read (`known_pages`); `LANDING_PAGE_RELEVANCE` validation; consultation phrases rejected and generic phrases without the offering kept for research only. `adapter_errors()` surfaces the Google error behind `ADAPTER_VALIDATION`. The Challenger stays advisory. |
| FMD Cabinets: $1,500 → $4,500 unexplained; equal 20 % split | No keyword-level calculation was stored or shown; consolidation, merge and the plan editor set equal shares in code. | `budget_analysis` breakdown: per keyword (volume, competition, top-of-page bid range, planning CPC and its derivation — a bid midpoint is never called an average CPC — geography, language, source, timestamp, clicks, spend, in-model) and per ad group (aggregates, allocation % with basis, conversion assumptions, leads, CPL, confidence), the formulas, low/base/high scenarios and the comparison with the current budget. Allocation = spend potential × intent × priority. `GET /tasks/{id}/budget-breakdown`, `cli budget-breakdown TASK_ID`, Budget decision and report UI. |
| Onboarding treated stores as service businesses | No business-model step; store navigation (Shop, Quick Start, Account, Cart, Privacy Policy) passed the service filter; a registration form (`/m/create-account`, email + name) matched the contact-form rule. | `website_intelligence.business_model` (e-commerce / local service / B2B lead gen / SaaS / hybrid, each signal cited); products from Product structured data and product pages, collections, cart / checkout / account paths (listed, never fetched), policies and stated shipping regions; forms typed contact / booking / registration / login / newsletter / checkout / search / other, registration checked first; per-field provenance (website states / independently verified / inference / entered by the team / not found); human-review summary. |
| Research read many weak pages | The website audit crawled up to 40 pages; competitors 8 pages each; the report showed raw source counts. | Limits `RESEARCH_CLIENT_MAX_PAGES` 12, `RESEARCH_CLIENT_MIN_PAGES` 6, `RESEARCH_MAX_COMPETITORS` 5, `RESEARCH_COMPETITOR_MAX_PAGES` 3; the crawl reads contact, offering and policy pages first and stops once home, contact, about and two offering pages (plus a policy for a store) are read; competitors are checked before any crawl and their services come from their navigation. Sources get an authority, a 0-100 quality score and a tier; URL variants are one source. The report's Evidence Quality Summary answers five questions (*Answered* or *Not verified*) with the top sources and effort; the ledger is a collapsed audit trail. |

**Files:**
- Backend:
  - `adapters/google_ads/real.py`, `services/monitoring.py`, `services/account_monitoring.py`, `services/mcc_verification.py`,
    `models/monitoring.py`;
  - `services/geo_normalize.py` (new), `clients_service.py`, `serp_research.py`, `competitor_verify.py`, `drafting.py`,
    `validation.py`, `keyword_classify.py`;
  - `budget_analysis.py`, `competition.py`, `plan_editor.py`, `tasks_service.py`;
  - `website_intelligence.py`, `onboarding.py`, `crawler_service.py`, `audits.py`, `research_appendix.py`;
  - `core/config.py`, `core/env_audit.py`, `core/env_docs.py`, `cli.py`, `api/routers/workflow.py`.
- Frontend:
  - `components/TrendChart.tsx` (new), `components/MccMonitor.tsx`;
  - `components/BudgetBreakdown.tsx` (new), `components/ResearchAppendix.tsx`;
  - `pages/Tasks.tsx`, `pages/Onboarding.tsx`.
- Migration `0021_snapshot_conversion_value.py` (additive, nullable). **Not applied to Supabase** (production is at 0016).
- Tests:
  - `test_google_ads_errors.py`, `test_mcc_monitoring.py` (extended), `test_geography_regression.py`;
  - `test_napollo_campaign_regression.py` (extended), `test_budget_breakdown.py`;
  - `test_ecommerce_onboarding.py` (reconstructed clean-leash.dog store, form types), `test_evidence_quality.py`;
  - `monitorPage.test.tsx`, `budgetBreakdown.test.tsx`, `onboarding.test.tsx`, `evidenceQuality.test.tsx`.

**Test results** (full CLAUDE.md checks in an isolated worktree with a disposable database):

| Commit | ruff | pytest | tsc / vitest / vite build |
|---|---|---|---|
| `1e77036` (monitoring, campaign accuracy, budget breakdown) — pushed | clean | 722 passed, 1 skipped | clean / 175 passed / built |
| `ef4a798` (business-model onboarding, quality-first research) | clean | 737 passed, 1 skipped | clean / 177 passed / built |

**Live validation not done from this session** (the sandbox cannot resolve clean-leash.dog or napollo.net, has no Codespace or
computer attached, and has no Google Ads credentials). The three required live checks are in `docs/LIVE_VERIFICATION.md` §5:
1. `website-preview https://clean-leash.dog/ --check` and napollo.net: real website extraction.
2. `budget-breakdown TASK_ID` for FMD Cabinets: the real Keyword Planner breakdown from stored data.
3. `scripts/verify-live.sh mcc`: a live read-only sync. **Monitoring is not claimed to work until this shows at least one real
   advertiser synced.**

Remaining external blockers are unchanged from §0.3 (Keyword Planner API access level and account access, DataForSEO verification,
optional GA4 APIs). Supabase production is at 0016; the code is now at 0021 (0017–0021 additive, apply only with the owner's
approval). No Oracle deployment, Supabase change, credential change or Google Ads write was made.

---

## 0.11 Campaign intelligence pipeline: measurement before budgeting (2026-11-25)

A system-wide pass over onboarding → research → drafting → budget → Challenger → validation, looking for where information is lost or
misread between stages. No client-specific rules were added.

**Root causes found:**
1. **Measurement was only a side effect of discovery.** Keyword Planner was called only with `GenerateKeywordIdeas`. Keywords found any
   other way (suggestions, website / competitor terms, SerpApi, search terms) and keywords the Main AI put in the draft were never
   measured by Keyword Planner. Without DataForSEO, they stayed unmeasured, and the budget often had no evidence.
2. **Every research request was measured US-wide**, even for a campaign targeting one city.
3. **The geography contract between research and budget was broken.** Live rows stored the raw resource name
   (`geoTargetConstants/2840`); `budget_analysis.demand_scope` could not read it as "United States" and classified it as `other_area`.
4. **A research question could be marked answered without its evidence.** "How often do people search" was "Answered" by keyword-idea
   counts or a results page (no volume), and "Who competes" by any competitor-looking page (not a verified competitor).

**Architectural changes:**
- **New `app/services/keyword_measurement.py`:** measurement, separate from discovery.
  - `research_geo` resolves the campaign's own targeting (ZIPs, cities, or the business's city for a radius) to Google geo target
    constants. When that fails it measures nationally, labelled `national`.
  - `enrich` measures given keywords with `KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics` (new
    `historical_metrics` on the keyword adapter).
    - It maps close variants to their result.
    - Each row records `measurement_attempt` (operation, location, time, result).
    - "Not returned" is missing, never zero.
    - The same area is never requested twice.
  - `label_rows` gives every Keyword Planner row readable `location_names` and its `measurement_scope` (target_area / national /
    other_area), decided when it is measured.
- **Research:** ideas are generated in the measurement geography. The shortlist (candidates that pass `pre_reject`) is measured by
  Keyword Planner before DataForSEO. DataForSEO is optional and only fills what is still missing. The result stores `measurement_geo`
  and `keyword_planner.historical_metrics`.
- **After drafting:** `Runner._measure_final_keywords` runs before the budget analysis.
  - Every keyword in the draft gets a research row; keywords the Main AI added get `selection_status: draft_only`, provenance "draft".
  - Unmeasured draft keywords are measured.
  - The enriched research is stored in the KEYWORD audit, so the stored and recomputed budgets reconcile.
  - It is skipped when research recorded an access problem (e.g. Explorer access) or a missing integration; the same refusal would
    repeat.
  - The step summary reports how many draft keywords are measured, how many Google did not return, and any failure.
- **Budget:** `budget_analysis.geo_label` maps old raw resource names to names. The scope recorded at measurement time is
  authoritative; older rows fall back to the label.
- **Research questions** (`research_appendix.evidence_summary`):
  - Each question states its `required_evidence`.
  - Statuses are Answered (verified), Partially answered (inferred / unverified candidates), Not verified, or Unavailable (no
    provider usable), with what is `missing`.
  - Demand needs measured volume for a selected keyword; competitors need a verified competitor.
- **UI:** the research-question badges show the new statuses and the missing evidence. Draft-only keywords are labelled "Added by the
  draft (not in research)".

**Tests:** `tests/integration/test_cross_industry_pipeline.py` (8):
- the same invariants for local services, B2B software, e-commerce and veterinary builds:
  - measured in the target area;
  - readable locations;
  - the budget covers exactly the drafted keywords;
  - no invented CPC;
  - no job / educational keywords;
  - stored and recomputed budgets reconcile;
  - demand is answered only with measured volume;
- missing metrics and provider failure;
- the national vs local scope;
- geo resolution with an unresolved area;
- the real v26 `GenerateKeywordHistoricalMetrics` request and response.

Updated: `test_budget_after_draft` (no-evidence case now simulates Google returning nothing), `test_serpapi` (measured SerpApi phrases),
`test_production_workflows` (its planted "no volume" findings keep that premise), `evidenceQuality.test.tsx`.

**Test results (`ef2794a`, full CLAUDE.md checks):** ruff clean · pytest 794 passed, 1 skipped · tsc clean, vitest 190 passed, vite build OK.

**Live:** not run against real accounts from this sandbox (`docs/LIVE_VERIFICATION.md` §12).

---

## 0.10 Google Ads policy repair and complete automatic corrections (2026-11-24)

**Cause of the hidden policy reason:** `failure_details` kept each error's code, message and field path, but not
`GoogleAdsError.details.policy_violation_details`. So the UI could only say "See PolicyViolationDetails".

**Fixes:**
- **Google's policy details are preserved:** external policy name and description, exemptible flag, and policy key with the violating
  text, plus policy topics. Validation reports them as `GOOGLE_POLICY`, with the operation index, keyword, match type, ad group and
  request ID.
- **`auto_improve.policy_repair`:** a bounded repair (2 rounds) inside validation.
  - The rejected keyword is removed in every match type from its ad group, and the campaign is revalidated.
  - The removal and Google's details are kept in `plan.challenger.policy_repairs`.
  - Nothing is reworded to get around a policy.
  - Category / account-wide policies, non-keyword rejections and removals that would empty an ad group stay blockers.
  - Exemptions are recorded, never requested.
- **Unsupported claims:** "same-day", "specialist", "expert" and "board-certified" join `validation.CLAIM_PATTERNS`.
  `auto_improve.scrub_claims` removes unsupported claim lines automatically, or queues a targeted Main AI rewrite of the affected ad
  group.
- **Landing pages:** a suggested page that is not among the crawled pages is verified once on the live site.
- **Measurement and budget:** these findings become readiness warnings and budget notes instead of decisions; open points are
  de-duplicated.
- **Test fixture:** the mock AI's incidental "Expert {service}" headline was changed (it is now a correctly flagged unsupported claim).

**Tests:**
- `test_policy_repair.py` (3): a real v26 policy error, two match-type violations on one keyword through a build, removal,
  revalidation, preserved details and the category-level stop;
- `test_auto_improve.py` (+3): claim removal, live landing-page retry, readiness split;
- `optimizationSummary.test.tsx` (+1).

**Test results (`242cf71`, full CLAUDE.md checks):** ruff clean · pytest 786 passed, 1 skipped · tsc clean, vitest 190 passed, vite build OK.

**Live:** not run on the real Kainer Vet account from this sandbox (`docs/LIVE_VERIFICATION.md` §11).

---

## 0.9 Shared negative-keyword list fix (2026-11-24)

**Cause (verified):** `RealGoogleAdsAdapter.build_operations` removed the key `type` from every operation (`_APP_ONLY`), because on
criteria and assets it is an app-side label. On `SharedSet` it is a required input: in the v26 Python protobuf the field is `type_`,
JSON name `type`. So validate-only reported:
- "The required field was not present" for the shared set;
- "Resource was not found" for every operation that referenced its temporary resource (the three shared criteria and the
  `CampaignSharedSet`).

The references, customer ID, temporary IDs and ordering were already correct. `partial_failure` is `False` (atomic), which is right
for dependent temporary resources.

**Also found:** `list_resources("shared_set")` had no GAQL, so an existing list was never reused and each campaign would have created a
duplicate list (a duplicate-name error on the second campaign).

**Changes:**
- `type` is kept for `shared_set`, `ad_group` (`SEARCH_STANDARD`, which was silently dropped too), `conversion_action` and
  `campaign_budget`.
- The `shared_set` GAQL is added. Only an enabled `NEGATIVE_KEYWORDS` list (the type a `CampaignSharedSet` attaches) is reused; a
  same-named list of another type gets a distinct new name.
- `free` is not put in a new list when the business verifiably offers something free; otherwise the jobs / diy / free strategy is
  unchanged.
- `validation.batch_integrity` blocks unresolved or forward temporary references, duplicate temporary IDs and missing required fields
  before the final review.
- Schema conformance also matches JSON field names.

**Tests:** `test_call_asset_serialization.py` covers all five errors with the real v26 protobuf, plus list reuse, the account-level
guard, the free-offer case and batch integrity.

**Test results (`3526f0d`, full CLAUDE.md checks):** ruff clean · pytest 780 passed, 1 skipped · tsc clean, vitest 189 passed, vite build OK.

**Live:** not run against the real account (`docs/LIVE_VERIFICATION.md` §10).

---

## 0.8 Fully autonomous campaign refinement (2026-11-24)

| Problem | Root cause | Fix |
|---|---|---|
| `ParseError: … repeated field ad_schedule_targets must be in [] which is {} at Asset.call_asset` | `planner.build_campaign_payload` put `business.business_hours or {}` (a dict) into `call_asset.ad_schedule_targets`, a repeated `AdScheduleInfo` field. `ParseDict` rejects any dict there; reproduced with the real google-ads v26 protobuf. | The call asset gets the parsed schedule entries (the same ones as the campaign's AD_SCHEDULE criteria) when the campaign runs on business hours; otherwise the field is omitted. `RealGoogleAdsAdapter.conform` checks every repeated field against the protobuf descriptor before `ParseDict`: an empty one is dropped; an object where a list is required raises an error naming the field. A whole planner payload is tested through `build_operations` with real v26 messages. |
| The team had to accept / reject Challenger findings | The workflow showed every finding with per-finding controls. | Compact *AI optimization summary* (stored outcomes and validation status). The per-finding controls are removed from the workflow; findings sit in an admin-only, collapsed audit trail (read-only). Records are kept. |
| Bad dental recommendations | The screening rules did not know conversion values, verified hours, free offers or credentials; removals were checked only through machine-readable fixes. | New evidence-based rejections, covering every dental case listed in §9 of `docs/LIVE_VERIFICATION.md`. A deterministic negative-conflict check runs after every applied change. Justified ad-copy findings are rewritten by the Main AI for only the affected ad group; the rewrite is accepted only if it passes deterministic checks. |
| "free" negative added by default | Consolidation always added `jobs`, `diy`, `free`. | `free` is added only when no verified fact mentions a free offer. |
| Keywords without a historical CPC treated as weaker | Campaign eligibility and forecast inputs were mixed. | `forecast_eligible` / `forecast_reason` are separate from `selection_status`. The breakdown lists `forecast_keywords` and `excluded_from_forecast` and never assigns spend without a CPC. Measurable keywords win ties in ranking. |

**Tests added:**
- `test_call_asset_serialization.py` (3, real v26 protobuf);
- dental regressions in `test_auto_improve.py` (2);
- the missing-CPC unit test;
- `optimizationSummary.test.tsx` (3);
- `finalReview.test.tsx` updated.

**Test results (`91bc32f`, full CLAUDE.md checks):** ruff clean · pytest 776 passed, 1 skipped · tsc clean, vitest 189 passed, vite build OK.

**Known test-isolation issue (pre-existing):** `test_integration_architecture.py::test_keyword_planner_dependency_chain_is_explicit`
fails when run after certain other tests in a `-k` subset. It also fails on the baseline without these changes, and it passes alone and
in the full suite.

**Live:** not verified on the real dental and Software Pro tasks from this sandbox (`docs/LIVE_VERIFICATION.md` §9).

---

## 0.7 Autonomous Challenger, transparent budget, frontend stability (2026-11-24)

| Problem | Root cause | Fix |
|---|---|---|
| White page; `Scene3D-….js` returned `text/html`; "Failed to fetch dynamically imported module" | nginx `location / { try_files $uri /index.html; }` answered a missing hashed chunk (old name after a redeploy, or a Codespaces port-login / 401 response) with the HTML shell and HTTP 200. The shell had no cache headers, so a stale `index.html` kept requesting old chunk names. The lazy 3D import had no error boundary, so its rejection unmounted the whole app. Reproduced in Chromium against the old config (the exact console error). | `/assets/*` returns a real 404 (never the shell), hashed assets are `immutable`, the shell is `no-cache`. `lazyWithRetry` retries once, then raises a ChunkLoadError. Error boundaries: the 3D scenes fall back to 2D; route (reset on navigation), app root and every approval section. A chunk failure offers a manual "Reload the page", never an automatic reload. |
| The Challenger produced 10–15 objections for the team to resolve one by one | The Challenger only reported. Its edits were applied only when a person clicked, and nothing screened false positives. | `auto_improve` bounded repair cycle in the Challenger step: screen findings against evidence and known false positives, apply safe verifiable edits (keywords eligible in research, verified landing pages, negatives that block nothing) to a new version, fix Google Ads limits in code, one re-review, at most 2 rounds. Budget, bidding and scope stay with the team. Everything is recorded (`plan.challenger.auto_improvement`, ChallengerResolution rows with no actor). |
| AD_LENGTH (path2 > 15) needed a person | Length errors went to an AI fix or the team. | `technical_fixes`: display paths shortened at word boundaries; over-long headlines and descriptions dropped or shortened; counts enforced. Final URLs are never changed. Validation applies these before any AI fix. |
| NO_AD_SCHEDULE blocked when no hours were recorded | A missing schedule was always a blocker. | No verified hours: an explicit all-day schedule (stated as the default, changeable in review); hours are never invented. Recorded but unreadable hours still block. |
| $1,500 → $3,600 pressure; forecast not explained | An "unrealistic" forecast stopped the task at AWAITING_BUDGET_DECISION. The decision screen did not show the keyword inputs. | The team's budget is kept and nothing waits for a decision. The breakdown has: *Within your current budget* (allocation, prioritised option, diagnosis of the gap), an *Optional higher-budget scenario* (team approval through a plan edit) and a versioned calculation reconciled with the stored analysis. The budget analysis sits above any decision, with keyword filters and inclusion reasons. |
| Final review showed the original draft plus objections | The approval page was ordered by internal sections. | Readiness, final campaign (keyword popovers on hover, focus or tap), budget, targeting / schedule / tracking, applied improvements, remaining blockers, edits, approval. The audit trail is collapsed. |

**Test results (`101caa3`, full CLAUDE.md checks):** ruff clean · pytest 770 passed, 1 skipped · tsc clean, vitest 186 passed, vite build OK.

**Tests added:**
- Backend: `test_auto_improve.py` (5).
- Updated, as the requirements changed them:
  - schedule tests (the all-day default);
  - the budget-decision test (the team budget is kept; the higher budget is only an option).
- Frontend: `chunkFailure.test.tsx` (3), `finalReview.test.tsx` (3); updated approval and budget tests.

**Not verified live:**
- the Codespace browser (the stale-chunk behaviour was reproduced against nginx serving the real build in Chromium here);
- the Software Pro task itself.

Steps: `docs/LIVE_VERIFICATION.md` §8.

---

## 0.6 Keyword Planner average CPC and classifier deployment (2026-11-24)

**Avg CPC.** google-ads 35.1.0 (API v26) defines `KeywordPlanHistoricalMetrics.average_cpc_micros` (with field presence) and
`HistoricalMetricsOptions.include_average_cpc`. Three gaps in `main` hid the value:
1. **Not requested or read:** the request never set `include_average_cpc`, and the adapter never read `average_cpc_micros`.
2. **Dropped downstream:** a value extracted in the adapter alone is lost, because the audit row, `planner_metrics` and the report read
   only `cpc`.
3. **Presence check broken:** `_present` used the proto-plus `type(m).pb(m)` call, which fails on the raw protobuf messages this client
   uses (`use_proto_plus=False`). An omitted field therefore read as 0, and the competition enum showed as an integer ("2" = LOW).

Now:
- the request sets `include_average_cpc`;
- the value is read only when present and stored as `cpc` (USD) with `cpc_kind = historical_average_cpc` and the raw
  `average_cpc_micros`;
- the report's **Avg CPC (historical)** says *not returned* when Google omitted it;
- **Planning CPC** (the bid midpoint, labelled as an estimate) is separate;
- the budget breakdown sets `historical_avg_cpc` only from Google's value;
- the Keyword Metrics section states how many keywords got a historical CPC;
- `cli kp-probe CUSTOMER_ID "seed"` shows, from one live request, whether Google returns it.

**Classifier.** The screenshot's table (2026-11-24 07:59) was classified by the old rules. "machine learning and" was dropped as a near
duplicate instead of being rejected as a fragment, which the new rules do first. So the Codespace either ran a build from before
`774e234` or reused stored research: only *Refresh research* reclassified. Now:
- the classifier is versioned;
- every keyword audit stores its inputs;
- stored research from an older version is reclassified (no provider call) when a task reuses it, and the change is recorded
  (`reclassified`).

Verified (`dd88ff9`, full CLAUDE.md checks): ruff clean · pytest 765 passed, 1 skipped · tsc clean, vitest 180 passed, vite build OK.

Steps: `docs/LIVE_VERIFICATION.md` §7. Whether Google returns `average_cpc_micros` for these keywords is **not verified** from this
sandbox.

---

## 0.5 Live Codespace regressions (2026-11-24, second pass)

| Failure | Root cause (verified in code) | Fix |
|---|---|---|
| FMD Cabinets: `UniqueViolation performance_snapshots_level_entity_external_id_date_source_type` | The keyword metrics query keyed snapshots by `ad_group_criterion.criterion_id` alone. Google reuses keyword criterion IDs across ad groups (and advertisers), and the unique key had no account. So two ad groups with the same keyword on one day collided inside one batch; the same keyword in two advertisers collided across tenants. The sync inserted after an in-memory lookup that missed rows added in the same batch. | Keyword / ad snapshot IDs are `adGroupId~id`. Migration `0022` makes the key `(google_ads_account_id, level, entity, date, source)` (constraint only). Each batch is de-duplicated by the full key and written with `INSERT … ON CONFLICT DO UPDATE`. A per-account advisory lock covers concurrent runs. Savepoints keep stored data on any failure. A sync is SUCCEEDED only when every row read was stored. |
| Napollo: bare "Google Ads rejected the request", then "This account has no campaigns" | Structure sync read budgets, ads, ad groups, criteria and conversion actions as required reads, before campaigns. Any one failing read failed the account, so no campaign was stored and the page reported "no campaigns". No record said which request failed or with which query. Campaign budgets were never read (`campaign_budget` had no GAQL). | Customer and campaigns are required; every other read is optional and named (`PARTIAL`). Every step is traced, including the GAQL. `cli sync-trace CUSTOMER_ID [--twice]` and the account page's *Sync diagnostics* show the failed operation with Google's code, message, request ID, manager and query. The page shows *sync failed* or stale data, never "no campaigns" after a failure. **The exact Napollo request must be read from `sync-trace` in the Codespace** (not reachable from the development sandbox). |
| Software Pro: $3,050 / 3.5 leads per week vs 0 of 21 keywords with a usable CPC | `feasibility.run` fell back to a hard-coded CPC ($8 / $6 / $4.50, `default_assumptions`) when no bids existed. The post-draft analysis stayed "provisional" because volumes were measured, so the workflow kept the assumption-based budget while the read-only breakdown (correctly) had none. US-wide DataForSEO volumes were counted as New York demand. | No default CPC after drafting: without a usable CPC (or account history) the forecast is *unavailable* and feasibility is `INSUFFICIENT_DATA`. Feasibility uses the breakdown's planning CPC, so both agree. Volumes are tagged *targeted area* / *national* / *other area*; national ones are context only. Per-keyword measurement coverage is reported. |
| Educational / generic keywords as commercial | Any service-labelled phrase of two or more words became "high-intent commercial". | Fragments are rejected. Educational wording is rejected. Topic-only phrases (no full service name, no provider or buying word) and roles without hiring wording are research-only. Search volume never implies intent. |
| Constructed final URLs; phone numbers in ads | The landing-page check accepted any path when no pages were known, and sitelink URLs were never checked; a soft 404 redirecting to the home page passed. Phone numbers were caught only at validation, after a version was created. | Validation `FINAL_URL_UNVERIFIED`: ads and sitelinks must use pages the website audit read, a service's recorded page or the home page. Redirects to another page fail `LANDING_PAGE`. Drafting rejects phone numbers in ad text (stage check) and strips any remaining number, keeping the rest of the line and turning the call asset on. |
| Competitor shortlist; Challenger | Education, event and blog domains and "Top 10"-style results were not excluded. Challenger negatives were not compared with the plan. Consolidation dropped a negative only if it equalled a keyword. | New exclusions plus title rules (never for client-named competitors). Challenger findings are screened: redundant negative, a negative blocking a plan keyword, retired Google Ads behaviour → *Rejected by rules* (still visible, advisory). Consolidation drops any negative that would block a plan keyword. |

**Test results** (full CLAUDE.md checks, isolated worktree, disposable PostgreSQL): `774e234` ruff clean · pytest 760 passed, 1 skipped, 1 failed (a request-context assertion that predated the added GAQL field; fixed in the next commit, file re-run: 2 passed) · tsc clean, vitest 180 passed, vite build OK.

**Test results (`101caa3`, full CLAUDE.md checks):** ruff clean · pytest 770 passed, 1 skipped · tsc clean, vitest 186 passed, vite build OK.

**Tests added:**
- `test_monitoring_sync_repeatable.py` (PostgreSQL):
  - consecutive and overlapping windows;
  - in-batch duplicates and the same keyword ID in two accounts;
  - two concurrent runs;
  - partial failures keeping campaigns and metrics;
  - a failed sync naming its operation and keeping stale data.
- `test_software_pro_regression.py`: keyword intent, phone numbers, final URLs and redirects, competitor exclusions, Challenger screen.
- Budget tests updated to the no-default-CPC rule. The Napollo DataForSEO test now asserts that US-wide volumes are not New York
  demand.
- Frontend: sync diagnostics, stale state, measurement coverage and national context.

**Not verified live** (this sandbox cannot reach the Codespace, its database or Google Ads):
- the Napollo failing request (`sync-trace`);
- two consecutive FMD syncs (`sync-trace --twice`);
- real metrics on the Monitoring page;
- the stored Software Pro forecast against `budget-breakdown`.

Steps: `docs/LIVE_VERIFICATION.md` §6. Monitoring is not claimed fixed until the Codespace syncs real account data.

Supabase production is still at 0016 (0017–0022 additive / constraint-only; apply only with the owner's approval). No Oracle
deployment, credential change or Google Ads write.

---

## 1. Project overview and objectives

An AI-assisted, **safety-first Google Ads management platform** for a digital marketing agency (Napollo Software Design) managing
lead-generation **Google Search** campaigns for local-service clients, mainly in the USA.

It covers the whole lifecycle:

- Client onboarding (client profile, services, competitors, service areas, business hours).
- Audits: website, Business Profile, competitors, conversion-measurement audit.
- Keyword research with measured metrics only.
- Budget feasibility and financial modelling.
- AI campaign drafting with an independent **Challenger AI**.
- Deterministic validation, then human approval of the **exact payload**.
- **Paused-first** execution with read-back verification.
- Monitoring, emergency brake, weekly reviews, A/B experiments and a learning loop.
- A conversational per-client agent workspace.

**Core principles (owner requirements, enforced in code and tests):**
- Nothing changes in Google Ads without approval. Real writes are disabled in V1.
- **Real data only.** There is no mock mode and no demo data at runtime. Test fakes live only in `backend/tests/fakes`.
- **Never invent metrics.** A metric no provider returned is shown as unavailable or "not measured", with the reason.
- Every finding carries its source, retrieval time and verification status. AI suggestions alone never count as verified.

---

## 2. Architecture and technology stack

| Layer | Technology (verified versions where shown) |
|---|---|
| API | FastAPI (Python; local venv 3.13, CI and Docker 3.12), Pydantic v2, pydantic-settings |
| Database | PostgreSQL 16 locally / in Docker; **Supabase Postgres 17** project exists. SQLAlchemy 2, Alembic (migrations `0001`–`0016`). Row-level security is enabled on all tables in Supabase with no policies, intentionally: the backend connects as table owner and the public Data API must not read app data. |
| Jobs | Celery worker and beat, Redis 7 broker |
| Google Ads | `google-ads` Python client (`backend/app/adapters/google_ads/real.py`). MCC hierarchy discovery, per-account login-customer-id, GAQL, `validate_only` mutate. |
| AI | Provider adapters in `backend/app/adapters/ai/providers.py`: Groq, Anthropic (Claude), OpenAI, Gemini, DeepSeek, Mistral, xAI, OpenRouter. Two configurable **roles**, **Main AI** (drafts) and **Challenger AI** (independent review), stored encrypted in the DB with per-role token caps. |
| Research | DataForSEO, SerpApi, Tavily, Brave Search, search suggestions (Google/Bing/DuckDuckGo autocomplete), OpenStreetMap (Nominatim/Overpass), Geoapify, Google Places, PageSpeed, a website crawler (optional Playwright rendering), and web fetch |
| Frontend | React 18.3.1, TypeScript 5.6, Vite 5.4, Tailwind 3.4, TanStack Query 5, three.js 0.169 (live 3D research and drafting scenes), Vitest 2.1 |
| Deployment | `docker-compose.yml` with 6 services (postgres, redis, backend, worker, beat, frontend on nginx). Codespaces dev container (`.devcontainer/`). GitHub Actions `CI` and `Dev container` workflows. |

**Request flow of a campaign build** (`backend/app/services/tasks_service.py`), one step after another:

1. Intake.
2. Audits (website, competitors with verification records, Business Profile/geo).
3. Measurement audit.
4. Intelligence record (ten modules, readiness decision).
5. Keyword research: Keyword Planner → discovery → DataForSEO ideas and metrics → classification → measurement coverage.
6. Feasibility (financial engine).
7. AI draft: Main AI, in staged batches when token limits require.
8. Challenger review.
9. Comparison with the human plan.
10. Payload build (`planner.build_campaign_payload`, including language, ad schedule and location criteria).
11. Deterministic validation (`validation.validate`).
12. Approval of the exact version.
13. Execution: paused-first, `validate_only` and read-back. Real writes are refused while disabled.

Every step emits **research events** (`research_events.emit`), persisted per run. The frontend's live views and each plan version's
evidence are built from them.

**Integration framework** (`backend/app/services/integrations_service.py`):
- A `PROVIDERS` spec per provider.
- Fernet-encrypted secrets in the `integration_configs` table, scoped to a workspace.
- Real **Test Connection** per provider, with per-step diagnostics.
- A dependency engine and honest display states.
- An `_ENV` fallback map from environment variables. **DataForSEO intentionally has no environment fallback**: its credentials live
  only encrypted in the DB.

**Adapter registry:** `backend/app/adapters/registry.py`. `registry.get(name)` raises `IntegrationNotConfigured` when a provider is
missing; there is never a silent mock fallback. Tests use `registry.override(...)`.

---

## 3. Existing features and completed work

63 commits on `main`. Grouped by area (newest areas last):

- **Foundation:**
  - Roles (Super Admin, Admin, Campaign Manager, Analyst); you cannot approve your own request.
  - Dev email sign-in (refused in production) and Google sign-in.
  - Activity log; approval workflow; emergency brake; safety rules.
- **Real-data-only transition:** mock adapters, mock world and demo seed moved to tests only. A `purge-demo-data` CLI removes old demo
  data (it never matches real clients).
- **MCC / accounts (migration 0006):**
  - Workspaces, Google Ads account hierarchy discovery and an account selector.
  - `GOOGLE_ADS_CUSTOMER_ID` retired.
  - Account binding is a single source of truth, and re-linking an account invalidates its approvals.
- **Integrations dashboard (0007):**
  - Per-field provenance and workspace-scoped credentials.
  - SMTP with test email; GA4 / Business Profile / Claude discovery.
  - Honest "Requires approval" states.
- **Intake V2:**
  - Conditional Business Profile URL; optional weekly target and budget.
  - Mandatory competitor name and website.
  - Preparing a campaign no longer needs a linked account; deployment does.
- **Financial engine:** deterministic formulas, three scenarios, budget recommendation (`/finance/analyse`).
- **Intelligence record (0008):** ten versioned, evidence-bearing modules and a readiness decision.
- **Agent workspace (0009):**
  - A conversational per-client thread with rules-first intent routing.
  - Run / reuse / skip planning, confirmations and resumable runs.
- **Monitoring:**
  - Anomalies, pacing, shortfall, search terms and recommendations.
  - A weekly report and a scheduled insights job.
- **Measurement audit (0010):** replaced the old tracking-status gate with findings and evidence.
- **Live research (0011–0012):** research events, provider cache and usage ledger; Tavily; free keyword and geo research; write-readiness model.
- **Frontend V2:** the "Ink & Petrol" design system and a live 3D research workspace (PR #1, merged).
- **AI roles (0013–0015):**
  - Main and Challenger roles across 8 providers.
  - Groq per-minute token fitting, staged drafting and Retry Draft.
  - Enforced manual token caps with an atomic ledger; usage per client.
- **SerpApi:** Google results, Maps, Ads Transparency; Keyword Planner diagnostics fixed.
- **Draft versions:** revise, regenerate, restore and compare; immutable versions; a new approval for each version.
- **Production lifecycle (0016):**
  - Challenger findings can be applied or dismissed.
  - Re-run actions; an approved, unpublished campaign can be expanded with a new ad group as its next version.
  - Token limits shown in the UI; the evidence appendix is captured per plan version; live drafting scene.
- **DataForSEO (`977be6b`):**
  - Seven endpoints, Basic auth, a 12 requests/minute throttle for Google Ads Live endpoints.
  - Per-keyword cache; competitor verification by search overlap.
- **Research and report overhaul (`321d5b8`, the ABC regression):**
  - DataForSEO 40104 handled as "account verification required", and a run stops after a blocking failure.
  - Keyword Planner access level recorded (Explorer, API disabled, project not authorized).
  - Ten-class keyword classification with geo filtering against service areas, selection status, near-duplicates and measurement coverage.
  - Competitor verification records; search engines, directories and platforms rejected.
  - A research-source verification record.
  - Language and ad-schedule criteria; blocking construction validation.
  - The report rebuilt as 10 collapsible sections with searchable data tables.

**Project Claude Code skills** in `.claude/skills/`: `ads-optimization`, `campaign-auditor`, `campaign-strategy`,
`conversion-analysis`, `frontend-design`, `google-ads-api`. They load automatically in a session opened on this repository.

---

## 4. Important technical decisions and why

| Decision | Reason |
|---|---|
| No mock or demo mode at runtime; fakes only in tests | The owner requires real data. Earlier versions mixed mock data into reports. |
| Missing metrics stay missing (null, "not measured"), never 0 or estimated | Fabricated metrics mislead clients. The AI receives `[keyword, volume, CPC]` triples where null means unknown, and the prompts say "Never invent or change these numbers". |
| Main AI and a separate Challenger AI; the final plan is assembled by rules, not by either AI | Independent review; agreement between two models is a signal, not proof. |
| Approval is bound to the exact payload version; any edit makes a new version that needs a new approval | Audit trail; no silent changes after approval. |
| Campaigns are created PAUSED; enabling needs its own approval; writes are disabled by flags plus a Super Admin authorisation | Safety-first V1. |
| Preparing a draft does not need a Google Ads account; deployment does | Agencies plan before account access exists. |
| Keyword Planner runs under a separately configured research customer, never a client account | Avoids borrowing client accounts for research. |
| DataForSEO credentials live only encrypted in the DB, never in `.env` or the frontend, and are never logged; the login is never returned by the API | The owner's security requirement. |
| DataForSEO connection test = free User Data API **plus** a free Keywords Data `locations` probe | User Data succeeds even for an unverified account, which made it show "Connected" wrongly (ABC case). |
| A blocking provider failure (verification, funds, auth) stops further calls of that provider for the rest of the run | The same refusal would repeat and waste paid or limited requests. |
| Out-of-area, job-seeking, excluded-service and competitor-name keywords are not sent for paid measurement | Measurement budget goes to campaign-eligible keywords. |
| Competitor status ladder (Discovered → SERP / Website / Market Verified, or Rejected) | "23 verified" when they were only discovered was misleading. |
| A missing ad schedule or location is a **blocking** validation error | It used to show as a dash in the report and was silently omitted from the payload. |
| Evidence is persisted per plan version (`CampaignPlan.evidence`, format version 2) | A version always shows what it was built from. |
| Direct-to-`main` workflow, no PRs | The owner's explicit, permanent instruction. |

More decisions: `docs/DECISIONS_REQUIRED.md`, `docs/GOOGLE_ADS_SAFETY_RULES.md`, `docs/REAL_DATA_ONLY.md`.

---

## 5. Repository structure and key files

```
CLAUDE.md                      owner's workflow rules (permanent)
README.md                      run instructions (some parts stale, see §8)
Makefile                       common commands
docker-compose.yml             6-service stack
.env.example                   every environment variable name (values are placeholders)
.devcontainer/                 Codespaces config
.github/workflows/ci.yml       backend (ruff + pytest), frontend (tsc, vitest, build), docker build
.github/workflows/devcontainer.yml
.claude/skills/                6 project skills
scripts/start.sh               creates .env, builds, starts, waits, bootstraps admin
scripts/live-tests.sh          read-only real-API tests (PASSED / NOT CONFIGURED / BLOCKED)
scripts/check-env.sh, create-env.sh
e2e/ui-smoke.mjs               browser smoke test against a running stack
docs/                          ~27 design and ops documents (start with SYSTEM_ARCHITECTURE, KNOWN_ISSUES, GOOGLE_ADS_SAFETY_RULES)
backend/
  app/main.py                  FastAPI app; API under /api/v1, docs at /api/docs
  app/cli.py                   create-super-admin, purge-demo-data, check-env
  app/core/                    config.py (settings), clock.py (time; tests shift it), env_audit.py, errors.py
  app/api/routers/             agent, ai_config, auth_users, core, integrations, mcc, ops, profiles, workflow
  app/adapters/                base.py (error classes), registry.py, google_ads/real.py, ai/{providers,claude,prompts,schemas}.py,
                               research/{dataforseo,serpapi,tavily,brave,suggest,geo,http}.py, crawler, places, pagespeed, notifications
  app/services/                business logic; key ones:
    tasks_service.py           campaign/task pipeline orchestration
    audits.py                  competitor audit, keyword research, build_context
    keyword_classify.py        10 keyword classes, geo filtering, near-duplicates
    competitor_verify.py       competitor verification records and exclusion list
    campaign_settings.py       location / language / ad schedule resolution and criteria
    dataforseo_research.py     DataForSEO research service (cache, blocking stop)
    planner.py                 draft + build_campaign_payload
    validation.py              deterministic validation, including construction blockers
    research_appendix.py       per-version evidence (source ledger, classification, settings)
    integrations_service.py    provider specs, connection tests, display states
    ai_service.py, ai_roles.py, competition.py, challenger*.py, drafting.py, token_caps.py
    safety.py, write_readiness.py, execution.py, approvals.py, emergency.py
  app/workers/                 celery_app.py, jobs.py
  migrations/versions/         0001 … 0016
  tests/                       unit, integration, api, contract, security, e2e, fakes; conftest.py
  live_tests/                  real-API tests (skipped unless configured)
  requirements.lock            hash-locked deps for the Docker image (regenerate with `make lock`)
frontend/
  src/pages/                   Agent, Approvals, Audits, Clients, Integrations, Planner, Tasks, Monitor, Weekly, …
  src/components/ResearchAppendix.tsx   the 10-section Campaign report
  src/components/report/DataTable.tsx   search / sort / filter / paginate table
  src/components/research/, campaignBuild/   live explorers and 3D scenes
  src/test/                    vitest suites
```

**Branches (verified):**
- `main` is the only active branch.
- Remote also has `fix/research-integrations`, `fix/research-integrations-v2` and `redesign/frontend-v2` (the last one merged via PR #1).
- PR #2 was **closed without merging** at the owner's request.
- The owner said to leave the leftover branches untouched; do not delete them without asking.

---

## 6. API integrations and environment variables (names only)

**From `.env.example` (verified list):**
- **App and safety:** `APP_ENV`, `LOG_LEVEL`, `GOOGLE_ADS_WRITES_ENABLED`, `AUTO_NEGATIVES_MODE`, `AUTO_NEGATIVES_DAILY_LIMIT`,
  `EMERGENCY_BRAKE_WRITE_MODE`, `AUTH_PROVIDER`.
- **Infrastructure:** `DATABASE_URL`, `COMPOSE_DATABASE_URL` (the database used inside Docker, e.g. the Supabase session pooler),
  `REDIS_URL`, `CELERY_TASK_ALWAYS_EAGER`.
- **Security:** `APP_SECRET_KEY`, `TOKEN_ENCRYPTION_KEY`, `CORS_ORIGINS`, `SESSION_COOKIE_SECURE`, `SESSION_TTL_HOURS`,
  `RATE_LIMIT_PER_MINUTE`, `AUTH_RATE_LIMIT_PER_MINUTE`, `BOOTSTRAP_ADMIN_EMAIL`, `ALLOWED_LOGIN_DOMAINS`, `GOOGLE_CLIENT_ID`.
- **Google Ads:** `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REDIRECT_URI`, `GOOGLE_ADS_REFRESH_TOKEN`,
  `GOOGLE_ADS_LOGIN_CUSTOMER_ID`. The code also reads `GOOGLE_ADS_RESEARCH_CUSTOMER_ID` for the Keyword Planner research customer; it
  is not in `.env.example`.
- **Research:** `GOOGLE_PLACES_API_KEY`, `PAGESPEED_API_KEY`, `TAVILY_API_KEY`, `SERPAPI_API_KEY`, `BRAVE_SEARCH_API_KEY`, `GEOAPIFY_API_KEY`.
- **AI:** `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_CHALLENGER_MODEL`, `GROQ_TPM_LIMIT`, `AI_DRAFT_MAX_OUTPUT_TOKENS`, `AI_STAGE_MAX_OUTPUT_TOKENS`,
  `AI_OUTPUT_TOKENS_BASE`, `AI_OUTPUT_TOKENS_PER_AD_GROUP`, `AI_CHARS_PER_TOKEN`, `AI_TOKEN_SAFETY_MARGIN`, `ANTHROPIC_API_KEY`.
- **Email:** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`.
- **Crawler:** `CRAWLER_MAX_PAGES`, `CRAWLER_MAX_DEPTH`, `CRAWLER_TIMEOUT_SECONDS`.
- **Tests only:** `TEST_DATABASE_URL`, a **disposable** database that the test suite wipes.
- **Supabase helper:** `backend/.env.supabase` holds `SUPABASE_DATABASE_URL`. The file is git-ignored.

**Configured in the app, not in env:**
- **DataForSEO** (API login and password): Integrations page only, stored encrypted.
- **AI role keys and models** (Main AI, Challenger AI, any of the 8 providers) and token caps: AI configuration page.
- Most providers can be configured on the Integrations page; that overrides the env fallback, and provenance is shown per field.

**Local secret files:** `.env`, `.env.bak` and `backend/.env.supabase` exist in the old environment and are git-ignored. **They
are not in the repository and will not transfer.** Recreate them from `.env.example` in the new environment.

The old local `.env` also has stale legacy names that the app no longer uses: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CUSTOMER_ID`,
`*_MODE` variables and `MOCK_SEED`. Do not copy them.

**Status of each external integration:**

| Integration | Status |
|---|---|
| Google Ads API | Code complete. The Cloud project has **Explorer** access, so Keyword Planner and some methods are refused. *Not verified in this session against the live account.* |
| DataForSEO | Code complete and tested with documented-shape fakes. Real API seen only with invalid credentials (HTTP 401). The **account needs verification (40104)**. *Metrics are unverified.* |
| Groq / Claude / other AI | Code complete. Live status depends on keys in the DB. *Not verified in this session.* Claude is broken in Docker and CI because `anthropic` is undeclared (§0.2). |
| SerpApi, Tavily, Brave, Geoapify, Places, PageSpeed, SMTP | Code complete with connection tests. *Live status not verified in this session.* |
| Supabase | Project `google-ads-ai-agent-v1` (ref `extfrctastbodivhiiei`, us-east-1) is ACTIVE_HEALTHY, with migrations through 0012. KNOWN_ISSUES says the runtime connection from the build sandbox could not be tested, and that a database password was once shared in chat and **should be reset**. *Whether that reset happened is unknown.* |
| Cloudflare | The owner asked about migrating to Cloudflare. A plan was given, but the Cloudflare connector was not installed and **no migration work was done**. |

---

## 7. Current development status

- Updated 2026-11-23: `main` includes the remediation in §0.2 (see `git log`). Earlier status below is from 2026-11-17/18.
- `main` = `321d5b8`, pushed; local and remote match; working tree clean (before this file was added).
- **Local verification on 2026-11-17 (old environment):**
  - Backend: `ruff` clean, full `pytest` passed.
  - Frontend: `tsc`, `vitest` (141 tests) and `vite build` passed.
- **GitHub CI:**
  - Backend job fails (2 tests, cause in §0.2).
  - Frontend and Docker build jobs pass.
  - The Dev container workflow passes.
- Write safety unchanged: writes disabled, auto-negatives in shadow mode, emergency brake simulated.
- Last completed work: the research pipeline, campaign quality and report overhaul driven by the **ABC Home & Commercial Services**
  campaign failure (details in §11).

---

## 8. Known bugs, issues and limitations

**Bugs and gaps:**
1. **`anthropic` and `httpx2` are not declared as dependencies.** CI is red, and Claude fails in Docker.
   `tests/integration/test_ai_providers.py` imports `httpx2` directly.
2. **Supabase migrations 0013–0016 are not applied.**
3. **Stale documentation:**
   - README says `alembic current` shows `0003 (head)`; head is `0016`.
   - The README lists Groq and Claude as separate integrations; they are now AI roles.
   - Parts of `docs/TEST_RESULTS.md` and `docs/IMPLEMENTATION_PROGRESS.md` are probably out of date (*not reviewed line by line*).
4. **Test order sensitivity:** the ledger uses `clock.now()`, which some fixtures time-shift, so "newest row" assertions depend on
   test order. Two DataForSEO tests were fixed for this; similar latent cases may exist.
5. **Plans created before `321d5b8`** have evidence format v1. Their report lacks classification, competitor records and settings,
   and says so. Research must be re-run, for example the real ABC task.
6. **New blocking rule:** a client with no business hours cannot get a campaign approved until hours are added, or the task sets
   `ad_schedule: "all_hours"`. Intended, but it affects existing clients. *There is no UI control yet for choosing "all hours"
   explicitly; it can only be set as a task field.*

**Limitations:**
- The keyword geo filter uses a built-in gazetteer (US states, ~150 major US cities, ~45 foreign places) plus the client's service
  areas. Small towns outside the area are not caught unless they are in the list. Ambiguous names (Reading, Mobile, Lincoln) were
  removed on purpose.
- Competitor "Website Verified" needs a crawl or page open. Discovered candidates are only opened for the first three web results, so
  many stay at SERP Verified or Discovered.
- The language criterion defaults to English when no language is set for the task or business.
- Real Google Ads writes have never been exercised. Execution has been tested only against the fake Google Ads world and `validate_only`.
- The ABC campaign's original data was never uploaded to the session. The regression test reconstructs it from the owner's description
  (0/662 measured, 40104, Explorer access, google.com as a competitor, missing location and schedule).
- More items in `docs/KNOWN_ISSUES.md`.

---

## 9. Pending tasks and priorities

| Priority | Task |
|---|---|
| ~~P0~~ | ~~Declare `anthropic` and `httpx2`, run `make lock`~~ — done 2026-11-23 (see §0.2) |
| P0 | Apply migrations 0013–0020 to Supabase (if Supabase is the deployment database). Confirm with the owner first. A backend container restart applies them automatically when `COMPOSE_DATABASE_URL` points there (§0.2). |
| P0 | Run `docs/LIVE_VERIFICATION.md` in Codespaces: real-site extraction checks for napollo.net and softwaredeveloperspro.com, and the real MCC checklist (all eligible accounts, linked or not) |
| P1 | Owner actions: verify the DataForSEO account; apply for Basic/Standard Google Ads API access; confirm the Supabase password was reset |
| P1 | After DataForSEO verification: Test Connection, then one real keyword run, and confirm "Research access: Ready" and measured rows |
| P1 | Re-run research on the real ABC task and review the new report with the owner |
| P2 | UI control for the explicit "run all days and hours" schedule choice, and a language selector, in the task or client form |
| P2 | Update README, TEST_RESULTS and KNOWN_ISSUES for 0016, AI roles, DataForSEO and the new report |
| P2 | Old task-list items never closed: provenance in agents and reports for Lead Generation / Outreach; live integration tests reporting NOT CONFIGURED / BLOCKED; a final audit for mock dependencies and hard-coded metrics. *Their current state is not verified; parts were likely covered by later work.* |
| P3 | Cloudflare migration, only if the owner confirms; needs the Cloudflare connector |
| P3 | Extend the geo gazetteer or use a geocoder to detect out-of-area towns |

---

## 10. Commands to run and test

**Full stack (Docker):**
```bash
bash scripts/start.sh
```
```bash
docker compose exec backend python -m app.cli create-super-admin you@example.com
```
Then open http://localhost:5173. API docs are at http://localhost:8000/api/docs.

**Without Docker** (the old cloud container ran Postgres and Redis locally):
```bash
pg_ctlcluster 16 main start
```
```bash
redis-server --daemonize yes
```
```bash
cd backend && .venv/bin/alembic upgrade head
```
```bash
make dev-backend
```
```bash
make dev-worker
```
```bash
make dev-frontend
```

**Required checks before every commit (from CLAUDE.md):**
```bash
cd backend && .venv/bin/ruff check app tests --select F,E9 && .venv/bin/pytest
```
```bash
cd frontend && npx tsc --noEmit && npx vitest run && npx vite build
```
- The backend tests need `TEST_DATABASE_URL`, a disposable database (default `postgresql+psycopg://app:app@localhost:5432/google_ads_agent_test`).
  The suite wipes it. Never point it at a real database.
- The full backend suite takes about 25–40 minutes locally (CI: ~3.5 minutes). Run it in the background.

**Other commands:**
```bash
make live-tests
```
```bash
make e2e
```
```bash
make lock
```
- `make live-tests` runs read-only real-API tests and needs credentials.
- `make e2e` runs the browser smoke test against a running stack.
- Run `make lock` after changing `backend/pyproject.toml`. It needs `uv`; the Docker build fails if the lock does not match.

**Setting up a fresh environment:**
```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```
```bash
cd frontend && npm ci
```

---

## 11. Context from previous conversations that is not in the code

**Owner rules (standing instructions):**
- **Workflow (permanent):** Request → Inspect → Implement → Test → Commit → Push to `main`.
  - No feature branches, no PRs, no merge workflow, and never ask the owner to merge.
  - Pull with `--ff-only` first; if there are conflicts or uncommitted changes you did not make, stop and report.
  - Never discard, stash, reset or overwrite the owner's work.
  - Never force-push or `git reset --hard`.
  - Do not deploy unless asked.
  - If branch protection rejects a push, stop and report the exact restriction.
- **Security:**
  - Never print secrets; never ask the owner to paste API keys into chat; never commit `.env` or keys.
  - Keep the owner's email address private.
  - DataForSEO credentials stay encrypted in the DB: never in `.env` or the frontend, never logged.
- **Safety:**
  - Keep `GOOGLE_ADS_WRITES_ENABLED=false`, `AUTO_NEGATIVES_MODE=shadow` and `EMERGENCY_BRAKE_WRITE_MODE=simulate`.
  - Do not enable Google Ads writes, publish campaigns or change billing.
  - Never run `docker compose down -v` against data you want to keep.
- **Data:**
  - Preserve existing Supabase data. Do not reset or seed Supabase.
  - Add no demo data, no mock fallbacks and no fabricated research data.
  - Do not remove existing integrations or change unrelated architecture.
  - Do not claim DataForSEO metrics work until tested with a verified real account.
- **Commit trailer used so far:** `Co-Authored-By: Claude …` plus a `Claude-Session:` link. A new account's session will give its own
  attribution lines; follow those.

**The ABC Home & Commercial Services case** (the latest failure the owner reported):
- 0 of 662 keywords were measured.
- DataForSEO returned 40104 on every request.
- Keyword Planner was refused because of Explorer access.
- google.com was listed as a competitor, and the client's own competitors were not reviewed.
- Keywords for other cities were kept.
- The report showed dashes for location and schedule.
- All causes were fixed in `321d5b8`. **The real ABC task has not been re-run since.**

**Owner preferences:**
- Senior marketing-director level analysis; professional, concise, human tone; challenge weak assumptions.
- Presentation-ready deliverables for strategies and reports.
- The owner works in SEO, PPC and social for international clients (mainly USA).

**Beta database:** browser verification used a separate local database, `google_ads_agent_beta` (old environment only). It does not
transfer.

**Cloudflare:** the owner asked to connect the repository to Cloudflare and migrate. Only a plan was discussed; it is waiting on the
owner and needs the Cloudflare connector.

---

## 12. Exact recommended next steps

1. **Set up the new environment and confirm the baseline:**
   - Clone, create the venv and `npm ci`.
   - Start Postgres and Redis, create the disposable test database, then run both check commands from §10.
   - Expected: the frontend passes. The backend passes only if `anthropic` and `httpx2` are installed; otherwise the 2 tests from §0.2 fail.
2. **Fix CI (P0):**
   - Add `anthropic` to `[project].dependencies` in `backend/pyproject.toml`. Pin a version compatible with the code in
     `app/adapters/ai/claude.py`, which uses `client.beta.messages.create(... fallbacks=...)` for `claude-opus-5*` models.
   - Make `tests/integration/test_ai_providers.py` build the mock transport without importing `httpx2`, or declare `httpx2` as a dev
     dependency only if the chosen `anthropic` version really needs it. *I could not verify which `anthropic` versions are built on
     `httpx2`.*
   - Run `make lock` and rebuild the Docker image. Push, and confirm the GitHub `CI` run is green.
3. **Supabase (P0, ask the owner first):**
   - Confirm which database production uses.
   - If it is Supabase, apply 0013–0016 with Alembic against the Supabase URL, or through the Supabase connector as done before.
     Name them in the same `gaa_v1_00NN_…` style.
   - Verify with `list_migrations`. Do not reset or seed anything.
4. **Ask the owner for status** on the DataForSEO verification, the Google Ads API access application and the Supabase password reset.
   Once DataForSEO is verified:
   - Run Test Connection; "Research access: Ready" means it works.
   - Run one BUILD_CAMPAIGN on a real client and check that keyword rows show `metric_source` `dataforseo:*` with timestamps.
   - Only then report DataForSEO as working.
5. **Re-run research on the real ABC task** and go through the new 10-section report with the owner:
   - Overview blockers; Settings (add business hours); keyword coverage; competitor verification.
6. **Add UI for the schedule and language choices** (P2) so a missing schedule can be fixed without editing task fields.
7. **Refresh the docs** (README, TEST_RESULTS, KNOWN_ISSUES, DATABASE_SCHEMA for 0013–0016) in the same commit style.

---

## 13. What I could not verify

- Website extraction on the real napollo.net and softwaredeveloperspro.com, and the remediation against a real MCC (2026-11-23):
  both are blocked from the sandbox. Use `docs/LIVE_VERIFICATION.md`.
- Live behaviour of any real external API in this session (Google Ads, Groq, Claude, SerpApi, Tavily, Brave, Places, PageSpeed,
  Geoapify, SMTP). DataForSEO was seen only returning 401 for invalid credentials.
- Whether the deployed or production app (if any) uses Supabase or the bundled Postgres, and whether it is running at all.
- Whether the Supabase database password was reset after it was exposed in an earlier chat.
- Which AI provider keys and models are currently configured in the DB for the Main and Challenger roles.
- The real ABC campaign data (never uploaded) and the current state of that task in the owner's database.
- Whether the three old open task-list items (§9, P2) are already covered by later commits.
- The `anthropic` / `httpx2` version relationship needed for the CI fix.
- The contents of git-ignored local files (`.env`, `.env.bak`, `backend/.env.supabase`). Only variable names were read, never values.
