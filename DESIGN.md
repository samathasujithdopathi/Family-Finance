# Family Finance Vault — Design System (`DESIGN.md`)

## Product Archetype & Creative Direction
- **Archetype:** Private household financial ledger and wealth tracker (multi-year operational PWA).
- **Visual Stance:** Warm archival stationery meets precision private banking — quiet density, intentional asymmetry, editorial typographic hierarchy, and temperature-graded neutral surfaces rather than generic cold-gray SaaS cards.
- **Motif:** Linen accounting ledger paper (`#F4F3EF` / `#FFFFFF`), deep pine-obsidian binding rail (`#10201C`), botanical emerald action ink (`#0F6B50`), and restrained warm brass selection accents (`#D4A85A`).
- **Explicitly Avoided Patterns:** Purple-blue gradients, glowing orbs, frosted glass blur, generic identical 4-box KPI walls, emoji in UI chrome, raw underlined hyperlink-blue KPI numbers, remote font/icon CDNs, and inline `style=` attributes (strict `style-src 'self'` CSP compliance).
- **Signature Moves:**
  1. **Dominant Dark Anchor Card (`kpi-card--hero`):** One focal surface rendered in deep botanical pine (`#152923`) with brass label tracking (`#D4A85A`) and crisp white tabular numerals to break card-wall symmetry immediately.
  2. **Sans-Serif Display + Tabular Lining Numerals (`taste-design` Dashboard Rule):** Zero generic serif in operational dashboard chrome; crisp display sans (`"Segoe UI Variable Display", "SF Pro Display", "Segoe UI", system-ui, sans-serif`) paired with lining tabular UI numerals (`font-variant-numeric: tabular-nums lining-nums`).
  3. **CSP-Safe Native Distribution Bars (`<progress class="meter">`):** Proportion bars for budgets, income categories, expense categories, and 12-month category spend rendered purely with semantic HTML `<progress>` + stylesheet tracks (zero inline styles, zero JavaScript charting bloat).
  4. **Architectural Split Auth Stage:** Asymmetric two-column Sign-In / MFA Verify card pairing a dark pine-obsidian identity panel with a clean alabaster form pane.

---

## Color Grading Tokens

All neutrals share a subtle warm-stone/pine undertone so light and dark planes sit on a single unified color grade.

### Surfaces (Elevation & Temperature Stepping)
| Token | Hex | Role |
| --- | --- | --- |
| `--surface-canvas` | `#F4F3EF` | Warm alabaster application canvas |
| `--surface-paper` | `#FFFFFF` | Primary working card, form, and table plane |
| `--surface-tinted` | `#F8F7F2` | Recessed table headers, secondary callouts, code blocks |
| `--surface-hover` | `#F2F0EA` | Row hover wash and subtle secondary button hover |
| `--surface-rail` | `#10201C` | Sticky desktop navigation rail & mobile header bar |
| `--surface-rail-hover` | `#1A2F29` | Rail navigation link hover state |
| `--surface-rail-active` | `#223D35` | Active navigation item surface |
| `--surface-hero` | `#152923` | Dominant dark focal KPI surface (`kpi-card--hero`) |

### Ink & Contrast Hierarchy (WCAG AA >= 4.5:1 Verified)
| Token | Hex | Role | Contrast Notes |
| --- | --- | --- | --- |
| `--ink-primary` | `#141D1A` | Primary body copy, display headings, tabular figures | `> 15:1` on canvas/paper |
| `--ink-secondary` | `#4E5B56` | Supporting labels, table meta, form hints | `> 6.3:1` on canvas/paper |
| `--ink-tertiary` | `#5B6963` | Eyebrows, captions, secondary metadata | `> 5.3:1` on canvas/paper |
| `--ink-on-dark` | `#FFFFFF` | Primary numerals & brand mark on dark pine | `> 15:1` on hero/rail |
| `--ink-on-rail` | `#ECF2EF` | Navigation link text on dark rail | `> 14:1` on `#10201C` |
| `--ink-on-rail-muted` | `#A8BDB5` | Rail subtitle, user handle, hero meta | `> 8.0:1` on `#10201C` / `#152923` |

### Borders & Structural Rules
| Token | Hex | Role |
| --- | --- | --- |
| `--border-subtle` | `#E6E4DC` | Ledger row dividers & internal card rules |
| `--border-hairline` | `#D7D4C9` | Card outlines, table frames, quiet inputs |
| `--border-strong` | `#B8B3A5` | Hovered stone controls and input frames |
| `--border-rail` | `#243A34` | Dividers inside `#10201C` navigation rail |

