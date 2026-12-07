# Curio interface

The server-rendered interface for Curio: Jinja2 templates, one CSS design system on top of Bootstrap 5.3, and a few small vanilla-JavaScript modules. FastAPI renders the templates from `frontend/templates` and serves `frontend/static` at `/static` (see `TEMPLATES_DIR` and `STATIC_DIR` in `app/config.py`). There is no build step.

Every page works without JavaScript. Scripts only add conveniences such as live search, background saves, toasts, dialogs, galleries and motion.

## Structure

```text
frontend/
├── templates/
│   ├── base.html              # <head>, fonts, Bootstrap, toast stack, confirmation dialog, scripts
│   ├── layouts/
│   │   ├── app.html           # signed-in shell: sidebar, top bar + global search, phone bottom nav
│   │   ├── public.html        # landing / shared pages: site header and footer
│   │   └── auth.html          # log in / register: brand panel beside the form
│   ├── partials/              # _macros.html (components), _item_card.html, _recommendation_card.html, _logo.html
│   └── <pages>                # landing, dashboard, items/, collections/, discover/, recommendations/, profile/, shared/, errors/
└── static/
    ├── css/curio.css          # the design system (tokens → components → layouts)
    ├── js/                    # curio.js, motion.js, shell.js, charts.js, lookup.js, item-detail.js, discover.js
    └── img/                   # logo mark, logo tile, favicon, touch icon
```

### Adding a page

1. Extend `layouts/app.html` for signed-in pages, or `layouts/public.html` for public ones.
2. Pass `active` from the route (`"dashboard"`, `"items"`, `"collections"`, `"discover"`, `"recommendations"` or `"profile"`) so the sidebar and bottom nav highlight the right section.
3. Fill `{% block topbar %}` with `ui.breadcrumbs([...])`.
4. Start the content with either a light `.page-head` or a deep `.hero-band` (see below). Each holds an `.eyebrow`, an `h1.page-title` (wrap one word in `<em>` for the italic accent) and a `.page-lead`.
5. Mark sections that should rise into view with `data-animate`, and grids or galleries whose cards should appear one by one with `data-stagger` (see *Motion*).
6. Load any page script in `{% block scripts %}`.

## Design system

All values are CSS custom properties at the top of `curio.css`.

The colour story: warm ivory and cream pages, **deep emerald** for the sidebar and hero bands, sage for quiet fills, **muted gold** for highlights and calls to action on dark surfaces, and **terracotta** for favourites and the italic accent word in headings.

| Role | Token | Value | Notes |
|------|-------|-------|-------|
| Page background | `--bg` (`--ivory-50`) | `#fbf8f2` | warm ivory, with two soft glows behind the first screen |
| Cards, panels | `--surface` (`--ivory-0`) | `#fffdf9` | |
| Cream highlights | `--cream-50` … `--cream-200` | `#fdf9f1` … | featured cards, the current-page marker |
| Deep surfaces | `--emerald-950` … `--emerald-700` | `#06170f` … `#154431` | sidebar, hero bands, toasts; ivory text on them is ≥ 12:1 |
| Primary | `--emerald-700` | `#154431` | buttons (with a soft glow), links, active states |
| Text on deep surfaces | `--night-text` / `--night-muted` / `--night-faint` | `#f6f1e6` / 74% / 58% | measured against the rendered backgrounds, glows included, every text on a deep surface is at least 4.8:1 |
| Glass on deep surfaces | `--night-glass`, `--night-line` | translucent white | stat cards, the search panel, `.btn-glass` |
| Warm accent | `--terra-500` / `--terra-600` | `#c9693f` / `#b0502b` | heading accents, favourite sparks, the Songs tile |
| Secondary | `--sage-100` … `--sage-700` | | genre labels, soft fills |
| Accent | `--gold-300` / `--gold-500` / `--gold-700` | `#e3c27a` / `#bf9238` / `#85621b` | gold-300 on deep surfaces, gold-700 is text-safe on ivory |
| Text | `--ink-900` / `--ink-800` | `#1e211d` / `#2b2f2a` | headings / body |
| Muted text | `--text-muted` (`--ink-500`) | `#5f655c` | ≥ 5.1:1 on every light surface |
| Form borders | `--field-border` | `#8f948b` | 3.1:1 against white |
| Favourite / danger | `--clay-600` | `#b14d2a` | |

