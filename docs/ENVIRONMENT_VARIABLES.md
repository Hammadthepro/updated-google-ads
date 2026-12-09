# Environment variables

Generated from `backend/app/core/env_audit.py` by `python -m app.cli docs-env` (a unit test fails if this file is out of date).

**Check your own file at any time (prints no values):** `bash scripts/check-env.sh` (or `cd backend && python -m app.cli check-env`). Exit code 1 means an error. `--file-only` audits just the file, `--json` is machine-readable.
**Fill blank values from your environment variables / Codespaces secrets:** `cd backend && python -m app.cli populate-env` (names only are printed; existing values are kept; safety switches are never loosened).

## How configuration is loaded
1. `<repo root>/.env`, then `./.env` (e.g. `backend/.env`); later files win. This works wherever the backend is started from.
2. Real environment variables (Docker Compose `env_file`, Codespaces/cloud secrets, your shell) override the files. If a variable is set in both, the environment wins — change it where it is set.
3. Blank values mean “use the default”. Quotes and surrounding spaces are trimmed. `GAA_ENV_FILE=<path>` loads only that file; `GAA_ENV_FILE=none` loads none (tests).
4. Credentials entered on the **Integrations** page are stored encrypted in the database and win over these variables. The page refuses to save credentials until `TOKEN_ENCRYPTION_KEY` (or a random 32+ character `APP_SECRET_KEY`) is set.

## One Google OAuth client for sign-in and the Google connections
| | App login (Continue with Google) | Google Ads / GA4 / Search Console connect buttons |
|---|---|---|
| Client | the company OAuth client saved once on the platform Integrations page; `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` (or `GOOGLE_ADS_CLIENT_ID` / `GOOGLE_ADS_CLIENT_SECRET`) are only the fallback | the same client |
| Flow | Better Auth OAuth; redirect URI `<APP_URL>/api/auth/callback/google` | Authorization-code flow with PKCE; redirect URI `<app origin>/api/v1/integrations/google/callback` |
| Grants | One consent: identity + Google Ads + Analytics (read-only) + Search Console (read-only). After sign-in the workspace's connections are set up from that grant. | Same scopes, requested all at once ("Connect Google") or per product. Read/API access only: writes stay behind approvals, off-by-default keys and kill switches. |

