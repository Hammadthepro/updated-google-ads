# Countersign — brand spec v1.0

> **System in one sentence:** cool docket paper and notary ink, with a single loud signal lime that only ever means *signed* or *sign here*. A pause bar that turns into a tick is the mark, and Bricolage Grotesque headlines sit over a quiet IBM Plex interface.

**Proposed name:** *Countersign* (the repo currently calls the product "Ads Agent").
**Why:** the product's defining rule is that nothing reaches Google Ads until a second party signs. The AI drafts, an independent AI challenges, a human approves (self-approval is blocked), and the change publishes paused and gets read back. A countersignature is exactly that.
**Descriptor:** Google Ads agent · every change countersigned
**Tagline:** *Nothing goes live unsigned.*

## Tokens (OKLCH, source of truth: `assets/countersign.css`)

| Token | OKLCH | Hex (for non-CSS tools) | Role |
|---|---|---|---|
| `--bg` | `oklch(0.975 0.004 255)` | `#f5f7f9` | Docket paper: page background |
| `--surface` | `oklch(0.995 0.002 255)` | `#fcfdff` | Sheet: panels, inputs, dialogs |
| `--fg` | `oklch(0.22 0.028 262)` | `#131b28` | Notary ink: text (16:1 on paper) |
| `--muted` | `oklch(0.50 0.022 262)` | `#5c6470` | Graphite: secondary text (5.6:1) |
| `--border` | `oklch(0.90 0.008 262)` | `#dbdee3` | Rule: hairlines |
| `--accent` | `oklch(0.92 0.20 124)` | `#c9fa4d` | Signal lime: fills only, always with ink text (14.9:1) |
| `--ink` | `oklch(0.20 0.030 262)` | `#0e1624` | Dark surfaces, sidebar, primary button |
| `--accent-text` | `oklch(0.50 0.13 132)` | `#467212` | Lime readable on paper (links on light, 5.6:1) |

Status: Signed `oklch(0.53 0.12 155)` · Hold `oklch(0.78 0.15 78)` (text `0.52 0.11 65`) · Brake `oklch(0.57 0.20 27)` · Running `oklch(0.53 0.14 262)` · Paused `oklch(0.54 0.03 262)`.

## Type
- **Display:** Bricolage Grotesque 650–800, tracking −0.025 to −0.035em. Headlines, big numbers, logo wordmark.
- **Body / UI:** IBM Plex Sans 400/500/600. Kept from the current app, so there's no relayout risk.
- **Mono:** IBM Plex Mono 400/500. IDs, timestamps, evidence lines, status stamps, eyebrows.
- Font files are self-hosted in `assets/fonts/` (SIL OFL).

## Observed rules
1. **Lime means signed.** Lime appears only on the sign/approve action, the countersigned stamp, the highlighter phrase and the logo tick. It's never decoration and never a link colour. Use it at most twice per screen.
2. **Ink is authority, paper is evidence.** Dark ink holds the chrome (sidebar, hero, primary actions). Paper holds the records. Data is never shown on lime.
3. **Status is a stamp.** Every state renders as a mono uppercase stamp with a fixed colour and a fixed glyph. Paused always uses the ‖ glyph.
4. **Every claim cites a source.** AI output carries a mono "Based on" evidence line. If there's no evidence, the claim gets no stamp.
5. **One flourish:** the lime highlighter swipe behind one key phrase per view. No gradients, no glows, no illustration.

## Files
- `assets/logo/*.svg`: mark (ink tile / lime tile / mono), wordmark, and lockups for light and dark.
- `tokens/tailwind.countersign.js`: Tailwind preset that maps onto the existing `slate` / `brand` usage in the repo.
- `tokens/tokens.json`: platform-neutral tokens.