The chart colours (`--series-*`, `--ord-*`, `--rating-*`) are the colour-vision-checked palette from the original dashboard and are unchanged.

| Token family | Values |
|--------------|--------|
| Type | `--font-display` Fraunces (page titles, section titles, numbers), `--font-sans` Inter (everything else); sizes `--fs-2xs` … `--fs-display` |
| Spacing | 4px grid: `--sp-1` (0.25rem) … `--sp-12` (6rem) |
| Radii | `--r-xs` 6px, `--r-sm` 10px (buttons, fields), `--r-md` 14px, `--r-lg` 20px (cards), `--r-xl` 28px, `--r-art` 8px (covers) |
| Shadows | `--sh-xs` … `--sh-lg`, `--sh-art` / `--sh-art-hover` for artwork, `--sh-glow` (emerald) and `--sh-deep` (hero bands) |
| Motion | `--ease`, `--ease-out` (entrances), `--ease-spring` (small bounces), `--dur-fast` 120ms, `--dur` 200ms, `--dur-slow` 320ms, `--dur-enter` 640ms; see *Motion* |

### Components

| Component | Classes |
|-----------|---------|
| Buttons | `.btn-primary`, `.btn-secondary`, `.btn-ghost`, `.btn-accent` (gold; the main action on dark surfaces), `.btn-glass` (secondary on dark), `.btn-outline-danger`, `.btn-icon` |
| Deep surfaces | `.hero-band` (rounded emerald band with glows and grain), `.hero-copy` (its text column), `.hero-glow` (two drifting glows for full-bleed dark areas), `.segmented-glass` |
| Labels | `.chip` (filters; `.is-active`, `.chip-filter` removable), `.pill.status-pill[data-status]`, `.pill-public` / `.pill-private`, `.type-label`, `.genre-link`, `.tag-link`, `.stars` |
| Inputs | Bootstrap fields restyled, `.input-icon` (leading icon), `.password-field`, `.star-input` (via `ui.star_input`), `.segmented`, `.type-picker` |
| Artwork | `ui.cover(obj)` → `.cover[data-type]` with an editorial placeholder per media type, a sheen on hover, and tilt towards the pointer inside `[data-tilt]`; `ui.mosaic(collection)` (tiles spread and zoom on hover) |
| Cards | `.item-card` (grid or list via `.item-grid.is-list`), `.rec-card` (`.rec-card-row` for the wide variant; `.match-badge` with `style="--m: 94"` draws a ring filled to the match), `.collection-card`, `.continue-card`, `.panel` |
| Charts | `.hbars`, `.colchart` (the current month is a striped emerald bar), `.thinbar`, `.donut` (SVG segments with `--len` / `--off` in path units), all with tooltips and a table view |
| Layout | `.page-head`, `.section` + `.section-head`, `.scroller` (horizontal gallery), `.stat-strip`, `.toolbar`, `.filter-panel` |
| Feedback | toasts (`Curio.showToast`), the confirmation dialog (`form[data-confirm]`), `.empty` / `ui.empty_state`, `.skeleton`, `.notice`, `.form-errors` |

Item and recommendation grids use CSS **subgrid**. Each card spans an artwork row and a text row, so covers stand on one "shelf" line and titles start together, whatever the mix of square music art and portrait posters.

## JavaScript

