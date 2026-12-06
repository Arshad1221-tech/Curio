# Curio interface

The server-rendered interface for Curio: Jinja2 templates, one CSS design system on top of Bootstrap 5.3, and a few small vanilla-JavaScript modules. FastAPI renders the templates from `frontend/templates` and serves `frontend/static` at `/static` (see `TEMPLATES_DIR` and `STATIC_DIR` in `app/config.py`). There is no build step.

Every page works without JavaScript. Scripts only add conveniences such as live search, background saves, toasts, dialogs and galleries.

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
    ├── js/                    # curio.js, shell.js, charts.js, lookup.js, item-detail.js, discover.js
    └── img/                   # logo mark, logo tile, favicon, touch icon
```

### Adding a page

1. Extend `layouts/app.html` for signed-in pages, or `layouts/public.html` for public ones.
2. Pass `active` from the route (`"dashboard"`, `"items"`, `"collections"`, `"discover"`, `"recommendations"` or `"profile"`) so the sidebar and bottom nav highlight the right section.
3. Fill `{% block topbar %}` with `ui.breadcrumbs([...])`.
4. Start the content with a `.page-head` containing an `.eyebrow`, an `h1.page-title` and a `.page-lead`.
5. Load any page script in `{% block scripts %}`.

## Design system

All values are CSS custom properties at the top of `curio.css`.

| Role | Token | Value | Notes |
|------|-------|-------|-------|
| Page background | `--bg` (`--ivory-50`) | `#fbf8f2` | warm ivory |
| Cards, panels | `--surface` (`--ivory-0`) | `#fffdf9` | |
| Primary | `--forest-700` | `#214a37` | buttons, links, active states (9.4:1 on ivory) |
| Secondary | `--sage-100` … `--sage-700` | | genre labels, soft fills |
| Accent | `--gold-500` / `--gold-700` | `#bf9238` / `#85621b` | eyebrows, highlights; gold-700 is text-safe |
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
| Shadows | `--sh-xs` … `--sh-lg`, plus `--sh-art` / `--sh-art-hover` for artwork |
| Motion | `--ease`, `--dur-fast` 120ms, `--dur` 200ms, `--dur-slow` 320ms; all animation stops under `prefers-reduced-motion` |

### Components

| Component | Classes |
|-----------|---------|
| Buttons | `.btn-primary`, `.btn-secondary`, `.btn-ghost`, `.btn-accent` (on dark), `.btn-outline-danger`, `.btn-icon` |
| Labels | `.chip` (filters; `.is-active`, `.chip-filter` removable), `.pill.status-pill[data-status]`, `.pill-public` / `.pill-private`, `.type-label`, `.genre-link`, `.tag-link`, `.stars` |
| Inputs | Bootstrap fields restyled, `.input-icon` (leading icon), `.password-field`, `.star-input` (via `ui.star_input`), `.segmented`, `.type-picker` |
| Artwork | `ui.cover(obj)` → `.cover[data-type]` with an editorial placeholder per media type; `ui.mosaic(collection)` |
| Cards | `.item-card` (grid or list via `.item-grid.is-list`), `.rec-card` (`.rec-card-row` for the wide variant), `.collection-card`, `.continue-card`, `.panel` |
| Layout | `.page-head`, `.section` + `.section-head`, `.scroller` (horizontal gallery), `.stat-strip`, `.toolbar`, `.filter-panel` |
| Feedback | toasts (`Curio.showToast`), the confirmation dialog (`form[data-confirm]`), `.empty` / `ui.empty_state`, `.skeleton`, `.notice`, `.form-errors` |

Item and recommendation grids use CSS **subgrid**. Each card spans an artwork row and a text row, so covers stand on one "shelf" line and titles start together, whatever the mix of square music art and portrait posters.

## JavaScript

| File | Loaded on | Does |
|------|-----------|------|
| `curio.js` | every page | `window.Curio` helpers (`getJSON`, `postJSON`, `submitForm`, `showToast`, `confirm`, `cover`, `debounce`); toasts from flash messages; confirmation dialogs; favourites; saving suggestions in the background; automatic cover art; copy, auto-submit filters, image preview, star-rating clear, password toggle, grid/list switch, galleries, hash tabs |
| `shell.js` | signed-in pages | sidebar collapse (remembered), global search combobox (suggestions, recent searches, ↑/↓/Enter/Esc, `/` and Ctrl/⌘+K), phone search toggle |
| `charts.js` | overview | chart tooltips, chart ↔ table switch, label fitting |
| `lookup.js` | add / edit item | type picker, search-as-you-type, result selection and details, manual entry, progressive reveal |
| `item-detail.js` | item page | one-click rating and status: re-submits the edit form with every current value in the background |
| `discover.js` | Discover | online search with "in your library" marking and one-click wishlist saves |

Behaviour hangs off `data-*` attributes (`data-confirm`, `data-favourite-toggle`, `data-ajax-save`, `data-autosubmit`, `data-copy`, `data-layout-switch`, `data-scroller`, `data-tabs`, `data-clear-rating`, `data-password-toggle`, `data-image-preview`, `data-filter-list`). Pages therefore need no inline JavaScript beyond the small pre-paint script in `base.html`.

## Accessibility

* There's a skip link, landmarks, visible focus rings, and `aria-current` on navigation.
* Every icon-only button has a label.
* The global search follows the combobox pattern.
* Dialogs trap focus, and the confirmation dialog focuses **Cancel** first.
* Toasts are announced through a live region; errors stay until they are dismissed.
* Every chart has a table view and keyboard-reachable tooltips.
* Colours meet WCAG AA, and there are rules for `prefers-reduced-motion` and forced-colours mode.
