# Curio — React frontend

> **Collect what you love. Discover what’s next.**

A React + Vite frontend for Curio, built from the screens in [`../design/`](../design/) (login, dashboard, My Collections, Discover, Recommendations and Wishlist, each in dark and light mode). It talks to the **existing FastAPI backend without any backend changes**.

---

## Contents

1. [Features](#features)
2. [Design system](#design-system)
3. [Project structure](#project-structure)
4. [Setup](#setup)
5. [Running](#running)
6. [How the frontend talks to the backend](#how-the-frontend-talks-to-the-backend)
7. [Backend limitations](#backend-limitations-and-how-the-ui-handles-them)
8. [Verification](#verification)

---

## Features

| Page | What it does | Backend used |
|------|--------------|--------------|
| **Login** | Split-screen design with dark/light art, email **or** username + password, show/hide password, validation and backend error messages | `POST /login` |
| **Register** | Username, email, display name, password + confirmation, field-level errors from the server | `POST /register` |
| **Dashboard** | Welcome header, stat cards (Books, Movies & TV, Music, Total + “added in the last 30 days”), Continue Where You Left Off (in-progress items), Collection Overview donut, Recommended for You (one-click add to wishlist), Recent Activity | `/api/stats`, `/api/items`, `/api/recommendations` |
| **My Collections** | Category stat cards and tabs, Recently Added, Your Collections (cover mosaics, rename, export PDF, delete), full library with search, status filter, favourites filter, sorting, grid/list views, add/edit/delete items, favourite toggle, add to collection | `/api/items`, `/api/collections`, item and collection form routes |
| **Collection detail** | Items in the collection, add items from your library, remove items, rename, delete, export PDF, create/copy/revoke a public share link | collection routes, `/collections/{id}/export.pdf`, share routes |
| **Item detail** | Cover, details, genres and tags, quick star rating, status, favourite, collections, edit and delete | `/api/items/{id}`, item form routes |
| **Discover** | Online search across TMDB, Google Books and iTunes (add to library or wishlist), a featured carousel, “Popular in your genres” (online discovery), “Because you collect {genre}”, catalogue and community rows | `/api/metadata/search`, `/api/recommendations?online=true` |
| **Recommendations** | Category tabs, a “Because you enjoy …” carousel built from the engine’s own explanations, real match percentages, add to wishlist, online-suggestion toggle, genres Curio has learned | `/api/recommendations`, `/recommendations/save`, `/api/stats` |
| **Wishlist** | Wishlist stats, category tabs with counts, search, sorting, grid/list, multi-select with bulk “mark collected”, add to collection and remove | `/api/items`, item routes |
| **Settings** | Theme (dark navy / light sand), metadata source status, password change, export library PDF, delete account | `/api/metadata/sources`, `/profile/password`, `/profile/delete`, `/export/library.pdf` |
| **Profile** | Avatar, member since, stats, edit display name, email and bio | `/api/me`, `/api/stats`, `POST /profile` |

Across the app:

- **Dark and light themes:** saved in `localStorage`, defaulting to the system setting, and applied before first paint (no flash).
- **Responsive layout:** a collapsible sidebar drawer below 1024px, grids that adapt to width, and no horizontal scrolling at 390px.
- **Cover art:** missing covers are filled in through the backend’s cover endpoints, three requests at a time, cached, and saved for library items.
- **Loading and empty states:** skeleton loaders, empty states and error states with a retry button.
- **Feedback:** toast notifications, and buttons that show progress and block double submits.
- **Accessibility:** a skip link, visible focus rings, labelled icon buttons, dialogs that trap focus and return it, keyboard-operable menus and carousels, and support for `prefers-reduced-motion`.

## Design system

The colours were sampled from the design images and set up as CSS variables in [`src/styles/tokens.css`](src/styles/tokens.css):

| Role | Dark | Light |
|------|------|-------|
| Background | Navy `#0b1120` | Sand `#f7efe7` |
| Sidebar | `#0f1628` | `#fbf5ef` |
| Cards / surfaces | `#131c31`, `#18233b` | `#fffdfa`, `#f8efe6` |
| Text | `#f4f1ec` | Navy `#14213d` |
| Accent (buttons, active nav, highlights) | Tangerine `#f68e29` → `#ffa24a` | Tangerine `#f68e29`, accent text `#b9520a` |

Contrast choices:

- **Primary buttons** use **navy text on tangerine** (7.9:1). White on the design’s tangerine is only 2.4:1, below WCAG AA.
- **Accent text** is `#ffa24a` on navy (9.4:1) and `#b9520a` on sand (4.8:1).

The decorative art (login backgrounds, shelf scene, sidebar books and plant, stat-card objects) was cropped from the `design/` references into [`src/assets/art/`](src/assets/art/), with feathered edges so it blends into both themes. Film and book posters seen in the mock-ups are *not* reused; real covers come from the metadata APIs. The Curio logo is an SVG recreation of the mark in the designs.

Type is **Plus Jakarta Sans**, and icons come from **lucide-react**.

## Project structure

```text
frontend/
├── index.html              # app shell; applies the saved theme before first paint
├── vite.config.js          # React plugin, /backend proxy, build chunks
├── .env.example            # frontend settings (no secrets)
├── public/favicon.svg
└── src/
    ├── main.jsx, App.jsx   # entry point and providers
    ├── routes/AppRoutes.jsx        # lazy-loaded routes, auth guards
    ├── layouts/            # AppLayout (sidebar + top bar), AuthLayout (split screen)
    ├── pages/              # Login, Register, Dashboard, Collections, CollectionDetail,
    │                       # ItemDetail, Discover, Recommendations, Wishlist, Settings, Profile, NotFound
    ├── components/         # Poster, MediaCard, StatCard, Donut, HeroCarousel, Modal, Menu,
    │                       # ItemFormModal, AddToCollectionModal, CollectionFormModal, Fields, …
    ├── contexts/           # Theme, Auth, Library (shared item/collection cache), Toast
    ├── hooks/              # useAsync, useDebounce, useAutoCover, useItemActions, useDismiss
    ├── services/           # API client (see below)
    ├── styles/             # tokens, base, components, layout, pages
    ├── utils/              # media types, formatting, art map
    └── assets/art/         # artwork cropped from design/
```

## Setup

Prerequisites: **Node.js 18+** (developed with Node 22) and the Curio backend set up as described in the root [`README.md`](../README.md).

```bash
cd frontend
npm install
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `CURIO_BACKEND_URL` | `http://127.0.0.1:8000` | Where the FastAPI backend runs; the dev and preview servers proxy `/backend/*` there |
| `VITE_API_BASE` | `/backend` | Path the browser uses to reach the backend |
| `PORT` | `5173` | Dev server port |

No API keys belong in the frontend. TMDB, Google Books and iTunes keys stay in the backend’s own `.env`.

## Running

1. Start the backend from the project root, unchanged:

   ```bash
   uvicorn app.main:app --reload
   ```

2. Start the frontend in another terminal:

   ```bash
   cd frontend
   npm run dev
   ```

3. Open **http://localhost:5173**. With demo data (`python -m scripts.init_db --demo`), log in with `demo` / `CurioDemo123`.

Production build:

```bash
npm run build        # outputs dist/
npm run preview      # serves dist/ on http://localhost:4173 with the same /backend proxy
```

**Deploying:** serve `dist/` and the backend from the **same origin**. For example, a reverse proxy can send `/backend/*` to FastAPI (stripping the `/backend` prefix) and everything else to `dist/index.html` (SPA fallback). The backend has no CORS configuration, so a different origin would block the browser’s requests.

## How the frontend talks to the backend

Everything is in [`src/services/`](src/services/). Every path, method and field name was read from `app/routers/` and is used exactly as the backend defines it.

- **`http.js`:**
  - JSON `GET`s with the session cookie.
  - Consistent `ApiError` objects (auth, network, validation, not found).
  - A broadcast on HTTP 401, so the app returns to the login page.
- **`csrf.js`:**
  - The backend protects writes with a per-session CSRF token that it only prints in server-rendered pages (`<meta name="csrf-token">`), so the token is read from the public landing page.
  - The token is refreshed after login and logout, when the backend rotates it.
  - The same request also clears the backend’s one-time flash messages, which would otherwise pile up in the session cookie.
- **`forms.js`:**
  - Writes go to the backend’s existing HTML form routes, posted as `application/x-www-form-urlencoded` with `csrf_token`.
  - A followed `303` redirect means success, and its target gives the new ID (for example `/items/42`).
  - A `400` response re-renders the form, and its field errors are parsed and shown next to the matching inputs.
  - A `403` (expired token) is retried once with a fresh token.
  - `X-CSRF-Token` JSON posts are used for the favourite and cover endpoints.
- **`pages.js`:** read-only parsing of a few server-rendered pages, for data the JSON API doesn’t expose (see limitations).
- **`api.js`:** one function per backend capability (`auth`, `items`, `collections`, `metadata`, `recommendations`, `stats`, `profile`).

Endpoints used:

| Area | Endpoints |
|------|-----------|
| Auth | `GET /api/me`, `POST /login`, `POST /register`, `POST /logout` |
| Items | `GET /api/items` (all pages), `GET /api/items/{id}`, `GET /items/{id}/edit` (read-only), `POST /items/new`, `POST /items/{id}/edit`, `POST /items/{id}/delete`, `POST /items/{id}/collections`, `POST /api/items/{id}/favourite`, `POST /api/items/{id}/cover` |
| Collections | `GET /api/collections`, `GET /collections` and `GET /collections/{id}` (read-only), `POST /collections`, `POST /collections/{id}/edit`, `POST /collections/{id}/delete`, `POST /collections/{id}/items`, `POST /collections/{id}/items/{item}/remove`, `POST /collections/{id}/share`, `POST /collections/{id}/unshare`, `GET /collections/{id}/export.pdf` |
| Discovery | `GET /api/metadata/search`, `/details`, `/cover`, `/sources`, `GET /api/recommendations`, `POST /recommendations/save` |
| Account | `GET /api/stats`, `POST /profile`, `POST /profile/password`, `POST /profile/delete`, `GET /export/library.pdf` |

## Backend limitations and how the UI handles them

The backend was treated as fixed. Where a design element has no backend support, the UI leaves it out or shows what *is* available, rather than inventing it.

| Design element | Situation | What the frontend does |
|----------------|-----------|------------------------|
| “Remember me”, “Forgot password?” | No password-reset endpoint; session length is fixed server-side (14 days) | Omitted from the login page |
| “Email address” field | The backend logs in with a username **or** email | Field labelled “Email address or username” |
| Notification bell | No notifications endpoint | Omitted; the theme toggle sits in that spot |
| Progress % on “Continue where you left off” | Items only have a status (wishlist / in progress / completed) | Shows in-progress items with an “In progress” badge, no percentages |
| Recent activity feed | No activity log | Built from each item’s real added/updated timestamps |
| “Trending”, “New releases” | No trending or release-date endpoints | Discover uses the recommendation engine instead: catalogue, community, and online “Popular in your genres” (TMDB/Google Books/iTunes discovery) |
| “Tune your recommendations — Update preferences” | No preferences endpoint; the engine learns from ratings, favourites and tags | Shows the genres Curio has learned, plus the backend’s online-suggestion option |
| Collection contents, share link, collection covers, an item’s keywords/external link/collections | Not in the JSON API | Read (never written) from the existing server-rendered pages. If those templates change, update `src/services/pages.js` |
| Editing items | The edit route replaces every field | The current values are loaded from the item’s edit form first, so nothing (keywords, external link, collections) is lost |
| Library search and filters | `/api/items` returns 24 items per page with no total count | All pages are loaded once into a shared cache and filtered in the browser. This is fast for personal libraries; very large libraries take longer to load |
| Bulk actions | No bulk endpoints | Sent one request per item |
| Public shared page | Rendered by the backend (no JSON) | Share links open the backend’s own public page |
| Movie/TV lookup and covers | Need a TMDB key in the backend `.env` | Each search group shows the backend’s “needs a TMDB key” message |
| Cross-origin hosting | No CORS on the backend | Same-origin proxy (`/backend`) in dev, preview and production |

## Verification

These checks were run against the unchanged backend, using a temporary SQLite database with demo data:

- **Build:** `npm run build` succeeds. Each page is a separate lazy chunk; the app shell is about 30 KB gzipped plus 54 KB for React.
- **Browser test:** an automated run in headless Chrome passed **46 of 46** checks, with no uncaught page errors and no failed network requests. It covered:
  - login, including the wrong-password message and the password eye;
  - dashboard counts matching `/api/stats`, and top-bar search;
  - add item, favourite, new collection and the duplicate-name error, adding to a collection, and share/unshare plus the public page;
  - quick rating and status change keeping all other fields, and bulk “mark collected” on the wishlist;
  - saving a recommendation, online search plus adding a result, and profile update;
  - theme switching (persisted, no flash after reload), and item delete;
  - mobile layout at 390px with no overflow, and the drawer menu;
  - logout and the protected-route redirect, and registration with validation.
- **Visual check:** screenshots of every page in both themes and at phone width were compared with the designs.
- **Not checked:** live TMDB searches (no key was used in testing; Google Books’ keyless quota was also exhausted), so those groups showed their configured-error messages. iTunes searches and covers worked.
