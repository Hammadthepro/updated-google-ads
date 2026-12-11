# Account Currency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Money in Countersign follows each client's linked Google Ads account currency (USD until an account is linked). When the currencies differ, the app proposes a conversion at today's rate and a person confirms it before anything is built or published.

**Architecture:** A new `currency` service answers three questions: which currency a business's money is in, which currency its linked account uses, and what one currency is worth in another (from an `fx` adapter, cached daily). Budgets gain a currency column. A mismatch blocks drafting, building and publishing until someone confirms the converted figure. Keyword costs carry the currency their provider reported in and are converted before the budget analysis uses them. The frontend formats every amount with the currency the API returns.

**Tech Stack:** FastAPI, SQLAlchemy and Alembic on Postgres; pytest with the registry's test fakes; React, TypeScript and Vitest.

**Spec:** the owner's decisions of 2026-12-11, recorded in this session:
1. A client's money is in its linked Google Ads account's currency (`GoogleAdsAccount.currency_code`). Before any account is linked, it is USD.
2. If the linked account's currency differs from the budget's, convert at today's exchange rate, show the rate, and require the team to confirm or edit the figure before anything is built or published. Never convert silently.
3. Research costs in a different currency (USD keyword CPCs from DataForSEO and SerpApi; Keyword Planner in its researching account's currency) are converted the same way for the budget analysis.

## Global Constraints

- Every amount the API returns for a client, business, task, approval or campaign comes with a 3-letter ISO currency code.
- The default currency is `"USD"`. Never assume "$" in code or copy.
- Exchange-rate source: `https://open.er-api.com/v6/latest/{BASE}`. It is free, needs no key and covers PKR. Rates are cached for 12 hours per base.
- The real FX adapter must never run in tests. Tests use `FakeFx`, which has fixed rates (`USD→PKR 280.0`, `USD→EUR 0.92`, `USD→GBP 0.79`).
- Keep `core.util.daily_budget_micros` rounding unchanged.
- Migrations are additive only and idempotent, following the `0027` pattern.
- The two-person rule, PAUSED-first publishing and every existing safety gate stay as they are.
- UI copy follows `docs/brand` (Countersign voice: plain, short, no jargon).

## Review Focus

1. **A PKR account with a budget still in USD gets published.** Expect: drafting, building and execute are all refused, saying "Confirm the budget in PKR first". The Task 4 tests pin this.
2. **The exchange-rate service is down when someone opens the confirmation.** Expect: no proposed amount; the team can still type the PKR budget by hand and confirm it. Nothing is guessed. The Task 3 test `test_confirm_without_rate_needs_typed_amount` pins this.
3. **An approval prepared before the currency changed** (its payload is in USD micros, but the account is PKR). Expect: execute refuses it, and the team must prepare it again. The Task 4 test `test_execute_refuses_payload_in_old_currency` pins this.
4. **Mixed keyword sources in one task** (Keyword Planner in PKR plus DataForSEO in USD). Expect: both are converted to the business currency before averaging. The Task 5 test `test_mixed_currency_cpcs_are_converted_before_analysis` pins this.
5. **The fallback maximum bid of 15** is meant as USD 15. In a PKR account it must become about PKR 4,200, not PKR 15. The Task 4 test `test_default_max_cpc_is_converted` pins this.

---

### Task 1: Exchange rates (`fx` adapter and `currency` service)

**Files:**
- Create: `backend/app/adapters/fx.py`
- Create: `backend/app/services/currency.py`
- Modify: `backend/app/adapters/registry.py` (add an `fx` builder and an `"fx"` entry in `ALL`; not tenant-scoped)
- Create: `backend/tests/fakes/fx.py`
- Modify: `backend/tests/conftest.py` (`registry.override("fx", FakeFx())`)
- Test: `backend/tests/unit/test_currency.py`

**Interfaces:**
- Produces:
  - `OpenErApiFx.latest(base: str) -> dict`, returning `{"base": "USD", "rates": {"PKR": 280.1, ...}, "as_of": "2026-12-11T00:00:00Z", "source": "open.er-api.com"}`. It raises `AdapterError` on failure.
  - `currency.rate(base: str, quote: str) -> dict | None`, returning `{"rate", "as_of", "source"}`. It returns `{"rate": 1.0, ...}` when base and quote are the same, and `None` when no rate is available. It caches 12 hours per base in module memory.
  - `currency.convert(amount: float, base: str, quote: str) -> tuple[float | None, dict | None]` returns the converted amount, rounded to 2 decimals, and the rate info.
  - `currency.account_currency(db, business) -> str | None` returns the linked account's `currency_code`, using `accounts_service.deployment_binding`, or `None` when no account is linked.
  - `currency.money_currency(db, business) -> str` returns `account_currency(...)` or `"USD"`.

- [ ] Tests:
  - `test_same_currency_is_one`: `rate("USD", "USD")["rate"] == 1.0`.
  - `test_convert_uses_fake_rate`: `convert(1500, "USD", "PKR")[0] == 420000.0`.
  - `test_inverse_rate`: `convert(420000, "PKR", "USD")[0] == 1500.0`. Derive the inverse from the USD base table.
  - `test_rate_unavailable_returns_none`: with `FakeFx(fail=True)`, `rate("USD", "PKR") is None`.
  - `test_money_currency_defaults_to_usd_without_account`.
- [ ] Run them, and see them fail. Implement. Run them again, and see them pass.
- [ ] Commit: `feat(currency): exchange rates and a business's money currency`.

### Task 2: Budgets carry their currency (model and migration)

**Files:**
- Modify: `backend/app/models/core.py`. Add `budget_currency: Mapped[str] = mapped_column(String(3), default="USD")` to `Client` and to `Business`. Add a comment that `monthly_budget_usd` holds an amount in `budget_currency`; the column keeps its historical name.
- Create: `backend/migrations/versions/0028_budget_currency.py`. Add the column to `clients` and `businesses` with `server_default="USD"`, idempotent.
- Modify: `backend/app/services/clients_service.py` (`serialize_client`, `serialize_business`)
- Modify: `backend/app/services/client_profile.py`. A new client or business gets `budget_currency = currency.money_currency(...)`, so a budget entered for an already-linked PKR client is in PKR.
- Test: `backend/tests/integration/test_budget_currency.py`

**Interfaces:**
- Produces: `serialize_business(b)` and `serialize_client(c)` include `"budget_currency"`, `"currency"` (the money currency) and `"currency_review"` (from Task 3, otherwise `None`).

- [ ] Tests:
  - `test_new_client_budget_is_usd`.
  - `test_budget_entered_after_linking_pkr_account_is_pkr`: link a mock account with `currency_code="PKR"`, then save the profile with budget 420000. Expect `budget_currency == "PKR"`, and `currency_review` is None.
- [ ] Fail, implement, then pass. Run `alembic upgrade head` against the test DB and confirm the migration applies.
- [ ] Commit: `feat(currency): budgets record their currency`.

### Task 3: Currency review and confirmation

**Files:**
- Modify: `backend/app/services/currency.py`
- Modify: `backend/app/api/routers/core.py`. Add `POST /businesses/{business_id}/budget-currency`, with body `{"monthly_budget": float, "note": str = ""}` and permission `clients.edit`.
- Test: `backend/tests/integration/test_budget_currency.py`

**Interfaces:**
- Produces:
  - `currency.review(db, business) -> dict | None`. It returns `None` when `business.budget_currency == money_currency` or the budget is 0. Otherwise it returns `{"from": "USD", "to": "PKR", "amount": 1500.0, "proposed": 420000.0 | None, "rate": 280.0 | None, "as_of": str | None, "source": str | None}`.
  - `currency.confirm(db, actor, business, monthly_budget: float, note: str) -> Business`:
    - sets the business's budget (and its client's, when the client's `budget_currency` is the same old currency) to the confirmed amount, with `budget_currency = money_currency`;
    - rescales open BUILD tasks' `fields["monthly_budget"]` and `fields["max_cpc"]` by `confirmed / old`, and sets `fields["budget_currency"]`;
    - logs `budget.currency_confirmed` with `{from, to, old_amount, new_amount, rate, as_of, source, note}`.
  - `serialize_business` returns `"currency_review": currency.review(...)`.

- [ ] Tests:
  - `test_linking_pkr_account_opens_review`: a USD 1500 business, then link a PKR account. Expect review `proposed == 420000.0` and `rate == 280.0`.
  - `test_confirm_sets_amount_currency_and_logs`: POST 450000. Expect the business budget `450000` in `"PKR"`, review `None`, and one activity row carrying the rate.
  - `test_confirm_rescales_open_task_budget`: an open task with `monthly_budget 1500` and `max_cpc 10`. After confirming 420000, it is `420000` with `max_cpc 2800`.
  - `test_confirm_without_rate_needs_typed_amount`: with `FakeFx(fail=True)`, review `proposed is None`; POST 400000 succeeds.
  - `test_confirm_rejects_zero_or_negative`: returns 422.
- [ ] Fail, implement, then pass.
- [ ] Commit: `feat(currency): confirm a converted budget before it is used`.

### Task 4: Gates and correct amounts at build and publish

**Files:**
- Modify: `backend/app/services/planner.py` (`build_campaign_payload`)
- Modify: `backend/app/services/validation.py`
- Modify: `backend/app/services/tasks_service.py`. Stop with `AWAITING_BUDGET_DECISION` before drafting when `currency.review` is not None, with the message "Confirm the budget in {to} first: the linked Google Ads account uses {to}, the budget is in {from}."
- Test: `backend/tests/integration/test_budget_currency.py`

**Interfaces:**
- Consumes: `currency.review`, `currency.convert`, `currency.money_currency`.
- Produces: the build payload `summary` gains `"currency": <account currency>`, and the validation error code is `"budget_currency_unconfirmed"`.

- [ ] Tests:
  - `test_build_refused_while_review_open`: the task stops at `AWAITING_BUDGET_DECISION` with the message above, and no payload exists.
  - `test_execute_refuses_payload_in_old_currency`: an approval whose payload `summary.currency == "USD"`, on a PKR account. Execute is blocked with validation code `budget_currency_unconfirmed`, and the mock records no mutate.
  - `test_default_max_cpc_is_converted`: no `max_cpc` field, a target-spend strategy, and a PKR account. Expect `cpc_bid_ceiling_micros == to_micros(4200.0)`, that is, the default of USD 15 at the fake rate of 280. Use `TARGET_SPEND` to reach that branch.
  - `test_published_budget_is_account_currency_amount`: a confirmed PKR 420000/month. Expect the budget operation's `amount_micros == daily_budget_micros(420000, "PKR")`.
- [ ] Fail, implement, then pass.
- [ ] Commit: `feat(currency): never build or publish a budget in the wrong currency`.

### Task 5: Keyword costs carry and convert their currency

**Files:**
- Modify: `backend/app/adapters/keyword_research/__init__.py`. Every row gets `"cpc_currency"`: the researching customer's currency, read once per customer through the Google Ads adapter's `get_customer_currency(customer_id) -> str` and cached. Add that method to the real adapter (GAQL `SELECT customer.currency_code FROM customer`) and to `MockGoogleAdsAdapter` (returning the mock account's `currency_code`, or `"USD"`).
- Modify: `backend/app/services/keyword_intel.py` (`dataforseo_metrics` sets `"cpc_currency": "USD"`; SerpApi rows likewise)
- Modify: `backend/app/services/budget_analysis.py`. `keyword_cpc(row, to_currency: str = "USD")` converts with `currency.convert`. If a row's currency is unknown, treat it as `"USD"`. If no rate is available, treat the row as unmeasured (`cpc_basis = "currency_rate_unavailable"`), and never mix currencies. `selected_keywords` and `allocate` pass the business currency through.
- Modify: `backend/app/services/feasibility.py`. The default CPC ranges are USD; convert them into the business currency.
- Modify: `backend/app/services/tasks_service.py` (pass `currency.money_currency(db, business)` into the budget analysis and feasibility)
- Test: `backend/tests/integration/test_budget_currency.py`

- [ ] Tests:
  - `test_mixed_currency_cpcs_are_converted_before_analysis`: rows `{cpc: 2.0, cpc_currency: "USD"}` and `{cpc: 560.0, cpc_currency: "PKR"}`, analysed for PKR. Both planning CPCs are `560.0`.
  - `test_unknown_rate_marks_row_unmeasured`.
  - `test_feasibility_default_cpc_in_account_currency`.
- [ ] Fail, implement, then pass.
- [ ] Commit: `feat(currency): convert keyword costs before budget analysis`.

### Task 6: API currency fields

**Files:**
- Modify: `backend/app/services/tasks_service.py` `serialize` (`"currency"`)
- Modify: `backend/app/services/approvals.py` `serialize` (`"currency"`: payload `summary.currency`, else the account's, else `"USD"`)
- Modify: `backend/app/api/routers/core.py` (the campaigns list at about line 178 adds `"currency"` from the account)
- Modify: `backend/app/services/intake.py` (the message at about line 114 drops the hard-coded `$` and uses the currency code)
- Test: `backend/tests/integration/test_budget_currency.py::test_task_approval_campaign_responses_carry_currency`

- [ ] Fail, implement, then pass. Commit: `feat(currency): API returns the currency with every amount`.

### Task 7: Frontend shows and confirms currency

**Files:**
- Modify: `frontend/src/components/ui.tsx`. Change `money(v, currency = "USD")` to use `Intl.NumberFormat(undefined, {style: "currency", currency, maximumFractionDigits: 2})`.
- Modify: `frontend/src/components/report/DataTable.tsx`. `usd(v)` becomes a thin wrapper, `money(v, "USD")`, used only where the data really is USD (provider research tables). Label those columns "(USD)".
- Modify: every screen that hard-codes `$` for a client, task, approval or campaign amount. Pass the API's `currency`. The main ones are `Tasks.tsx`, `BudgetBreakdown.tsx`, `BudgetRecommendation.tsx`, `PlanReview.tsx`, `Approvals.tsx`, `Clients.tsx`, `ClientForm.tsx`, `Onboarding.tsx`, `Planner.tsx`, `Monitor.tsx`, `Weekly.tsx`, `WeeklyIntelligence.tsx`, `campaignBuild/BuildWorkspace.tsx`, `AccountManager.tsx` and `MccMonitor.tsx`. Budget input labels read "Monthly budget (PKR)".
- Create: `frontend/src/components/CurrencyReview.tsx`. Shown on the client page and on a task page when `currency_review` is set. Copy: "This client's Google Ads account uses PKR. The budget is USD 1,500. At today's rate (1 USD = 280.00 PKR, open.er-api.com, 11 Dec 2026) that is about PKR 420,000. Confirm or edit:" followed by a number input prefilled with `proposed` and a "Confirm budget in PKR" button posting to `/businesses/{id}/budget-currency`. Without a rate: "Today's exchange rate isn't available. Enter the budget in PKR:" with an empty input.
- Test: `frontend/src/test/currency.test.tsx`
  - `money(420000, "PKR")` contains `"PKR"` or `"Rs"` and `"420,000"`.
  - `CurrencyReview` posts the edited amount.
  - with no rate, the input is empty and the button stays disabled until a positive number is typed.
- [ ] Fail, implement, then pass. Run `tsc -b`, `vitest run` and `vite build`.
- [ ] Commit: `feat(currency): show every amount in the client's currency; confirm conversions`.

### Task 8: Verify end to end, then ship

- [ ] Run the full backend suite and ruff `F,E9`, then the frontend tsc, vitest and build. Expect everything green.
- [ ] Locally, open Parker & Sons. It shows the review, USD 1,500 to about PKR 420,000, and no Google calls are made.
- [ ] Update `docs/DECISIONS_REQUIRED.md` (or the most relevant doc) with the currency rule.
- [ ] Commit, push to `origin/main` and redeploy locally (CLAUDE.md git rules).