### Brand & Semantic Financial Accents
| Role | Ink Token | Hex | Surface Token | Bg Hex | Border Token | Border Hex |
| --- | --- | --- | --- | --- | --- | --- |
| Primary / Brand / Positive | `--brand` | `#0F6B50` | `--brand-tint` | `#E8F3EE` | `--brand-border` | `#B3D5C8` |
| Brand Hover | `--brand-hover` | `#0B543F` | — | — | — | — |
| Focus Ring | `--focus-ring` | `#1B8A68` | — | — | — | — |
| Brass Highlight (dark surfaces) | `--brass` | `#D4A85A` | — | — | — | — |
| Info / Scheduled / Account | `--info-ink` | `#1E4F6E` | `--info-bg` | `#EAF1F5` | `--info-border` | `#B8CFE0` |
| Caution / Approaching / Due | `--warn-ink` | `#8A5300` | `--warn-bg` | `#FCF3E3` | `--warn-border` | `#E6CAA0` |
| Danger / Liability / Overdue | `--danger-ink` | `#9A2C27` | `--danger-bg` | `#FBF0EF` | `--danger-border` | `#E5BCB9` |
| Neutral / Inactive / Voided | `--neutral-ink` | `#464E4B` | `--neutral-bg` | `#ECEAE3` | `--neutral-border` | `#D4D0C5` |

---

## Typography & Scale Rules
- **Display & Headings (`--font-display`):** `"Segoe UI Variable Display", "SF Pro Display", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif` (`font-weight: 700`, `letter-spacing: -0.025em`) — follows Google Stitch `taste-design` dashboard constraint (no generic serifs in dashboard/software UIs).
- **UI & Ledger Sans (`--font-sans`):** `"Segoe UI Variable Text", "SF Pro Text", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif` — used across navigation, labels, controls, tables, and numerical figures (`font-variant-numeric: tabular-nums lining-nums;`).
- **Minimum Font Size Floor:** `0.8125rem` (`13px`) everywhere to exceed the `12px` legibility floor across all `6` tested viewports (`360px` to `1920px`). Inputs use `1rem` (`16px`) on `<= 600px` viewports to prevent iOS Safari forced zoom on focus.
- **KPI Hero Numerals:** `clamp` avoided per design rule; fixed responsive step sizes (`1.75rem` on desktop hero tile, `1.45rem` on supporting KPI tiles, `1.5rem` on compact viewports).

---

## Layout & Component Geometry
- **Border Radius Discipline:** `8px` cards/table shells/auth container, `7px` buttons/inputs/brand badge, `6px` architectural status chips and nav links (no oversized SaaS bubble radii).
- **Zero Nested Cards:** Structural page areas use unframed headings + surface-level cards (`1px solid var(--border-hairline)` + whisper shadow `0 1px 2px rgba(20, 29, 26, 0.04)`).
- **Touch Targets & Accessibility:** `min-height: 2.75rem` (`44px`) on interactive mobile/tablet controls (`< 1024px`), `min-height: 2.5rem` (`40px`) inputs on desktop, `viewport-fit=cover` with `env(safe-area-inset-*)` padding, `100dvh` viewport sizing, explicit `:focus-visible` emerald outline rings, `<div role="status" aria-live="polite">` flash/connection banners, and explicit `<label>` associations.
- **Responsive Breakpoints:**
  - `>= 1024px` (Desktop/Laptop): `16rem` sticky obsidian rail + asymmetric `1.38fr 1fr 1fr 1fr` KPI strip on hero pages + 2-column ledger workspace.
  - `600px–1023px` (Tablet): Compact `~64px` top bar with `Menu` drawer toggle (2-column grid when open), crisp 5-tab quick navigation strip beneath the header, and balanced `2x2` KPI grid.
  - `< 600px` (Mobile `360px–393px`): Compact `~64px` top bar + 5-tab quick navigation strip (`~116px` total, `>160px` reclaimed above the fold), `16px` non-zooming inputs, stacked single-column KPI cards, and smooth touch-scrolling tables with zero overlap during virtual-keyboard input.

---

## CSP & PWA Safety Rules
- **Strict CSP:** No inline `style="..."`, no `<style>` tags, no inline event handlers, no external Google Fonts or CDN icon kits.
- **PWA Manifest & Icons:** `manifest.webmanifest` defines `"id": "/dashboard/"`, `"description"`, separate `"purpose": "any"` and `"purpose": "maskable"` PNG icons (`192x192`, `512x512`) plus `180x180` Apple touch icon rendered in `#10201C` pine-obsidian and `#D4A85A` brass, `Cache-Control: no-cache`, and `<meta name="theme-color" content="#10201c">`.
- **Runtime PWA Diagnostics & Privacy Guarantee:** `/security/` displays live service worker registration, active `ffv-shell-*` cache key, manifest HTTP status, offline-shell-only cache verification, display mode, online/offline status, and native install prompt when offered. Service worker caches only `/static/*` and `/offline/`, never authenticated ledger routes.