| File | Loaded on | Does |
|------|-----------|------|
| `curio.js` | every page | `window.Curio` helpers (`getJSON`, `postJSON`, `submitForm`, `showToast`, `confirm`, `cover`, `observeCovers`, `debounce`); toasts from flash messages; confirmation dialogs; favourites (with a spark burst); saving suggestions in the background; cover art looked up as cards scroll into view; forms sent once; duplicate collection-name warnings; content that loads later; copy, auto-submit filters, image preview, star-rating clear, password toggle, grid/list switch (cards glide to their new places), galleries, hash tabs |
| `motion.js` | every page | scroll reveals and staggered cards, growing charts, counters, the sliding sidebar marker, the navigation progress line, artwork tilt (see *Motion*) |
| `shell.js` | signed-in pages | sidebar collapse (remembered), global search combobox (suggestions, recent searches, ↑/↓/Enter/Esc, `/` and Ctrl/⌘+K), phone search toggle |
| `charts.js` | overview | chart tooltips, chart ↔ table switch, label fitting |
| `lookup.js` | add / edit item | type picker, search-as-you-type, result selection and details, manual entry, progressive reveal |
| `item-detail.js` | item page | one-click rating and status: re-submits the edit form with every current value in the background |
| `discover.js` | Discover | online search with "in your library" marking and one-click wishlist saves |

Behaviour hangs off `data-*` attributes (`data-confirm`, `data-favourite-toggle`, `data-ajax-save`, `data-autosubmit`, `data-copy`, `data-layout-switch`, `data-scroller`, `data-tabs`, `data-clear-rating`, `data-password-toggle`, `data-image-preview`, `data-filter-list`, `data-unique-name`, `data-fragment-src`, and the motion attributes below). Pages therefore need no inline JavaScript beyond the small pre-paint script in `base.html`.

## Motion

Motion follows the reference reel's language, adapted to Curio: content comes into focus as it appears, cards arrive one after another, charts grow, and the sidebar marker glides to the page you open. There is **no intro or splash screen**. Everything is CSS plus `IntersectionObserver`; no animation library is loaded.

| Attribute | Effect |
|-----------|--------|
| `data-animate` | the element rises into view (and out of a slight blur) when it is scrolled to |
| `data-stagger` | its children appear one after another, row by row as the grid scrolls into view; children added later (search results, background updates) animate too |
| `data-chart` | bars grow, the donut draws itself and the current month's bar rises last |
| `data-count-up="12.5"` | the number counts up to its value (decimals kept) |
| `data-tilt` | artwork tilts slightly towards the pointer, with a soft glare (fine pointers only) |

Headers (`.page-head`, `.hero-band`) animate with CSS alone as soon as the page paints. The landing headline rises word by word. Navigating shows a thin progress line and fades the old page while the next one loads; the click itself is never held back.

Rules that keep it safe:

* **Reduced motion.** The pre-paint script in `base.html` adds `html.motion` only when the visitor has not asked for reduced motion. Every hidden "before" state in the CSS is scoped to `html.motion`, so without it pages are complete and static, and numbers show their final values.
* **Failsafe.** If `motion.js` does not start (blocked or broken), the class is removed on `load` and nothing stays hidden.
* **No lingering transforms.** Entrances use `animation-fill-mode: backwards`, so no transform or filter remains afterwards. Containers that hold dropdown menus only fade, because a transform or filter on an ancestor would change where fixed-position menus appear. Dropdown menus animate the separate `translate`/`scale` properties, so Popper's positioning transform is never overridden.
* **Cheap to run.** Only `transform` and `opacity` animate (plus a short blur on headings), staggers are capped, and the glows drift with `transform`.

## Accessibility

* There's a skip link, landmarks, visible focus rings, and `aria-current` on navigation.
* Every icon-only button has a label.
* The global search follows the combobox pattern.
* Dialogs trap focus, and the confirmation dialog focuses **Cancel** first.
* Toasts are announced through a live region; errors stay until they are dismissed.
* Every chart has a table view and keyboard-reachable tooltips.
* Colours meet WCAG AA, and there are rules for `prefers-reduced-motion` and forced-colours mode.
