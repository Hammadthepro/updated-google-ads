# Auto Ads Pilot — brand kit & design system (v1.0)

> The product was renamed from **Countersign** to **Auto Ads Pilot** on 2026-12-11. The logo mark, colours, type and tagline stay as they are. Pages, PDFs and wordmark/lockup SVGs in this kit still show the old name until they are re-exported; the app's own wordmark is set in live type (`frontend/src/components/brand/Brand.tsx`).

Open `index.html` in a browser to start. Keep the folder structure intact: the pages load
`assets/countersign.css`, the fonts and the logo files by relative path.

| Path | What it is |
|---|---|
| `index.html` | Kit overview / launcher |
| `brand-guidelines.html` | Logo, clear space, misuse, colour, type, voice, icons |
| `design-system.html` | Tokens, components, status mapping, roles, migration guide |
| `social-kit.html` | 11 social templates at true pixel size |
| `landing-page.html` | Marketing landing page |
| `app-approvals.html`, `app-admin.html` | Interactive app screen prototypes (sample data) |
| `brand-spec.md` | Tokens, fonts and rules in plain text |
| `tokens/tokens.json`, `tokens/tailwind.countersign.js` | Developer tokens + Tailwind preset (CommonJS) |
| `assets/countersign.css` | Shared CSS tokens and components |
| `assets/logo/*.svg` | Mark (ink, lime, mono ink, mono paper), wordmark, lockups (ink / paper) — text outlined |
| `assets/fonts/*.woff2` | Bricolage Grotesque, IBM Plex Sans, IBM Plex Mono (SIL Open Font License) |
| `favicon.svg` | Favicon |
| `pdf/Countersign-Brand-Kit.pdf` | All pages in one PDF (1440 × 900 pages) |
| `pdf/countersign-*.pdf` | Each page as its own PDF |

Placeholders to replace before publishing: the `@countersign` handle and `[date]` in the social kit.
The PDFs are print snapshots; interactive behaviour (filters, dialogs, toggles) only works in the HTML.
