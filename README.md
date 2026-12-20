# Curio

**Current setup and submission guide** — [Run Curio and find the 20 upload files](docs/PROJECT_DOCUMENTATION.md). The reference below describes the earlier multi-file layout. Use the linked guide for current paths, commands and dependencies.

> **Collect what you love. Discover what’s next.**

Curio is a web application for organising your favourite **books, movies, TV shows, songs, albums** and other personal interests in one place. You can rate, tag, annotate and group items into collections, share collections through public links, export them as PDFs, and get **personalised recommendations** from a content-based recommendation engine written in Python.

---

## Contents

1. [Features](#features)
2. [Technology stack](#technology-stack)
3. [Project structure](#project-structure)
4. [Installation and setup](#installation-and-setup)
5. [Environment variables and API credentials](#environment-variables-and-api-credentials)
6. [Database initialisation](#database-initialisation)
7. [Running the application](#running-the-application)
8. [Performance and profiling](#performance-and-profiling)
9. [Running the tests](#running-the-tests)
10. [JSON API](#json-api)
11. [Known limitations](#known-limitations)
12. [Verification status](#verification-status)

---

## Features

| Area | What Curio provides |
|------|---------------------|
| **Accounts** | Registration, login and logout; PBKDF2-SHA256 password hashing; session cookies; profile editing (display name, email, bio); password change (which signs out every other device); account deletion |
| **Library** | Add, view, edit and delete books, movies, TV shows, songs, albums and "other" interests |
| **Personalisation** | 1–5 star ratings, favourites, personal tags, personal notes and a status (Wishlist / In progress / Completed) |
| **Collections** | Create, rename, describe and delete custom collections; add or remove items; an item can belong to many collections |
| **Search and filters** | A global search box (press <kbd>/</kbd> or <kbd>Ctrl</kbd>+<kbd>K</kbd>) with live suggestions from your library, recent searches and keyboard navigation; full-text search over title, creator, description, notes, genres and tags; filters by type, genre, tag, status, minimum rating and favourites with removable filter chips; four sort orders; grid and list views; pagination |
| **Metadata lookup** | A step-by-step add flow: choose the type, search **TMDB** (movies and TV), **Google Books** (books) or the **iTunes Search API** (songs and albums) as you type, pick a result to fill in details, genres, keywords and cover art, or enter everything by hand |
| **Recommendations** | Content-based ranking from genres, tags, creators, keywords, ratings and favourites, with a readable reason for every suggestion; a featured top match; starter picks for new users; optional online suggestions; one-click "Add to wishlist" without leaving the page |
| **Discover** | Search all three providers from one page, popular starter picks, browsing by media type and by genre, and rows of personal suggestions per type; results already in your library are marked |
| **Overview** | A personal overview: greeting, compact statistics, a recently-added gallery, items in progress, recommendations, "your taste" (favourite genres, library mix, rating insights) and further insights (activity, progress, top rated, collections, tags). Every chart has hover/keyboard tooltips and a **Table** view of its numbers |
| **Sharing** | Public, read-only share links for collections using unguessable tokens; links can be revoked; private notes and tags are never shown publicly |
| **PDF export** | Download one collection, a shared collection or your whole library as a PDF in the same style as the app: a deep emerald opening band with a Fraunces title, a fan of covers, statistics and a type-mix bar, then cards with cover thumbnails in two columns on ivory pages, grouped by type, with gold stars, status pills and favourite hearts, and personal notes at the end. Shared copies leave out notes, tags and statuses, as the shared page does. Generated with ReportLab |
| **Interface** | An editorial design system on Bootstrap 5.3: warm ivory and cream pages, a deep emerald sidebar and hero bands with soft glows, sage fills, muted gold calls to action and terracotta accents, with Fraunces display headings (an italic accent word) and Inter text. Includes a collapsible sidebar with a gliding current-page marker, a top bar with search, bottom navigation on phones, immersive item and collection headers, artwork-first cards, one-click rating and status, styled dialogs and toasts, skeleton loading, empty states and friendly error pages |
| **Motion** | Content rises into focus as it scrolls into view, cards arrive one after another, chart bars grow and the library-mix donut draws itself, numbers count up, artwork tilts towards the pointer, favourites burst into sparks, grid/list switches glide, and a thin line shows a page is loading. Built with CSS and IntersectionObserver, no animation library; there is no intro screen, nothing delays rendering or navigation, and `prefers-reduced-motion` turns it all off |

## Technology stack

| Layer | Technology |
|-------|------------|
| Frontend | HTML5, CSS3, **Bootstrap 5.3**, Bootstrap Icons, vanilla **JavaScript**; Jinja2 server-side templates (kept in `frontend/`, see [`frontend/README.md`](frontend/README.md)) |
| Backend | **Python** with **FastAPI**, served by Uvicorn |
| Database | **SQLite** (default) or **PostgreSQL**, e.g. a hosted Neon database |
| ORM | **SQLAlchemy 2.0** (typed `Mapped[...]` models) |
| Validation | Pydantic v2 schemas |
| PDF export | **ReportLab** |
| HTTP client | httpx (for TMDB, Google Books and iTunes) |
| Testing | pytest + FastAPI `TestClient` |
| Version control | Git |

Flask is not used.

## Project structure

```text
Curio/
├── app/
│   ├── main.py                    # FastAPI application factory, middleware, router registration
│   ├── config.py                  # Settings loaded from environment variables / .env
│   ├── database.py                # SQLAlchemy engine, sessions (autocommit for reads), init_db()
│   ├── migrations.py              # Idempotent upgrades for databases made by earlier versions
│   ├── core/                      # Cross-cutting concerns
│   │   ├── constants.py           # Media types, statuses, sort options, limits
│   │   ├── security.py            # Password hashing (PBKDF2), secure tokens
│   │   ├── csrf.py                # CSRF token issue/verification
│   │   ├── dependencies.py        # Current-user dependencies, login/logout helpers
│   │   ├── rate_limit.py          # Failed-login throttling
│   │   ├── errors.py              # Domain exceptions + global HTML/JSON error handlers
│   │   ├── forms.py               # Validation error → form message mapping
│   │   ├── params.py              # Safe parsing of ids and numbers from requests
│   │   ├── profiling.py           # Request timing, SQL counting, slow-request/slow-query logs
│   │   └── templating.py          # Jinja2 setup, flash messages, render/redirect helpers
│   ├── models/                    # SQLAlchemy models: User, Item, Tag, Collection + association tables
│   ├── schemas/                   # Pydantic schemas: user, item, collection, metadata, recommendation, stats
│   ├── services/                  # Business logic
│   │   ├── user_service.py        # Registration, authentication, profile, password, deletion
│   │   ├── item_service.py        # Item CRUD, tagging, search, filters, facets
│   │   ├── collection_service.py  # Collection CRUD, membership, duplicate protection
│   │   ├── metadata_service.py    # Chooses TMDB / Google Books / iTunes per media type
│   │   ├── recommendation_engine.py   # Pure-Python content-based recommender
│   │   ├── recommendation_service.py  # Builds candidate pool, runs the engine, caches rankings
│   │   ├── library_versions.py    # Change counters that tell cached recommendations they are stale
│   │   ├── stats_service.py       # Dashboard statistics
│   │   ├── chart_utils.py         # Axis ticks and percentages for dashboard charts
│   │   ├── sharing_service.py     # Public share tokens
│   │   ├── pdf_export.py          # ReportLab PDF generation (styled like the app)
│   │   ├── pdf_covers.py          # Cover thumbnails for PDFs, from the providers' image servers only
│   │   ├── text_utils.py          # Genre normalisation, keyword extraction
│   │   └── demo_data.py           # Optional demo account
│   ├── clients/                   # External API clients (base, tmdb, google_books, itunes)
│   ├── routers/                   # HTTP routes (pages + /api JSON endpoints)
│   ├── assets/fonts/              # Fraunces for PDF headings (SIL Open Font License, OFL.txt alongside)
│   └── data/catalogue.json        # Bundled starter catalogue used for recommendations
├── frontend/                      # The interface, served by FastAPI (see frontend/README.md)
│   ├── templates/                 # Jinja2 templates: layouts (app, public, auth), pages, partials
│   └── static/                    # css/curio.css (design system), js/ (curio, motion, shell, charts,
│                                  #   lookup, item-detail, discover), img/ (logo, icons)
├── scripts/init_db.py             # Creates tables and applies upgrades; --demo seeds a demo account
├── tests/                         # pytest unit and integration tests
├── docs/PROJECT_DOCUMENTATION.md  # Detailed project documentation
├── DELIVERABLES.md                # File-by-file list of deliverables
├── requirements.txt               # Runtime dependencies
├── requirements-dev.txt           # Runtime + test dependencies
├── .env.example                   # Template for environment variables (no secrets)
└── .gitignore
```

## Installation and setup

**Prerequisites:** Python **3.10 or newer** (the test run used 3.14), `pip`, and an internet connection for installing packages and calling the metadata APIs.

Run these commands from the project folder.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Then open `.env` and fill in the values described below. At minimum, set `CURIO_SECRET_KEY`.

## Environment variables and API credentials

All configuration comes from environment variables, which are normally kept in a local `.env` file. `.env` is excluded from Git; `.env.example` is the template and contains no secrets.

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `CURIO_SECRET_KEY` | Recommended | random per start-up | Signs session cookies. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. If empty, everyone is logged out whenever the server restarts. |
| `CURIO_DATABASE_URL` | No | `sqlite:///<project>/data/curio.db` | SQLAlchemy database URL. For Neon/PostgreSQL paste the `postgresql://…?sslmode=require` connection string as given; Curio uses the psycopg driver automatically |
| `CURIO_ENV` | No | `development` | `production` refuses to start without `CURIO_SECRET_KEY`, turns Secure cookies on by default and ignores `CURIO_DEBUG` |
| `CURIO_DEBUG` | No | `false` | FastAPI debug mode (development only; ignored in production) |
| `CURIO_SESSION_MAX_AGE` | No | `1209600` (14 days) | Session lifetime in seconds |
| `CURIO_SECURE_COOKIES` | No | `false` (`true` in production) | Marks cookies Secure; use `true` whenever Curio is served over HTTPS |
| `CURIO_HTTP_TIMEOUT` | No | `8` | Timeout (seconds) for external API calls |
| `TMDB_READ_ACCESS_TOKEN` | For movie/TV lookup | – | TMDB v4 read access token (preferred) |
| `TMDB_API_KEY` | For movie/TV lookup | – | TMDB v3 API key (alternative to the token) |
| `GOOGLE_BOOKS_API_KEY` | No | – | Optional; without it Google Books uses a small shared quota |
| `ITUNES_COUNTRY` | No | `US` | Two-letter iTunes store country |
| `CURIO_AUTO_COVERS` | No | `true` | Find cover art automatically for items and recommendations that have none |
| `CURIO_PDF_COVERS` | No | `true` | Put cover thumbnails in PDF exports (downloaded from the providers' image servers only); `false` uses drawn artwork tiles |
| `CURIO_PROFILE` | No | `false` | Log every request with its time and SQL statements, and add a `Server-Timing` header (see [Performance and profiling](#performance-and-profiling)) |
| `CURIO_SLOW_REQUEST_MS` | No | `1000` | Requests slower than this are always logged as warnings |
| `CURIO_SLOW_QUERY_MS` | No | `300` | SQL statements slower than this are always logged as warnings (the SQL text only, never the values) |

### Getting the API credentials

* **TMDB (movies and TV):** create a free account at <https://www.themoviedb.org/>, open *Settings → API*, request an API key, then copy the **API Read Access Token** into `TMDB_READ_ACCESS_TOKEN` (or the v3 key into `TMDB_API_KEY`). Without TMDB credentials, movie and TV lookup shows a clear "needs a TMDB key" message and you can still enter details by hand.
* **Google Books (books):** works without a key. For a personal quota, create an API key in the Google Cloud Console, enable the *Books API*, and set `GOOGLE_BOOKS_API_KEY`.
* **iTunes Search API (songs and albums):** no key is needed.

API keys are only ever used on the server. The browser calls Curio's own `/api/metadata/*` endpoints, so keys are never exposed to the browser.

## Database initialisation

Tables are created automatically when the application starts, and databases made by an earlier version are upgraded at the same time (see *Upgrading an existing database* below). You can also do both explicitly:

```bash
python -m scripts.init_db
```

The command lists every upgrade step it applied, and prints the database URL with any password hidden.

To create a **demo account** with sample items, ratings, tags and two collections (one of them shared) for presentations:

```bash
python -m scripts.init_db --demo
```

Demo login: username **`demo`**, password **`CurioDemo123`**.

**Cover art:** items without an image get a cover automatically while you browse (books from Google Books with Open Library as a keyless fallback, movies and TV from TMDB, music from iTunes); found covers are saved. To fill every missing cover at once, run `python -m scripts.fetch_covers`. Use the demo account only locally; do not create it on a public deployment.

By default the database is a single SQLite file at `data/curio.db`. To start again from scratch, stop the server and delete that file.

**Using Neon (PostgreSQL):** put your Neon connection string in `CURIO_DATABASE_URL`, run `pip install -r requirements.txt` (it includes the `psycopg` driver), then `python -m scripts.init_db` to create the tables in Neon. The automated tests always use a temporary SQLite database and never touch Neon.

### Upgrading an existing database

`create_all()` only creates missing tables; it never changes an existing one. The upgrade steps in `app/migrations.py` therefore run on every start (and from `python -m scripts.init_db`). Each step checks the schema first, so running them again changes nothing. They work on SQLite and PostgreSQL.

1. **Collection names.** Adds `collections.name_key` (the name in lower case, without extra spaces) and fills it in. Any collections whose names differ only by case or spacing, such as "Movies" and "movies" for the same user, are **renamed, not deleted**: the oldest keeps its name and the others become "movies (2)", "movies (3)" and so on. The new names are written to the log. Then the unique index `uq_collections_user_name_key` (one name per user) is created.
2. **Collection membership.** Curio's `collection_items` table already allows each item only once per collection (composite primary key). For a database without that guarantee, duplicate rows are removed, keeping one, and a unique index is added.
3. **Indexes** for "which collections contain this item", "items with this tag" and "recently added".

To upgrade by hand (for example before deploying): back up the database (Neon has point-in-time restore; for SQLite copy `data/curio.db`), then run `python -m scripts.init_db`.

### Duplicate protection

* A user can't have two collections whose names differ only by case or spacing ("Movies", "movies", "MOVIES" and "Movies   " are the same name). Different users may use the same name. The collection forms warn while you type. The server checks again, and the unique index on `(user_id, name_key)` stops two simultaneous requests from both succeeding.
* An item can be in a collection only once, but in any number of different collections. Adding uses `INSERT … ON CONFLICT DO NOTHING`, so repeated clicks, a stale second tab or simultaneous requests can't create duplicates, and the message says which items were already there.
* Forms that change data disable their submit button while the request is sent, so a double click sends one request.

## Running the application

With the virtual environment activated:

```bash
uvicorn app.main:app --reload
```

Then open <http://127.0.0.1:8000> in a browser.

* `--reload` restarts the server when code changes (development only).
* Interactive API documentation is available at <http://127.0.0.1:8000/api/docs>.
* A health check is available at <http://127.0.0.1:8000/health>.

## Performance and profiling

Every database statement is a network round trip. Against a hosted database such as Neon each one costs the full distance to its region: about 260 ms from the development machine to the Neon project used during development. Pages are therefore built from as few statements as possible:

* **Read-only requests run in autocommit mode**, so PostgreSQL needs no `BEGIN` before them and no `ROLLBACK` after them.
* **Pooled connections are checked only after 30 seconds of idling**, not on every request. Connections are reused most-recently-used first and replaced every 30 minutes, not every 5. Opening a connection costs several round trips.
* **Each page uses a few combined queries.** For example, all of the overview's statistics come from one pass over the library. Counts come back with each page of results. Item tags and collection counts are loaded in the same query.
* **Recommendations are cached per user.** A cached ranking is used only while the library is unchanged: any saved change to the user's items, tags or collections makes it stale. It is also refreshed after at most 5 minutes, which covers other users' shared collections. Discover, Recommendations and the overview then need no recommendation queries at all.
* **Online suggestions load in the background.** The Recommendations page is shown at once, and the TMDB, Google Books and iTunes requests run in parallel afterwards. Without JavaScript, a link loads them in one go.
* **Cover art loads lazily.** Images load as they scroll into view. Missing covers are looked up only for cards near the screen, three at a time, and remembered for the browser session. Covers already found are included in the page.
* **Static files are fingerprinted** (`/static/css/curio.css?v=…`), cached by browsers for a year and served gzip-compressed. Pages themselves are not compressed, because they contain the CSRF token.

To see what a page costs, set `CURIO_PROFILE=true` in `.env` and restart the server. Each request is then logged:

```text
INFO [curio.perf] GET /discover -> 200 in 41.2 ms (1 queries, 0.9 ms in the database)
```

The response also gets a `Server-Timing` header: open the browser's developer tools, then *Network*, a request, and *Timing*. Slow requests (over `CURIO_SLOW_REQUEST_MS`) and slow statements (over `CURIO_SLOW_QUERY_MS`) are logged as warnings even with profiling off.

`tests/test_performance.py` records how many statements each page may use, so a change that adds an N+1 query fails the tests.

## Running the tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary SQLite database and never call the real external APIs (metadata calls are stubbed).

## JSON API

Every page is server-rendered, but the main data is also available as JSON for the signed-in user. The full list is in `/api/docs`.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/me` | Current user profile |
| GET | `/api/items` | List or search items (`q`, `type`, `tag`, `genre`, `favourites`, `sort`, `page`) |
| GET | `/api/items/{id}` | One item |
| POST | `/api/items/{id}/favourite` | Toggle favourite (requires the `X-CSRF-Token` header) |
| GET | `/api/collections` | List collections |
| GET | `/api/metadata/sources` | Which metadata providers are configured |
| GET | `/api/metadata/search?type=&q=` | Search TMDB / Google Books / iTunes |
| GET | `/api/metadata/details?type=&source=&id=` | Full details for one result |
| GET | `/api/recommendations` | Ranked recommendations (`type`, `online`, `limit`) |
| GET | `/recommendations/results` | The results part of the Recommendations page as HTML (`type`, `online`), fetched in the background |
| GET | `/api/stats` | Dashboard statistics |

## Known limitations

* **Hand-written migrations.** Schema changes are applied by the idempotent steps in `app/migrations.py`, not by a migration framework such as Alembic. That suits this small schema; a larger project would adopt Alembic.
* **Single-process assumptions.** The failed-login limiter, the metadata and cover caches and the recommendation cache live in memory. They reset on restart and are not shared between multiple server workers. With several workers a cached recommendation list can be up to 5 minutes out of date on the other workers.
* **Database distance.** Each round trip to a hosted database costs the network distance to its region. Running the app in the same region as the database (or choosing a nearer Neon region) is the single biggest speed-up still available. Neon's free plan also suspends an idle database after about 5 minutes, so the first request after a pause waits for it to wake up.
* **PDF fonts.** PDF headings use the bundled Fraunces font and body text the built-in Helvetica. Together they cover Western and Central European letters (an item title such as "Dvořák" switches to Fraunces). Other scripts (for example Cyrillic, Chinese or Arabic) will not render correctly.
* **PDF covers.** The server downloads covers for PDFs only from the providers' image servers (TMDB, iTunes, Google Books, Open Library), because a cover address typed into the item form could point anywhere, including the server's own network. Items with a cover from another site, or with no cover yet, get a drawn tile in their type's colours (as on the web, a cover found later appears in the next export). Downloads are limited to 6 MB per image and 15 seconds per export, so a very large library's first export can take a few seconds longer; thumbnails are then cached in memory for 12 hours.
* **External services.** TMDB needs your own free API key. Google Books without a key has a small shared daily quota. The iTunes API has no "popular by genre" endpoint, so online music suggestions are based on a genre search term. Cover images are loaded directly from the providers' servers.
* **Recommendation catalogue.** The bundled starter catalogue is intentionally small (65 well-known titles). Wider suggestions come from the community (other users' shared collections) and from the optional online mode.
* **Accounts.** There is no email verification, password-reset email or administrator role.
* **Sessions.** Session data (user id and CSRF token only) is stored in a signed cookie, so it cannot be tampered with, but it is not encrypted.
* **Deployment.** The hosting platform and production configuration (HTTPS termination, process manager, backups) are **to be decided**. Curio is set up for local use; see `docs/PROJECT_DOCUMENTATION.md`.
* **Licence:** **To be decided.** Choose a licence (for example MIT) if the code will be published.

## Verification status

* The automated test suite (**115 tests**) passes with Python 3.14, FastAPI 0.165, SQLAlchemy 2.0.59, Pydantic 2.14 and ReportLab 5.1. It covers authentication, sessions, CSRF, items, search and filters, collections, sharing, PDF export, statistics and the dashboard charts, recommendations, the Discover page, the metadata endpoints, malformed input and production configuration. It also covers:
  * duplicate collection names and memberships, including repeated and simultaneous requests
  * upgrading an old-schema database that contains duplicates
  * a SQL statement budget for every page
  * shared PDFs leaving out notes, tags and statuses, and PDFs with awkward content (very long words and names, other scripts, markup characters, 5,000-character notes)
  * PDF cover downloads: only from the providers' image hosts, redirects checked at every hop, unusable responses falling back to drawn tiles, and caching (all with a fake network)
* A scripted browser run in headless Chrome against a temporary demo database passed **119 checks**, with no unexpected console errors. It covered every page and flow, including the duplicate-name warning, double-clicked buttons, adding from a stale second tab, online suggestions loading in the background, covers looked up only on screen, and phone and tablet layouts.
* **Performance** was measured against a copy of a 300-item library, with every database round trip delayed 260 ms (the measured distance from the development machine to Neon). In headless Chrome, the time from a sidebar click to a visible page went from 2.7 s to 0.5 s on Discover, from 7.9 s to 1.5 s on the overview, from 2.5 s to 1.2 s on the library and from 2.0 s to 0.4 s on Recommendations.
* Every page was also checked visually at desktop, tablet (820px) and phone (390px) widths, with no horizontal overflow.
* A separate browser run checked the motion layer (**17 checks**):
  * with reduced motion switched on, everything shows at once and numbers show their final value;
  * if `motion.js` fails to load, nothing stays hidden;
  * sections rise in when scrolled to;
  * chart bars grow and the current month is striped, the donut draws itself and counters count up;
  * the sidebar marker glides between pages and a progress line appears as soon as a link is clicked;
  * the grid/list switch animates, favourites burst into sparks and search results added later still appear;
  * no page errors.
* Text and control colours were checked against WCAG AA (muted text at least 5:1, form-field borders 3:1), and the chart colours with a colour-vision-deficiency validator. Text on the deep emerald surfaces was measured against the rendered background, glows included, and is at least 4.8:1 everywhere.
* Live lookups were exercised against the **iTunes** API. TMDB was not tested (no key was configured) and Google Books returned its keyless quota error, so check those with your own keys before a demonstration.
