---
name: Myntos
description: Calm, authoritative Norwegian ledger-green design system across myntos.no, ansatt.myntos.no, and timelister.myntos.no.
colors:
  ledger-green: "#0b7a61"
  ledger-green-deep: "#08634e"
  ledger-mint-soft: "#e3f3ed"
  ledger-mint-line: "#b7dcd0"
  ledger-mint-dark: "#38b791"
  ledger-mint-dark-hover: "#4dc9a4"
  ledger-pine-dark-fill: "#10755c"
  ledger-pine-dark-fill-hover: "#148569"
  caution-ochre: "#8a5f04"
  caution-ochre-soft: "#fbf2db"
  caution-ochre-line: "#ebd194"
  caution-ochre-ink: "#7a5404"
  ultra-royal: "#1d5fd6"
  ultra-royal-soft: "#e8f1ff"
  ultra-royal-line: "#b4cdfa"
  ultra-royal-ink: "#124096"
  kronel-indigo: "#4645bd"
  danger-crimson: "#a4201f"
  danger-crimson-bg: "#fdeceb"
  danger-crimson-line: "#f0c4c2"
  canvas-frost: "#f6f9f8"
  canvas-tint: "#edf3f1"
  surface-paper: "#ffffff"
  surface-mist: "#f1f6f4"
  surface-sage: "#e4eeea"
  ink-forest: "#10201c"
  ink-charcoal: "#061310"
  ink-slate: "#4b5e57"
  ink-muted: "#576a63"
  border-hairline: "#dfe8e4"
  border-strong: "#c4d3cd"
  dark-canvas: "#131416"
  dark-surface: "#1b1d21"
  dark-surface-elevated: "#23262b"
  dark-ink: "#d8dde4"
  dark-muted: "#98a0ab"
  dark-faint: "#868f9b"
  dark-border: "#2a2d33"
typography:
  display:
    fontFamily: "'Schibsted Grotesk', 'IBM Plex Sans', system-ui, -apple-system, sans-serif"
    fontSize: "clamp(2.1rem, 1.45rem + 2.4vw, 3.25rem)"
    fontWeight: 800
    lineHeight: 1.12
    letterSpacing: "-0.03em"
  headline:
    fontFamily: "'Schibsted Grotesk', 'IBM Plex Sans', system-ui, -apple-system, sans-serif"
    fontSize: "clamp(1.6rem, 1.25rem + 1vw, 2.15rem)"
    fontWeight: 760
    lineHeight: 1.15
    letterSpacing: "-0.025em"
  title:
    fontFamily: "'Schibsted Grotesk', 'IBM Plex Sans', system-ui, -apple-system, sans-serif"
    fontSize: "1.06rem"
    fontWeight: 650
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  body:
    fontFamily: "'IBM Plex Sans', system-ui, -apple-system, 'Segoe UI', sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.65
    letterSpacing: "0em"
  label:
    fontFamily: "'IBM Plex Sans', system-ui, -apple-system, 'Segoe UI', sans-serif"
    fontSize: "0.74rem"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "0.08em"
  numeric:
    fontFamily: "'IBM Plex Mono', ui-monospace, 'SF Mono', 'Cascadia Mono', monospace"
    fontSize: "0.93rem"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "0em"
    fontFeature: "'tnum' 1"
rounded:
  sm: "10px"
  md: "16px"
  pill: "999px"
spacing:
  xs: "0.35rem"
  sm: "0.75rem"
  md: "1.2rem"
  lg: "1.8rem"
  xl: "2.85rem"
