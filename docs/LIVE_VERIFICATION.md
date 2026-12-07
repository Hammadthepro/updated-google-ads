# Live verification (Codespaces)

> **2026-12-04: Challenger AI removed.** There is now one AI (the Main AI, OpenRouter only); the second AI reviewer, the second drafter and the Groq/Claude providers no longer exist. Passages below that describe them are historical.

The automated test suite verifies website extraction against **reconstructions** of napollo.net and softwaredeveloperspro.com
(`backend/tests/fakes/mock_world/regression_sites.py`). It verifies MCC monitoring against a **simulated** 23-account MCC
(`backend/tests/integration/test_mcc_monitoring.py`). The development sandbox could reach neither the real sites nor a real
Google Ads account. This page lists the steps that verify both against the real systems from a Codespace.

All steps are read-only toward the websites and Google Ads:
- No form is submitted.
- No campaign, budget or setting is changed in Google Ads.
- No credential is changed.
- No write setting is touched.

## 0. Safety first: which database will the backend migrate?

On startup the backend container runs `alembic upgrade head` (`backend/Dockerfile`). Migrations after production's 0016 are all
additive:
- `0017`–`0018`: onboarding sessions and field provenance; weekly reporting preferences.
- `0019`: `google_ads_accounts` gains monitoring-status and GA4 columns.
- `0020`: `businesses.research_customer_id`.
- `0021`: `performance_snapshots.conversion_value` (nullable float).
- `0022`: the `performance_snapshots` unique key gains `google_ads_account_id` (constraint only; no row is changed or deleted).

Restarting or rebuilding the backend applies them to whatever database `COMPOSE_DATABASE_URL` in `.env` points to.

```bash
git pull --ff-only origin main
```

```bash
scripts/verify-live.sh db-check
```

- **`OK`**: the containers use the bundled Postgres or another non-Supabase database. Continue.
- **`STOP`** (exit 2): the containers use Supabase. Do **not** restart or rebuild the backend. Either:
  - have the owner approve applying 0019/0020 to that database, or
  - point `COMPOSE_DATABASE_URL` at a non-production database (or remove the line to use the bundled Postgres).

## 1. Start the new code

```bash
docker compose up -d --build backend worker beat frontend
```

```bash
docker compose exec backend alembic current
```

`alembic current` must print `0022 (head)`.

## 2. Website extraction against the real sites (Phase 1)

```bash
scripts/verify-live.sh websites
```

For each site this runs the onboarding website research (`python -m app.cli website-preview URL --check --expect-name NAME`). It
prints every field with its source, method, confidence and conflicts, then these acceptance checks:

| Check | Reported failure it guards against |
|---|---|
| pages were read | site blocked or unreachable (the run fails instead of passing on empty data) |
| business name found / not a page or navigation label / matches the expected name | "About Napollo", "About Page", "Main Navigation", "Site Navigation Element" |
| category is not a page/navigation schema type | "Site Navigation Element" used as the category |
| no navigation, CTA, phone or email item is a service | nav links, "Request a Proposal", phone numbers and emails listed as services |
| services are not duplicated | "SEO" and "SEO Services" both listed |
| no selling point is presented as verified; promotional claims are classified | unfiltered promotional claims |
| service areas are not duplicated; exclude case-study, SEO and nationwide mentions | duplicated and mixed service areas |
| business model detected | e-commerce sites read as service businesses |
| the lead form is not a registration, newsletter, login or checkout form | clean-leash.dog's `/m/create-account` reported as the lead form |
| store: products or collections found; store navigation is not an offering; store policies found | Shop, Quick Start, Account, Cart, Privacy Policy listed as services; no products, cart, checkout or shipping evidence |
| nothing is presented as independently verified without a second source | website text shown as "verified" |

The command exits non-zero if any check fails. A human should still read the printed services, selling points and service areas
for each site, because the checks catch the reported failure modes but cannot judge business correctness.

- To inspect one site in full:
  ```bash
  docker compose exec backend python -m app.cli website-preview https://napollo.net/ --json
  ```
- In the app: **Onboarding → enter the website**. The review screen shows each field's evidence, confidence and conflicts, and
  every field stays editable.

If a site reads 0 pages, the Codespace cannot reach it (network policy, bot protection or the site is down). That is a
reachability problem, not an extraction result.

## 3. MCC integration checklist (Phase 2–4)

Prerequisites, done once in the app by a Super Admin:
- Integrations → Google Ads: OAuth connected.
- The manager (MCC) account is chosen.