## Google Ads: no developer token
Google **sunset developer tokens on 2026-09-09** ([official guide](https://developers.google.com/google-ads/api/docs/api-policy/developer-token)). Sending one is optional and ignored, so the app neither requires nor sends `GOOGLE_ADS_DEVELOPER_TOKEN`. What matters now is the **API access level of the Google Cloud project that owns your OAuth client** (Test, Explorer, Basic or Standard), shown on the Google Ads API Overview page in Cloud Console:
- Test access works with Google Ads *test accounts* only. Calling a production account returns `CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION`; the Integrations page then tells you to use a test account ID or apply for a higher access level. Keyword Planner services need Basic or Standard access.
- The Google Ads API must be enabled in that project; the connection test says so if it is not.
- The Google API does not expose the access level, so the dashboard shows what the real responses prove (API enabled; test-only / production account readable) and links to the Overview page.

## Google Ads IDs
Client accounts are **not configured in `.env`**. Connect Google Ads on the Integrations page, choose your manager (MCC) there, and the app discovers every client account below it (`customer_client`) and stores them in the database. `GOOGLE_ADS_LOGIN_CUSTOMER_ID` is only an optional pre-selection of the manager. `GOOGLE_ADS_CUSTOMER_ID` was removed. Dashes are accepted and removed; IDs are stored as 10 digits.

## AI (OpenRouter)
The Main AI is **OpenRouter only**. Enter the OpenRouter API key and choose a model on the AI settings page (admin): the key is stored encrypted with `TOKEN_ENCRYPTION_KEY` and never returned. The page lists the models your key can use and sends a real request before the Main AI is activated. There is no second AI and no reviewer: the Main AI drafts, code validates, a person approves. See https://openrouter.ai/models.

## Checklist

### Core

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `APP_ENV` | optional | `development` | development | test | staging | production. production switches on the safety guards. | core/config.py, main.py |
| `LOG_LEVEL` | optional | `INFO` | Python log level. | main.py |
| `APP_URL` | optional | `http://localhost:5173` | Public address of the app (links in emails, Creem return URL, OAuth callbacks). | auth service, services/saas/billing.py |

### Safety

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `GOOGLE_ADS_WRITES_ENABLED` | optional | `false` | Key 1 of 2 for real Google Ads writes. Keep false until you are ready; a Super Admin must also authorise. | services/safety.py, integrations_service.py |
| `AUTO_NEGATIVES_MODE` | optional | `shadow` | shadow = negatives are only proposed; active = safe negatives may be applied (also needs a system setting). | services/safety.py, optimization.py |
| `AUTO_NEGATIVES_DAILY_LIMIT` | optional | `25` | Maximum automatic negatives per day. | services/optimization.py |
| `EMERGENCY_BRAKE_WRITE_MODE` | optional | `simulate` | simulate | disabled | real — what the emergency brake does to Google Ads. | services/emergency.py, safety.py |

### Infrastructure

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `DATABASE_URL` 🔒 | **required** | — | PostgreSQL connection string (local Postgres or the Supabase Session Pooler). | db/session.py, migrations |
| `COMPOSE_DATABASE_URL` 🔒 | optional | — | Docker Compose / Codespaces only: DATABASE_URL for the containers (blank = the bundled postgres). | docker-compose.yml |
| `REDIS_URL` | **required** | `redis://localhost:6379/0` | Redis for Celery and rate limits. | main.py, workers/celery_app.py |
| `CELERY_TASK_ALWAYS_EAGER` | optional | `false` | true runs background tasks inline (tests / no worker). | workers/celery_app.py, workflow.py |

### Security

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `APP_SECRET_KEY` 🔒 | when: APP_ENV is not development/test, or you save credentials on the Integrations page | — | Signs sessions and, if TOKEN_ENCRYPTION_KEY is blank, derives the credential-encryption key. Required (32+ random chars) outside development. | adapters/ads_oauth, config.py |
| `TOKEN_ENCRYPTION_KEY` 🔒 | when: production, or saving credentials on the Integrations page | — | Fernet key that encrypts credentials saved on the Integrations page. Required in production. | adapters/ads_oauth/__init__.py |
| `CORS_ORIGINS` | optional | `http://localhost:5173` | Comma-separated browser origins allowed to call the API. | main.py (cors_origins) |
| `SESSION_COOKIE_SECURE` | optional | `false` | true sends the session cookie over HTTPS only. Must be true in production. | main.py, auth_users.py |
| `BETTER_AUTH_SECRET` 🔒 | when: production | — | Signs Better Auth session cookies (32+ random chars). Blank = APP_SECRET_KEY. | auth/src/config.ts, services/auth_bridge.py |
| `SESSION_TTL_HOURS` | optional | `168` | Login session lifetime. | auth/src/auth.ts |
| `RATE_LIMIT_PER_MINUTE` | optional | `300` | API requests per minute per client. | main.py |
| `AUTH_INTERNAL_URL` | optional | `http://auth:3001` | Internal address of the auth service (used to import the Google sign-in grant). Never publish it. | services/saas/google_signin_import.py |
| `AUTH_RATE_LIMIT_PER_MINUTE` | optional | `30` | Login attempts per minute per client. | main.py |

### Sign-in

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `BOOTSTRAP_ADMIN_EMAIL` | optional | — | This account becomes the platform Super Admin at its first sign-in (while none exists). | services/saas/provisioning.py |
| `ALLOWED_LOGIN_DOMAINS` | optional | — | Comma-separated email domains allowed to use the app (blank = anyone can sign up). | services/saas/provisioning.py |
| `GOOGLE_CLIENT_ID` | optional | — | Fallback OAuth Web client ID, used when no Google client is saved on the admin Integrations page. One client powers 'Continue with Google' AND the Ads/GA4/Search Console connections. | auth/src/auth.ts |
| `GOOGLE_CLIENT_SECRET` 🔒 | optional | — | Client secret of the fallback Google client above. | auth/src/auth.ts |
| `MAIL_DEV_HOST` | optional | — | Development only: host:port of a local mail catcher (the bundled Mailpit) used by the auth service when SMTP_HOST is blank. | auth/src/config.ts |

### Payments

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `CREEM_API_KEY` 🔒 | when: paid plans | — | Creem API key (creem_test_... = sandbox). Without it plans cannot be bought. | services/saas/creem.py |
| `CREEM_WEBHOOK_SECRET` 🔒 | when: paid plans | — | Creem webhook signing secret (Developers > Webhooks). Webhooks without a valid signature are refused. | services/saas/creem.py |
| `CREEM_API_BASE` | optional | — | Override of the Creem API base URL (blank = chosen from the key). | services/saas/creem.py |
| `SALES_CONTACT` | optional | — | Email address or https:// link for the "Contact sales" card on the pricing page. Blank = the card shows without a button. | services/saas/plans.py |

### Google Ads

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `GOOGLE_ADS_CLIENT_ID` | when: real Google Ads | — | OAuth client ID used to authorise Google Ads (and GA4 / Business Profile). NOT the sign-in client. | integrations_service.py |
| `GOOGLE_ADS_CLIENT_SECRET` 🔒 | when: real Google Ads | — | OAuth client secret for the Google Ads client above. | integrations_service.py |
| `GOOGLE_ADS_REDIRECT_URI` | optional | — | OAuth redirect URI registered for the Ads client. Blank = <app origin>/api/v1/integrations/google/callback. | integrations_service.py (oauth_redirect_uri) |
| `GOOGLE_ADS_REFRESH_TOKEN` 🔒 | when: real Google Ads | — | Refresh token for the Google user that can access the accounts (or use Connect with Google on the Integrations page). | integrations_service.py |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | optional | — | OPTIONAL default manager (MCC) ID, 10 digits. The manager is normally chosen on the Integrations page and stored in the database; this is only a pre-selection for new deployments. | integrations_service.py, adapters/google_ads/real.py |

### Website research

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `GOOGLE_PLACES_API_KEY` 🔒 | optional | — | Places API (New) key for competitor and Business Profile research. | integrations_service.py |
| `PAGESPEED_API_KEY` 🔒 | optional | — | PageSpeed Insights key (works without one at a low quota). | integrations_service.py |

### Research

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `TAVILY_API_KEY` 🔒 | optional | — | Tavily web search key (optional; the Integrations page is preferred). | integrations_service.py |
| `SERPAPI_API_KEY` 🔒 | optional | — | SerpApi key: public Google results (organic, sponsored ads, related searches, autocomplete, Maps) for research. Optional; can also be saved encrypted on the Integrations page. | adapters/research/serpapi.py |
| `BRAVE_SEARCH_API_KEY` 🔒 | optional | — | Brave Search API key: fallback web search when Tavily is missing or fails (metered). | integrations_service.py |
| `GEOAPIFY_API_KEY` 🔒 | optional | — | Geoapify places/geocoding key (optional; the Integrations page is preferred). | integrations_service.py |

### AI

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `AI_DRAFT_MAX_OUTPUT_TOKENS` | optional | — | Output-token budget (max_tokens) of a one-request campaign draft. Default 6000. | services/drafting.py |
| `AI_REASONING_EFFORT` | optional | — | Reasoning for OpenRouter models that reason: low (default), medium, high, off (no reasoning), or default (OpenRouter decides). Hidden reasoning tokens count against each request's output limit. | adapters/ai/providers.py |
| `AI_REASONING_MAX_TOKENS` | optional | — | Hard cap on hidden reasoning tokens per AI request (default 1024), added on top of the answer's own budget. 0 uses AI_REASONING_EFFORT's level instead. | adapters/ai/providers.py |
| `AI_STAGE_MAX_OUTPUT_TOKENS` | optional | — | Output-token budget of one stage of a staged campaign draft. Default 4000. | services/drafting.py |
| `AI_DRAFT_MODE` | optional | — | staged (structure, then one request per ad group) or auto (one request when it fits). Default staged. | services/drafting.py |
| `AI_DRAFT_MAX_REQUESTS` | optional | — | Hard cap on AI requests for one campaign draft (stages and retries). Default 40. | services/drafting.py |
| `AI_DRAFT_MAX_OUTPUT_TOTAL` | optional | — | Hard cap on output tokens spent on one campaign draft. Default 120000. | services/drafting.py |
| `AI_OUTPUT_TOKENS_BASE` | optional | — | Expected campaign-level output (including reasoning) per draft request, used to size requests. Default 1500. | services/drafting.py |
| `AI_OUTPUT_TOKENS_PER_AD_GROUP` | optional | — | Expected output per ad group (keywords, negatives, one ad), used to size requests. Default 800. | services/drafting.py |
| `AI_EXTRACT_MAX_OUTPUT_TOKENS` | optional | — | Answer budget of a services extraction request (the capped reasoning is added on top). Default 3000. | services/ai_service.py |
| `AI_LABEL_TOKENS_PER_KEYWORD` | optional | — | Answer budget per keyword of a keyword-labelling request. Default 70. | services/ai_service.py |
| `AI_LABEL_BASE_TOKENS` | optional | — | Fixed answer budget added to every keyword-labelling request. Default 400. | services/ai_service.py |
| `AI_CHARS_PER_TOKEN` | optional | — | Characters per token for the conservative prompt-size estimate. Default 3.3. | services/ai_service.py |
| `AI_TOKEN_SAFETY_MARGIN` | optional | — | Share of a per-minute token limit kept unused. Default 0.08. | services/ai_service.py |

### Email

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `SMTP_HOST` | when: production | — | SMTP server for sign-up verification, password reset and alert emails. | auth/src/mailer.ts, adapters/notifications |
| `SMTP_PORT` | optional | `587` | SMTP port (STARTTLS). | adapters/notifications |
| `SMTP_USER` | optional | — | SMTP username (blank = no login). | adapters/notifications |
| `SMTP_PASSWORD` 🔒 | optional | — | SMTP password. | adapters/notifications |
| `SMTP_FROM` | optional | `alerts@localhost` | From address for alert emails. | adapters/notifications |

### Mock & crawler

| Variable | Needed | Default | Purpose | Read by |
|---|---|---|---|---|
| `CRAWLER_MAX_PAGES` | optional | `40` | Pages crawled per website. | services/crawler_service.py |
| `CRAWLER_MAX_DEPTH` | optional | `2` | Link depth crawled. | services/crawler_service.py |
| `RESEARCH_CLIENT_MAX_PAGES` | optional | `12` | Client website pages read per research run (quality-first research). | services/audits.py |
| `RESEARCH_CLIENT_MIN_PAGES` | optional | `6` | Pages read before the client crawl may stop on enough evidence. | services/crawler_service.py |
| `RESEARCH_MAX_COMPETITORS` | optional | `5` | Competitors researched in depth. | services/audits.py |
| `RESEARCH_COMPETITOR_MAX_PAGES` | optional | `3` | Pages read per competitor website. | services/audits.py |
| `CRAWLER_TIMEOUT_SECONDS` | optional | `10` | Per-request crawler timeout. | adapters/crawler/__init__.py |

🔒 = secret: never commit, never printed by the audit.

### Retired — do nothing, remove from `.env`

| Variable | Why |
|---|---|
| `GOOGLE_ADS_DEVELOPER_TOKEN` | Not needed: Google sunset developer tokens on 2026-09-09. API access is now tied to the Google Cloud project that owns your OAuth client (see the Google Ads API overview page in Cloud Console). The app no longer sends or requires it. Remove it from .env. |
| `AUTH_PROVIDER` | Retired: sign-in is Better Auth (email + password, optional Google). Remove it from .env. |
| `GOOGLE_REDIRECT_URI` | Not used: Google sign-in has no redirect (the Google button returns a token to the page). The Ads redirect is GOOGLE_ADS_REDIRECT_URI. |
| `KEYWORD_RESEARCH_MODE` | Not used: Keyword Planner follows the Google Ads connection on the Integrations page. |
| `INTEGRATION_MODE` | Removed: there is no mock mode any more. Every integration is real; configure it on the Integrations page. |
| `GOOGLE_ADS_MODE` | Removed: the app always talks to the real Google Ads API once it is configured; writes stay gated by the two safety keys. |
| `PLACES_MODE` | Removed: Places is used as soon as its API key is saved on the Integrations page. |
| `PAGESPEED_MODE` | Removed: PageSpeed is used as soon as it is configured on the Integrations page. |
| `NOTIFIER_MODE` | Removed: alert emails are sent whenever SMTP_HOST is set. |
| `CRAWLER_MODE` | Removed: the website crawler always fetches real pages (SSRF-guarded). |
| `AI_PROVIDER` | Removed: the Main AI is OpenRouter only; its key and model are entered on the AI settings page. |
| `GROQ_ENABLED` | Removed: Groq is no longer a provider; the Main AI is OpenRouter only. |
| `GROQ_API_KEY` | Removed: Groq is no longer a provider; the Main AI is OpenRouter only (key entered on the AI settings page). |
| `GROQ_MODEL` | Removed: Groq is no longer a provider; the Main AI is OpenRouter only (model chosen on the AI settings page). |
| `GROQ_CHALLENGER_MODEL` | Removed with the Challenger AI: there is one AI, the Main AI. |
| `GROQ_TPM_LIMIT` | Removed: Groq is no longer a provider (OpenRouter's own rate-limit headers are used). |
| `ANTHROPIC_API_KEY` | Removed: Claude is no longer a provider; the Main AI is OpenRouter only. |
| `AI_REASONING_HEADROOM_TOKENS` | Removed with the Claude adapter. |
| `AI_ANTHROPIC_EFFORT` | Removed with the Claude adapter. |
| `MOCK_SEED` | Removed with the simulated world. |
| `GOOGLE_ADS_CUSTOMER_ID` | Removed: client accounts are discovered from your manager (MCC) and chosen in the application. Remove it from .env. |
| `TEST_MODE` | Removed with the simulated clock and mock controls. |

### Read outside the backend

| Variable | Purpose |
|---|---|
| `VITE_API_TARGET` | Vite dev server: where /api is proxied (default http://localhost:8000). |
| `CODESPACES` | Set by GitHub Codespaces; read by scripts/start-demo.sh. |
| `GAA_ENV_FILE` | Overrides which .env file the backend loads (none = no file; used by tests). |