components:
  button-primary:
    backgroundColor: "{colors.ledger-green}"
    textColor: "{colors.surface-paper}"
    rounded: "{rounded.sm}"
    padding: "0.65rem 1.2rem"
  button-primary-hover:
    backgroundColor: "{colors.ledger-green-deep}"
    textColor: "{colors.surface-paper}"
  button-soft:
    backgroundColor: "{colors.ledger-mint-soft}"
    textColor: "{colors.ledger-green}"
    rounded: "{rounded.sm}"
    padding: "0.65rem 1.2rem"
  button-ghost:
    backgroundColor: "{colors.surface-paper}"
    textColor: "{colors.ink-forest}"
    rounded: "{rounded.sm}"
    padding: "0.65rem 1.2rem"
  input-field:
    backgroundColor: "{colors.surface-paper}"
    textColor: "{colors.ink-forest}"
    rounded: "{rounded.sm}"
    padding: "0.62rem 0.82rem"
  card-surface:
    backgroundColor: "{colors.surface-paper}"
    textColor: "{colors.ink-forest}"
    rounded: "{rounded.md}"
    padding: "1.6rem 1.8rem"
  badge-pill:
    backgroundColor: "{colors.ledger-mint-soft}"
    textColor: "{colors.ledger-green}"
    rounded: "{rounded.pill}"
    padding: "0.28rem 0.7rem"
---

# Design System: Myntos

## Overview

**Creative North Star: "The Calm Norwegian Ledger"**

Myntos feels like an authoritative, modern Scandinavian financial instrument: crisp cool-sage paper surfaces, deep pine-charcoal ink, and a disciplined ledger-green accent that signals real actions without shouting. It avoids the loud gradients, novelty dashboards, and anxious upsell banners of commercial accounting SaaS. Instead, trust is earned through optical calm, generous breathing room on marketing surfaces, and crisp tabular precision inside working ledgers and employee portals.

Every surface respects its mode. Public pages (`/` signed out, `/priser/`, `/funksjoner/`) welcome visitors with warm clarity, concrete facts, and the parametric green-coin mascot **«Mynt»**. Authenticated accounting screens (`frontend/`) and the isolated employee portals (`ansatt/`, `timelister/`) recede into high-scanability workbenches where active company identity, numbers, status notices, and legal checks always lead.

**Key Characteristics:**
- Cool mint-tinted paper neutrals (`#f6f9f8` canvas, `#ffffff` cards) paired with deep forest-charcoal ink (`#10201c`) in light mode, paired with clean neutral graphite surfaces (`#131416` canvas, `#1b1d21` cards, `#23262b` controls), fresh emerald links (`#38b791`), and true Myntos emerald buttons (`#10755c`) in dark mode so dark mode feels crafted rather than color-inverted.
- Strict semantic color discipline: ledger green for action/positive, warm ochre for caution, royal blue exclusively for Ultra AI plans, Nordic indigo exclusively for Kronel, crimson exclusively for errors and destructive deletion.
- Tabular numeric alignment (`tabular-nums`) and crisp monospace fallbacks for amounts, organization numbers, account codes, and hours.
- Unified token-driven SVG identity (`Logo`, `Mascot`, `Loader`, and colorblind-safe charts) that switches light/dark automatically with zero JavaScript.

## Colors

A cool sage-tinted neutral foundation anchors a single primary ledger-green voice, reserving warm ochre, royal blue, and crimson strictly for distinct semantic states.

### Primary
- **Ledger Green** (`#0b7a61` light / `#38b791` dark text & links, `#10755c` dark solid fills): Primary CTAs, active navigation state, inline links, focus rings, and positive financial amounts. Paired with **Ledger Green Deep** (`#08634e` light / `#148569` dark fill) on hover and **Ledger Mint Soft** (`#e3f3ed` light / `#172a25` dark) / **Ledger Mint Line** (`#b7dcd0` light / `#25463e` dark) for tinted status surfaces and active pills.

### Secondary
- **Caution Ochre** (`#8a5f04` light / `#dca43b` dark): Warnings, pending deadlines, sandbox badges, and legal disclaimers, paired with soft parchment fill (`#fbf2db` light / `#292214` dark) and warm ink (`#7a5404` light / `#e5b554` dark) for ≥ 5.1:1 AA legibility.