The commands below do not change these settings.

```bash
scripts/verify-live.sh mcc
```

This runs `python -m app.cli mcc-report --refresh --sync`:
1. Re-reads the account hierarchy from Google Ads.
2. Runs the read-only monitoring sync for every eligible advertiser account, whether or not it is linked to a client.
3. Prints one line per account (manager / advertiser, level, status, client link, eligibility, sync outcome, currency, GA4,
   write state).
4. Runs the checks below. The command exits 1 if any check fails.

Tick each item:

- [ ] **Manager**: `a manager account is selected` passes and shows the expected MCC ID.
- [ ] **Discovery count**: `advertisers` in *Counts* equals the number of non-manager accounts the MCC shows in the Google Ads
      UI (Accounts → Sub-account settings), including accounts under nested sub-managers (level ≥ 2).
- [ ] **Managers are not advertisers**: every manager/sub-manager is listed as `MANAGER` and is never synced.
- [ ] **Eligibility**: every ENABLED, accessible, non-hidden account has `eligible yes`. Canceled, suspended, closed or
      inaccessible accounts have `eligible no` with a reason.
- [ ] **Unlinked accounts are monitored**: `unlinked_eligible` matches the eligible accounts with no client (`client no`), and
      `unlinked eligible accounts are monitored too` passes.
- [ ] **Every eligible account synced**: `every eligible account has been synced at least once` passes. Each eligible account shows:
      - `OK` (metrics read), or
      - `NO_DATA` (connected, no metrics in the period), or
      - a failure with its error (`ACCESS_DENIED`, `AUTH_FAILED`, `FAILED`).
- [ ] **Failures are isolated**: one failing account does not hide the others, and each failure has an explanation.
- [ ] **Currencies**: in the app, **Monitoring → All Google Ads accounts** shows spend per currency, never summed across
      currencies.
- [ ] **Monitoring page states**: the page never spins forever. It shows accounts, an error, or an explanation (no accounts / not
      synced / partial failure / no metrics).
- [ ] **Drill-down**: opening an account on the Monitoring page shows its campaigns, in the account's currency and time zone.
- [ ] **Idempotent**: running `scripts/verify-live.sh mcc` a second time gives the same account count, with no duplicates.
- [ ] **Accounts page** (single management view):
      - The header shows the manager name and ID, OAuth status, account count, last refresh and the refresh button.
      - Each account appears once, with its status, optional client link, monitoring status, last sync, GA4 and write state.
      - Search (name, ID with or without dashes, client), filters, sorting, paging and *Group by manager* work.
      - There is no horizontal scrolling on a phone-width window.
- [ ] **GA4 (optional)**: on an account row, *Find GA4 property* does one of the following:
      - suggests a property only when GA4 has a Google Ads link to that customer ID;
      - says "GA4 not connected" or "No matching property";
      - asks the team to choose when several properties match.

      A `G-` measurement ID is rejected.
