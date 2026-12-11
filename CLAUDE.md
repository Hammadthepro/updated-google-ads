# Working on this repository

## Development workflow (set by the repository owner — permanent default)
Request → Inspect → Implement → Test → Commit → Push to `main`. Changes must land directly on `main`, with no manual PR or merge step.

- Work directly on the existing `main` branch. Do not create feature branches.
- Do not create pull requests, do not use a merge-based workflow, and do not ask the owner to merge anything.
- Before making changes: `git pull --ff-only origin main`.
- Before starting, inspect the working tree (`git status`). If there are uncommitted changes you did not make, or the pull reports
  conflicts / cannot fast-forward, stop and report them. Never discard, stash away, reset or overwrite the owner's work.
- Implement the requested changes directly on `main`.
- Run the relevant tests, linting, type checks and builds before committing:
  - backend: `cd backend && .venv/bin/ruff check app tests --select F,E9 && .venv/bin/pytest`
  - frontend: `cd frontend && npx tsc --noEmit && npx vitest run && npx vite build`
- When everything passes, commit and push directly to `origin/main`. If something fails, fix it or report it; do not push failing work.
- Never force-push, never `git reset --hard`, never rewrite or overwrite existing history or work.
- Never commit `.env`, API keys or other secrets.
- Do not deploy unless the owner explicitly asks.
- If branch protection rejects a direct push to `main`, stop and report the exact restriction; do not work around it.
- This is the default for all future updates unless the owner explicitly says otherwise.

## Agent orchestration (set by the repository owner — permanent default)
- Always act as the **Overview agent** (primary orchestrator).
- Delegate task execution to the appropriate **Sonnet agents**, in parallel whenever the pieces are independent (no shared files,
  no dependency on each other's results).
- Oversee every delegated change: review the diff, verify the pieces integrate, and own the final testing and quality before
  committing.

## Brand (set by the repository owner — mandatory)
- The product is **Auto Ads Pilot** (renamed from Countersign on 2026-12-11; the logo, colours, fonts and tagline are unchanged) — "Google Ads agent · every change countersigned" — tagline **"Nothing goes live unsigned."** "Countersign" remains the name of the approval action, not the product.
- The brand kit v1.0 (made under the old name Countersign) (tokens, typography, logos, components, prototypes; kept in `docs/brand/`) is the source of
  truth for all UI. Do not invent a different visual identity or deviate from its design system.

## AI testing (set by the repository owner — permanent default)
- End-to-end and live AI testing must use **free OpenRouter models only** (model ids ending in `:free`), until the owner
  explicitly says to test on paid models. Check the configured model before every live run.