### Tertiary
- **Ultra Royal** (`#1d5fd6` light / `#5a91eb` dark): Reserved exclusively for Ultra AI model badges and KI Pro / KI Ekspert tier highlights.
- **Kronel Indigo** (`#4645bd` light / `#7677df` dark): Reserved exclusively for sister-product Kronel comparison panes and migration banners.
- **Danger Crimson** (`#a4201f` light / `#ec7272` dark): Errors, negative balances, unread approval counters, and destructive delete actions.

### Neutral
- **Canvas Frost** (`#f6f9f8`) and **Canvas Tint** (`#edf3f1`): Primary page canvas and secondary grouped bands (neutral graphite `#131416` and `#17191c` in dark mode).
- **Surface Paper** (`#ffffff`), **Surface Mist** (`#f1f6f4`), and **Surface Sage** (`#e4eeea`): Card elevations, subtle table/row hover washes, and nested interactive surfaces (`#1b1d21`, `#23262b`, `#2c3037` in dark mode).
- **Ink Charcoal** (`#061310`), **Ink Forest** (`#10201c`), **Ink Slate** (`#4b5e57`), and **Ink Muted** (`#576a63`): Four-step WCAG AA text contrast hierarchy (dark mode: `#f2f4f7`, `#d8dde4`, `#98a0ab`, `#868f9b`, all ≥ 4.6:1 against card and subtle elevated surfaces).
- **Border Hairline** (`#dfe8e4`) and **Border Strong** (`#c4d3cd`): Quiet structural dividers and crisp form-control borders (`#2a2d33` and `#3a3f48` in dark mode).

### Named Rules
- **The Reserve-Red Rule.** Crimson (`--danger`) is used solely for errors, negative accounting amounts, pending notification dots, and destructive deletion (account/company removal). Routine costs and expenses are never painted red.
- **The Logo-vs-Action Rule.** The brand ring uses charcoal ink (`--logo-ring`) rather than `--accent` so the mark does not compete with interactive buttons.
- **The One-Default-Theme Rule.** Light mode lives in `:root` (absence of `data-theme`); dark mode is a single `:root[data-theme='dark']` override applied before first paint.

## Typography

**Display Font:** Self-hosted `Schibsted Grotesk` variable (600–800, `var(--font-display)`)
**Body Font:** Self-hosted `IBM Plex Sans` variable (400–700, `var(--font)`)
**Label/Mono Font:** Self-hosted `IBM Plex Mono` (400/500/600, `var(--font-numeric)`) with tabular numerals

All font subsets (`latin` + `latin-ext`, including Norwegian `æøåÆØÅ`) are bundled locally under `public/fonts/` across `frontend/`, `ansatt/`, and `timelister/` with zero third-party CDN requests.

**Character:** Calm, high-legibility Nordic editorial clarity on public pages paired with compact, scannable typographic restraint inside dense accounting tables and employee timesheets.

### Hierarchy
- **Display** (800 weight, `clamp(2.1rem, 1.45rem + 2.4vw, 3.25rem)`, 1.12 line-height, `-0.03em` tracking): Public marketing hero headlines only.
- **Headline** (760 weight, `clamp(1.6rem, 1.25rem + 1vw, 2.15rem)`, 1.15 line-height, `-0.025em` tracking): Working page titles inside `.page-head h1` and active company headers.
- **Title** (650 weight, `1.06rem`, 1.25 line-height): Card headings, accordion summaries, and modal titles.
- **Body** (400 weight, `1rem`, 1.65 line-height, `max-width: 65ch` for prose): Marketing copy, explanations, help articles, and form descriptions.
- **Label** (700 weight, `0.73rem–0.78rem`, `0.065em–0.09em` tracking, uppercase): Eyebrows, table headers, KPI labels, and footer section heads.
- **Numeric** (`var(--font-numeric)`, `font-variant-numeric: tabular-nums`): Currency amounts, org numbers, account numbers, dates, and worked hours.