- [ ] **Keyword Planner account**: on a business page, *Keyword research account* shows the advertiser account that research
      runs under (the client's linked account, with the manager as login customer), or asks the team to choose or link one.

      If the Google Cloud project only has Explorer access, research reports that restriction and falls back to DataForSEO with
      provenance.
- [ ] **Writes stay disabled**: `Google Ads writes stay disabled` passes:
      - `operating_mode=read_only`
      - `real_writes_authorized=False`
      - `GOOGLE_ADS_WRITES_ENABLED=False`

      On the Accounts page, every account shows *Read-only* unless it was deliberately allow-listed before.

For machine-readable output, run:

```bash
docker compose exec backend python -m app.cli mcc-report --json
```

Without `--refresh` and `--sync`, the report only reads the database.

## 4. Campaign intelligence: the real failed Napollo campaign

The regression suite reconstructs the Napollo failure (`backend/tests/integration/test_napollo_campaign_regression.py`). The real
task is stored in the database the Codespace uses, which the development sandbox could not reach. These steps are read-only until
step 5.

1. Find the task ID: open the task in the app; the ID is in its address (`/tasks/<id>`).
2. Trace why keyword metrics are missing. The command calls no provider.
   ```bash
   docker compose exec backend python -m app.cli research-trace TASK_ID
   ```
   It prints each step with its evidence:
   - the business and the advertiser account the run used (or "predates recording");
   - the manager (login customer) and the OAuth identity;
   - the API access level from the last Keyword Planner test;
   - what Keyword Planner and DataForSEO answered;
   - how many keywords hold measured metrics, and whether the plan stored them.

   It ends with the diagnosed causes, for example:
   - account access (`USER_PERMISSION_DENIED`) versus API access level (Explorer);
   - DataForSEO account not verified (40104) or out of funds.
3. On the Integrations page, use **Keyword Planner → Test access**. It runs one real, read-only request under the advertiser that
   research uses and reports one of:
   - Available;
   - Restricted, with the exact account-access or API-access-level reason;
   - Failed.

   Also check the **DataForSEO** card's Test Connection (verified, funded).
4. GA4 (optional): **Connect once**, then **Discover properties**. A disabled Analytics Admin API is reported as a GA4 blocker and
   does not affect Google Ads work.
5. Re-run the research on the task (task page, **Refresh research**). The new run records the advertiser and the provider answers.
   Then check:
   - The report starts with the campaign. The **Budget & Forecast** section shows either a forecast from measured data, or
     "Forecast unavailable — research incomplete" with the provider failures.
   - **Keyword Metrics** lists the source, location and language of every measured value.
   - **Verified Competitors** counts only competitors whose offerings and market overlap are evidenced.
   - The ad-group keyword counts reconcile with the summary.
   - If the client has no business hours, **Run all days and hours** clears the schedule blocker.

Real keyword metrics count as restored only when step 2 or 5 shows measured values that came from a real provider response.

## 5. This release: onboarding, budget breakdown, monitoring sync (2026-11-24)

Read-only, like the rest of this page. Run §0 first: this release adds migration `0021`.

### 5.1 Website extraction (clean-leash.dog and napollo.net)

```bash
docker compose exec backend python -m app.cli website-preview https://clean-leash.dog/ --check
```

```bash
docker compose exec backend python -m app.cli website-preview https://napollo.net/ --check --expect-name "Napollo"
```

For clean-leash.dog, expect:
- business model **E-commerce**, primary conversion **purchase**;
- products with prices from Product structured data or product pages, and collections;
- cart / checkout / account paths listed but **not fetched** (`not_fetched` in `--json`);
- `/m/create-account` typed **Account registration**, never the lead form;
- shipping / returns policies, and shipping regions only where the site states them.

For napollo.net, expect **B2B / lead generation**, no products, and the enquiry form as the lead form. Every field shows its
provenance: *Website states*, *Inference*, *Independently verified* (only with Google Places agreeing), *Entered by the team* or
*Not found*.

### 5.2 Budget breakdown from stored Keyword Planner data (FMD Cabinets)

```bash
docker compose exec backend python -m app.cli budget-breakdown TASK_ID
```

It recomputes from the task's stored research without calling any provider. Check:
- every keyword: volume, competition, low/high top-of-page bid, planning CPC with its derivation (never called an average CPC),
  geography, language, source and timestamp, clicks, spend, and whether it is in the model;
- every ad group: aggregates, allocation % with its basis (no unexplained equal 20 % split), conversion-rate assumption, leads and
  cost per lead with confidence;
- the formulas, low/base/high scenarios, and the explanation of the recommended budget versus the current $1,500;
- the SERP location: never "Ca Mau, Vietnam" for a California business (refresh research to re-run SerpApi with the fixed lookup).

The same breakdown is in the app: task page → **Budget decision → Show the budget calculation**, and in the report's
**Budget & Forecast** section.

### 5.3 Live read-only monitoring sync

```bash
scripts/verify-live.sh mcc
```

Monitoring counts as working only when at least one real advertiser reaches `OK` (or `NO_DATA` with a successful read) here.
Expect:
- no `AttributeError: 'int' object has no attribute 'name'`;
- a failed account shows Google's own error: code, message, field path and request ID (`sync_error`; the full structured error is stored on the monitoring job);
- missing search terms, call records or change history give `PARTIAL` ("Synced with gaps"), not a failed sync.

Then open **Monitoring**:
- the agency summary shows 7/30/90-day KPIs per currency, with the previous-period change and trend charts;
- an account drill-down shows KPIs, daily charts with gaps for days without data, campaigns, pacing, conversion tracking, alerts
  and the empty state.

### 5.4 Research quality (any refreshed task)

In the report's **Research Evidence & Provider Logs**, the Evidence Quality Summary answers five questions, each *Answered* with
its best sources or *Not verified*. It shows source quality tiers, the top five sources and the research effort (pages, cache
hits, live calls, early stops). The full source ledger is the collapsed audit trail. A refreshed website audit reads at most 12
client pages (`crawl_stopped_early` gives the reason when it stops sooner). Each competitor gets at most 3 pages, and at most 5
competitors are researched.

## 6. Live regressions of 2026-11-24: Napollo sync, FMD duplicates, Software Pro

Run §0 first (`0022` is new). Everything below is read-only toward Google Ads.

### 6.1 Napollo Verified Account: find the exact failing request

```bash
docker compose exec backend python -m app.cli sync-trace NAPOLLO_CUSTOMER_ID
```

The command syncs that one advertiser and prints every step, for example `customer (get_customer)`, `campaigns (list_campaigns)`,
`campaign budgets`, `ads`, `keywords`, then `campaign / ad_group / keyword / ad metrics`. For each step it shows the rows read and stored.

The failed step shows:
- Google's error code and message (e.g. `query_error.UNRECOGNIZED_FIELD`, `authorization_error.USER_PERMISSION_DENIED`);
- the request ID, the advertiser and manager (login customer) IDs and the resource;
- the exact GAQL query.

Classify the failure from the code:

| Google code family | Meaning | Fix |
|---|---|---|
| `query_error.*`, `field_error.*`, `request_error.*` | invalid GAQL or unsupported field | report the code and the query; it is a code fix |
| `authorization_error.*` | the OAuth user / manager cannot read this advertiser | access or `login_customer_id` |
| `authentication_error.*` | expired or revoked OAuth | reconnect Google Ads |
| `DEVELOPER_TOKEN_*`, Explorer access | Cloud project API access level | apply for Basic / Standard access |

A failure in budgets, ads, keywords, conversion actions, ad group / keyword / ad metrics, search terms, calls or change history gives
`PARTIAL`. The campaigns and campaign metrics are still stored. The account page never says "no campaigns" after a failed sync.
When data from an earlier sync exists, it is shown marked stale.

### 6.2 FMD Cabinets: repeatable sync without duplicate errors

```bash
docker compose exec backend python -m app.cli sync-trace FMD_CUSTOMER_ID --twice
```

Both runs must end `OK` (or `PARTIAL` with named supplementary failures). The metric steps must show `stored = unique`, and
`duplicates_merged` when Google returned the same key twice. A `UniqueViolation` must never appear. Keyword snapshots are now keyed by
ad group and criterion (Google reuses keyword criterion IDs across ad groups and advertisers).

### 6.3 Real campaign metrics after a successful sync

Open **Monitoring**, then the account. Check against the Google Ads UI for the same dates (the account's time zone):
- campaign status;
- daily budget;
- spend, clicks, conversions;
- the trend charts.

Monitoring counts as fixed only after this shows real data.

### 6.4 Software Pro (task 83ba09e2)

```bash
docker compose exec backend python -m app.cli budget-breakdown 83ba09e2…
```

Use the full task ID.
- **Coverage:** it lists which selected keywords have a usable CPC and which volumes were measured for the targeted area.
- **US-wide volumes:** they appear under *national context*, never as New York demand.
- **No CPC:** with no usable CPC, the forecast is *unavailable*: no budget, leads or cost per lead.
- **Same answer as the workflow:** after **Refresh research** the workflow's budget step shows the same result. The stored $3,050 / 3.5
  leads per week came from the removed default CPC ($8 / $6 / $4.50).

Re-draft or refresh the task, then check:
- **Keywords:** "and machine learning", "python for ai and machine learning" and "artificial learning" are rejected or research-only.
  "ai machine learning engineers" is research-only unless it has hiring wording.
- **Final URLs and sitelinks:** pages the website audit read, or a service's recorded page; otherwise validation reports
  `FINAL_URL_UNVERIFIED`. A URL that redirects elsewhere fails `LANDING_PAGE`.
- **Phone numbers:** none in ad text; the call asset is on.
- **All-day schedule:** **Run all days and hours** still clears the schedule blocker without a new draft.
- **Competitors:** the shortlist has no job boards, conferences, schools, publishers or directories.
- **Challenger:**
  - findings that repeat an existing negative are *Rejected by rules*;
  - so are findings that would block a plan keyword, or that rely on retired Google Ads features (BMM, ETA, ECPC);
  - the rest stay advisory.

## 7. Keyword Planner average CPC and the keyword classifier in the Codespace

### 7.1 Bring the Codespace to `main`

If you edited the Keyword Planner adapter by hand in the Codespace, `git pull` stops on that file. `main` now contains the same request
(`historical_metrics_options.include_average_cpc = True`) and the full read-out. Keep a copy of your edit, then take `main`:

```bash
git diff backend/app/adapters/keyword_research/__init__.py > ~/kp-local-edit.diff
```

```bash
git checkout -- backend/app/adapters/keyword_research/__init__.py
```

```bash
git pull --ff-only origin main
```

```bash
docker compose up -d --build backend worker
```

The backend must be rebuilt or restarted: a running container keeps the old classifier and adapter in memory.

### 7.2 Does Google return `average_cpc_micros`?

```bash
docker compose exec backend python -m app.cli kp-probe 5119855491 "machine learning development"
```

One read-only request. For each idea it prints:
- the volume;
- the historical average CPC, or `NOT RETURNED` when Google omitted the field (decided by field presence, so an omitted value is never
  read as $0);
- the top-of-page bid range.

The last line says for how many ideas Google returned it.

- If Google returns it, the value flows to:
  - the research row (`cpc`, `cpc_kind = historical_average_cpc`);
  - the report's **Avg CPC (historical)** column;
  - the budget breakdown (`historical_avg_cpc`, planning CPC = that value).
- If Google omits it, the report says **not returned**, with the reason. **Planning CPC** shows the bid midpoint, labelled *bid midpoint*:
  an estimate, not an observed CPC. The Keyword Metrics section states how many keywords received a historical CPC.

Existing research does not contain the field: use **Refresh research** on the task to request it.

### 7.3 Keyword classifier

The rules are versioned (`keyword_classify.VERSION`). Stored keyword research classified by an older version is reclassified when a task
reuses it:
- **Retry draft** and **Re-run budget analysis** apply the current rules, with no provider call.
- **Refresh research** classifies from scratch.

After §7.1, on the Software Pro task:
- "artificial learning" is *Research only* (topic only);
- "and machine learning" and "machine learning and" are *Rejected* (phrase fragment);
- "python for ai and machine learning" is *Rejected* (educational).

Competition shows LOW / MEDIUM / HIGH, not 2 / 3 / 4.

## 8. Autonomous Challenger, budget transparency and frontend stability (Software Pro regression)

### 8.1 Deploy the frontend

```bash
docker compose up -d --build frontend backend worker
```

The new `frontend/nginx.conf` is only used after the image is rebuilt. Check that a stale chunk is a real 404 (not the HTML shell) and
that the shell is not cached:

```bash
curl -sI http://localhost:5173/assets/Scene3D-STALEHASH.js | head -3
```

```bash
curl -sI http://localhost:5173/ | grep -i cache-control
```

The frontend container listens on port 5173 (docker-compose.yml). Expected:
- the stale chunk: `404 Not Found`;
- the shell: `Cache-Control: no-cache, no-store, must-revalidate`;
- an existing `/assets/*.js`: `application/javascript` with `max-age=31536000, immutable`.

In the browser, open a task with the 3D research view, then block `Scene3D-*.js` in DevTools (Network → Block request URL) and reload. The
page must show the 2D map with the rest of the task page intact, never a white page. When the Codespaces port login has expired, a section
shows "could not be downloaded … Reload the page"; the reload happens only when clicked.

### 8.2 Software Pro task (final review)

Run **Refresh research** (or **Retry draft**) on the Software Pro task, then open its approval. Check, in order:

1. **Readiness:** applied improvements, rejected findings, technical corrections and advisory points for the team.
2. **Final campaign:**
   - display paths are at most 15 characters and the final URLs are unchanged;
   - keywords show their stored volume, historical average CPC (or "Not returned"), bids, planning CPC, location and source on hover,
     focus or tap.
3. **Budget and forecast:**
   - "Within your current budget" keeps $1,500, with the allocation, a prioritised option and why the forecast differs from 7 leads/week;
   - "Optional higher-budget scenario" (for example $3,600) applies only with **Use … (new version, approval again)** by an authorized
     person;
   - the reconciliation line says the stored analysis and the recomputation agree (same calculation version).
4. **Schedule:** "All days, all hours (default …)" when no business hours are recorded. There is no NO_AD_SCHEDULE blocker; the team can
   change it.
5. **Applied Challenger improvements:** each applied change with its finding. False positives are listed with the reason (EXACT+PHRASE
   variants, paraphrased verified facts, invented disclosure rules).
6. **Remaining blockers:** only deterministic technical validation errors, if any.

The original draft, Challenger findings, validation log and payload are in the collapsed technical audit section.

## 9. Autonomous refinement on the dental and Software Pro campaigns

Rebuild the backend and frontend (§8.1), then run **Refresh research** (or **Retry draft**) on the dental task and on the Software Pro
task. No step asks for a decision until the final review.

1. **Task page:** the *AI optimization summary* shows:
   - corrections applied automatically and suggestions rejected;
   - the key changes;
   - the technical validation result;
   - any limitations left for the review.

   Accept / Reject / Defer / Ask Main AI controls are not shown. Administrators find every finding, decision and reason under
   *Technical audit trail* (collapsed).
2. **Dental findings that must not change the plan:** they appear in the audit trail as rejected, with the reason.
   - conversion-value bidding (no conversion values configured);
   - removing keywords that are no longer in the draft;
   - negatives that block the campaign's own keywords;
   - EXACT + PHRASE treated as duplicates;
   - invented business-hour schedules;
   - price searches called irrelevant;
   - removing "free" when the practice offers a free consultation;
   - unverified "specialist" claims.
3. **Call asset:** validation and Google's validate-only check no longer fail with `ParseError … ad_schedule_targets … {}`.
   - With business hours, the call asset carries the same schedule as the campaign.
   - Without them, the field is omitted.
4. **Keywords:** a relevant keyword without a returned CPC is *Campaign: eligible* and *Forecast: not in forecast*. The budget analysis
   lists exactly which keywords were used in the calculation.
5. **Final review:**
   - one optimized campaign;
   - budget within the team's budget (higher only as an option);
   - technical blockers only when real;
   - approval unchanged.

## 10. Shared negative-keyword list (Kainer Vet validate-only errors)

After rebuilding the backend (`docker compose up -d --build backend worker`), open the task and use **Re-run budget analysis** (or
**Retry draft**). The payload is rebuilt from the stored plan and validated again; no research is repeated and nothing is published.

Expected: none of the five previous blockers.
- `SharedSet` “GAA account negatives” is sent with `type: NEGATIVE_KEYWORDS`.
- The `jobs`, `diy`, `free` shared criteria and the `CampaignSharedSet` reference that same new list, created earlier in the same
  atomic batch.
- If the account already has an enabled `NEGATIVE_KEYWORDS` list with that name, it is reused (no shared-set create).
- If a same-named list of another type exists, a list named “GAA account negatives (campaigns)” is created instead.

If Google still answers with an error, the blocker shows Google's own code and message. Fix it in code; do not remove negatives to pass
validation.

## 11. Google Ads policy violations and the remaining automatic corrections (Kainer Vet)

After rebuilding (`docker compose up -d --build backend worker frontend`), use **Retry draft** or **Re-run budget analysis** on the
Kainer Vet task.

1. **Policy detail:** validation now shows Google's own details for each rejected operation:
   - the policy name and description;
   - the policy key and the violating text;
   - whether it is exemptible;
   - the operation index and the request ID.
2. **Keyword-level policy:** for a violation on one keyword (e.g. “emergency dental extractions near me”, EXACT and PHRASE):
   - the keyword is removed from that ad group in both match types and the campaign is validated again;
   - the summary says “1 keyword(s) removed because Google Ads policy rejected them”, with the details in the collapsed audit;
   - no exemption is requested and nothing is published.
3. **Remaining blocker:** if the same policy rejects most of the keywords, or removal would empty an ad group, nothing is removed and the
   blocker shows Google's reason.
4. **Ad text:** no same-day or specialist / expert claim unless it is a verified business fact. Missing conversion tracking appears as
   *Measurement readiness*, not as a decision.

## 12. Measurement before budgeting (any campaign, any industry)

After rebuilding (`docker compose up -d --build backend worker frontend`), run a new build (or **Retry draft**) for a client with a
linked advertiser and a targeted area.

1. **Measurement geography:** the keyword research names the targeted area it measured in (e.g. "Columbus, Ohio, United States"). If
   the area cannot be resolved, it says "national" and the budget treats those volumes as context, not local demand.
2. **Targeted measurement:** the *Budget analysis (after drafting)* step reports how many draft keywords have measured volume, how many
   Google did not return (missing, not zero) and any Keyword Planner failure. The backend log shows `GenerateKeywordHistoricalMetrics`
   requests (read-only).
3. **Keyword table:** every measured keyword shows a readable location (never `geoTargetConstants/...`). Keywords the AI added appear
   as "Added by the draft (not in research)".
4. **Research questions:** "How often" is answered only when measured volume exists. Otherwise it reads *Partially answered* with what
   is missing, or *Unavailable* when no provider could be used.
5. **Explorer access / no Keyword Planner:** no second request is made after drafting, and the forecast stays unavailable without
   evidence.