### Named Rules
- **The Tabular Ledger Rule.** Every currency amount, hour count, org number, and table number column MUST use `font-variant-numeric: tabular-nums` and right-alignment inside data tables.
- **The Calm Workspace Scale Rule.** Working application pages (`.page-head h1`) step down from marketing poster scale so tables, KPIs, and primary actions lead above the fold.

## Layout

- **Containers:** Narrow reading pages cap at `60rem` (`960px`); wide application, marketing, and portal layouts share one `86.25rem` (`1380px`) grid spine (`frontend/`, `ansatt/`, `timelister/`) with `clamp(1.25rem, 2.2vw, 2rem)` inline gutters and a `70px` (`4.375rem`, mobile `64px`) sticky topbar matching sister product Kronel's comfortable workspace scale.
- **Header & Navigation:** Sticky frosted top bar (`backdrop-filter: blur(14px)`) across `frontend/`, `ansatt/`, and `timelister/` separating brand, primary navigation, and company/account controls, collapsing cleanly into a single-row bar with an accessible mobile menu drawer (`44px` toggle) on narrow viewports. Public and authenticated nav states in `frontend/` switch via `html[data-auth='ut' | 'inn']`.
- **Responsive Rhythm:** Grid utilities (`.grid`, `.stats`, `.kpi-grid`, `.field-row`) use `repeat(auto-fit, minmax(...))` for fluid wrapping; two-column splits collapse cleanly to single-column below `46rem`–`48rem`.
- **Spacing Scale:** Tight intra-group rhythm (`0.35rem`–`0.75rem`), standard card and grid gaps (`1.2rem`–`1.35rem`), generous public section breaks (`2.85rem`–`3.75rem`).

## Elevation & Depth

Myntos uses **tonal layering plus crisp contact elevation** for resting cards in light mode (borderless via `--card-border: transparent`), transitioning to whisper-quiet hairline borders (`--card-border: var(--border)`) in dark mode and on semantic status cards.

### Shadow Vocabulary
- **Card Rest** (`0 1px 1px 0 rgb(0 28 36 / 30%), 1px 1px 1px 0 rgb(0 28 36 / 15%), -1px 1px 1px 0 rgb(0 28 36 / 15%)`): Crisp, grounded paper lift for borderless white `.card` containers on the `#f6f9f8` canvas in light mode (paired with `1px solid var(--border)` in dark mode).
- **Floating Lifted** (`0 4px 12px rgb(10 26 22 / 6%), 0 24px 48px -20px rgb(10 26 22 / 22%)`): Dropdown panels (`.nav-menu`), command palette (`dialog.quicknav-dialog`), and interactive card hover states.

### Named Rules
- **The Quiet Border Rule.** Resting `.card` containers stay borderless in light mode (`--card-border: transparent`) while dark mode, inputs, floating menus, and semantic accent/warning/danger cards keep a crisp `1px` border (`--border`, `--border-strong`, or semantic `*-line` tokens) so structure stays legible everywhere.

## Shapes

- **Cards & Dialogs:** Generously rounded rectangles (`16px` in `frontend/`, aligning portals to match).
- **Controls & Inputs:** Crisp medium-rounded corners (`10px` radius) across buttons, text inputs, selects, and navigation items.
- **Pills & Status Badges:** Full capsule radius (`999px`) for compact status tags, notification counts, and filter chips.
- **No decorative side-tab stripes:** Callouts, notes, and pricing highlights use full borders, subtle background tints, or leading badges rather than 3px accent bars bolted onto rounded cards.

## Components

### Buttons
Consistent `10px` rounded rectangular targets with 620 weight, subtle `1px` active press feedback, and clear disabled dimming (`0.5` opacity).
- **Primary (`.btn-primary`):** Solid Ledger Green (`--accent`) fill with pure white (`#ffffff`) or dark forest (`#04211a`) text, darkening cleanly on hover.
- **Soft (`.btn-soft`):** Ledger Mint Soft fill with `--accent-line` border and `--accent` ink for secondary highlighted actions.
- **Ghost (`.btn-ghost`):** Surface Paper fill with `--border-strong` stroke and `--fg` text, shifting to `--surface-2` on hover.
- **Danger (`.btn-fare` / `.btn-danger`):** Reserved strictly for irreversible deletion or stopping critical actions.

### Chips, Pills & Badges
Capsule-shaped (`999px`) status indicators using paired `*-soft`, `*-line`, and `*-ink` tokens so every state maintains accessible contrast in both themes.

### Cards / Containers
Surface Paper background, `1px solid var(--card-border)` (`transparent` in light mode, `--border` in dark mode, preserving `1px` semantic `border-color` overrides on accent/warning/danger cards), `16px` radius, `1.6rem 1.8rem` desktop padding (`1.25rem` on narrow mobile), and Card Rest shadow.

### Inputs / Fields
`10px` radius, `1px solid var(--border-strong)` stroke, `0.62rem 0.82rem` padding, and a crisp `3px` `--accent-soft` focus halo with `--accent` border on `:focus-visible`. Dark mode sinks input fills slightly (`--bg`) for tactile inset clarity.

### Navigation
Sticky header with clear active pill highlight (`--accent-soft` + `--accent`), keyboard-accessible dropdowns, `Ctrl+K` / `Cmd+K` quick-search modal (`<dialog>`), and responsive mobile menu drawer.

### Tables & Register Rows
Full-width `table.data` inside `.table-scroll` with compact uppercase column headers, right-aligned tabular numeric columns, quiet row hover tinting, and expandable `.detail-row` drawers for multi-file bilag and line breakdowns.

### Mascot («Mynt») & Loader («Kjerne»)
Parametric token-driven SVGs (`frontend/src/lib/mascot.ts`) reserved for heroes, empty states, completion receipts, and full/inline loading states, respecting `prefers-reduced-motion: reduce`.

## Do's and Don'ts

### Do:
- **Do** use CSS custom properties (`--bg`, `--surface`, `--fg`, `--accent`, `--border`, etc.) exclusively so light and dark themes stay synchronized.
- **Do** pair `font-variant-numeric: tabular-nums` with every numeric KPI, date, orgnr, hour total, and currency cell.
- **Do** keep every interactive control keyboard-focusable with a visible `:focus-visible` indicator and ≥ 44px touch targets on mobile.
- **Do** control dynamic visibility exclusively with the `hidden` attribute and place styles for JS-built DOM nodes in global layout CSS or `:global()`.
- **Do** keep Norwegian Bokmål copy free of em dashes (U+2014), stress accents (`én`/`étt`), and «åpen kildekode».
- **Do** use progressive disclosure (`<details>` «Avansert» / «Regnskapsdetaljer») for technical accounting mechanics, NS 4102 account codes, statutory `§` citations, and optional overrides so everyday flows stay calm while accountants retain one-click access and real warnings stay visible.

### Don't:
- **Don't** apply gradient text (`background-clip: text`) to headings or metrics; use solid high-contrast ink or `--accent`.
- **Don't** use 3px side-tab accent borders (`border-left` / top pseudo-stripes) on rounded cards or notices; use full borders, subtle tints, or crisp leading labels.
- **Don't** use red (`--danger`) for ordinary costs, expenses, or promotional badges.
- **Don't** ship empty `<img src="">` elements or external third-party font/CDN links on accounting surfaces.
- **Don't** let portal topbars (`ansatt/`, `timelister/`) collapse into multi-row wrapped button piles on narrow viewports.
- **Don't** put raw debit/credit plumbing, legal paragraph citations, or optional override fields in the default path of routine business-owner actions when sensible defaults handle them automatically.
