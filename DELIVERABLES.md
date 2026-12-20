# Curio — Original deliverables

Use the [current 20-file checklist](docs/PROJECT_DOCUMENTATION.md#files-to-submit) for the refactored application. The inventory and archive below describe the earlier version.

**Curio** · *Collect what you love. Discover what’s next.*

This document records the original feature checklist and source layout.

## 1. Feature checklist

| Feature | Status | Where |
|---------|--------|-------|
| User registration, login and logout | Implemented | `app/routers/auth.py`, `app/services/user_service.py` |
| Secure password hashing | Implemented (PBKDF2-SHA256, 600k iterations, per-user salt) | `app/core/security.py` |
| User profile management (details, password, account deletion) | Implemented (Profile and Settings tabs) | `app/routers/profile.py`, `frontend/templates/profile/profile.html` |
| Add, view, edit and delete books, movies, TV shows, songs (+ albums, other) | Implemented | `app/routers/items.py`, `app/services/item_service.py` |
| Create, rename and delete custom collections | Implemented; names are unique per user ignoring case and spacing (warned while typing, checked by the server, enforced by a unique index), and an item appears at most once per collection | `app/routers/collections.py`, `app/services/collection_service.py`, `app/models/collection.py` |
| Organise items into collections and lists (status lists: Wishlist / In progress / Completed) | Implemented | `collection_items` table, `Item.status` |
| Ratings, favourites, tags and personal notes | Implemented | `app/models/item.py`, `app/models/tag.py` |
| Search and filter items | Implemented (global search with suggestions; text search; type, genre, tag, status, rating and favourite filters; sorting; grid/list views; pagination) | `app/services/item_service.py`, `frontend/templates/items/list.html`, `frontend/static/js/shell.js` |
| TMDB movie/TV metadata and posters | Implemented; **requires your free TMDB key** in `.env` | `app/clients/tmdb.py` |
| Google Books book information and covers | Implemented (key optional) | `app/clients/google_books.py` |
| iTunes song and album information and artwork | Implemented (no key needed) | `app/clients/itunes.py` |
| API credentials in environment variables + `.env.example` | Implemented | `app/config.py`, `.env.example` |
| Content-based recommendations (genres, tags, keywords, ratings, favourites) | Implemented in pure Python, with explanations and cold start | `app/services/recommendation_engine.py`, `app/services/recommendation_service.py` |
| Dashboard with counts and personal statistics | Implemented as a personal overview: compact statistics, recently added, in progress, recommendations, and charts (favourite genres, library mix, ratings, activity, progress, collections, tags), each with tooltips and a table view | `app/services/stats_service.py`, `app/services/chart_utils.py`, `frontend/templates/dashboard.html`, `frontend/static/js/charts.js` |
| Discover page | Implemented (online search across TMDB, Google Books and iTunes; starter picks; browse by type and genre) | `app/routers/recommendations.py`, `frontend/templates/discover/index.html`, `frontend/static/js/discover.js` |
| Public sharing links for collections | Implemented (create, copy, revoke; read-only public page) | `app/services/sharing_service.py`, `app/routers/sharing.py` |
| Export collections to PDF (ReportLab) | Implemented (collection, shared collection, whole library), styled like the app: emerald opening band, Fraunces headings, cards with cover thumbnails grouped by type | `app/services/pdf_export.py`, `app/services/pdf_covers.py`, `app/routers/export.py`, `app/assets/fonts/` |
| Responsive interface for desktop and mobile | Implemented: editorial design system on Bootstrap 5.3 (ivory and cream pages, deep emerald sidebar and hero bands, sage, gold and terracotta) with a collapsible sidebar and phone bottom navigation (checked at desktop, 820px tablet and 390px phone widths) | `frontend/templates/`, `frontend/static/css/curio.css` |
| Motion | Implemented: scroll reveals, staggered cards, growing charts and a drawing donut, counters, a gliding sidebar marker, artwork tilt, favourite sparks, gliding grid/list switch and navigation feedback; off for reduced motion; no intro screen | `frontend/static/js/motion.js`, `frontend/static/css/curio.css` (sections 19–20) |
| Curio name and tagline on the landing page and README | Implemented | `frontend/templates/landing.html`, `README.md` |
| Error handling and input validation | Implemented (HTML error pages, JSON errors for `/api`, field-level form errors, safe parsing of ids and numbers) | `app/core/errors.py`, `app/core/forms.py`, `app/core/params.py`, `app/schemas/` |
| Performance | Pages need 1–5 database queries. Read-only requests skip BEGIN/ROLLBACK, and idle connections are pinged only after 30 s. Recommendations are cached and invalidated on change. Online suggestions load in the background. Covers are looked up only for cards on screen. Static files are cached and compressed. Request profiling (`CURIO_PROFILE`) is available. See README, "Performance and profiling" | `app/database.py`, `app/core/profiling.py`, `app/services/recommendation_service.py`, `app/services/library_versions.py` |
| Upgrading existing databases | Automatic, idempotent schema upgrades on start-up (or `python -m scripts.init_db`) | `app/migrations.py` |
| Automated tests | 115 tests, all passing, plus a scripted browser run of the interface (see README) | `tests/` |

## 2. Files and their purposes

### Root

| File | Purpose |
|------|---------|
| `README.md` | Overview, features, stack, structure, setup, environment variables, database initialisation, running, tests, API, limitations |
| `DELIVERABLES.md` | This file: deliverables and feature status |
| `docs/PROJECT_DOCUMENTATION.md` | Objectives, requirements, modules, database design, recommendation approach, API integrations, security, assumptions and limitations |
| `requirements.txt` | Runtime dependencies (FastAPI, Uvicorn, SQLAlchemy, Pydantic, Jinja2, python-multipart, itsdangerous, httpx, ReportLab, python-dotenv) |
| `requirements-dev.txt` | Runtime dependencies plus pytest |
| `.env.example` | Template for all environment variables; contains no secrets |
| `.gitignore` | Excludes virtual environments, `.env`, the SQLite database, caches and archives |

### Application core (`app/`)

| File | Purpose |
|------|---------|
| `app/__init__.py` | Package marker and version |
| `app/main.py` | FastAPI application factory: middleware, security headers, static files, routers, error handlers, start-up DB creation |
| `app/config.py` | Environment-driven settings, paths, app name and tagline |
| `app/database.py` | SQLAlchemy engine (SQLite foreign keys on; for PostgreSQL a LIFO pool that pings only idle connections), sessions (autocommit for read-only requests), `get_db`, `init_db` |
| `app/migrations.py` | Idempotent upgrades for databases created by earlier versions (collection name keys, unique indexes, lookup indexes) |
| `app/core/constants.py` | Media types, statuses, sources, sort options and limits |
| `app/core/security.py` | Password hashing and verification, rehash detection, secure tokens |
| `app/core/csrf.py` | CSRF token generation and verification |
| `app/core/dependencies.py` | Current-user dependencies, login and logout session handling |
| `app/core/rate_limit.py` | Failed-login throttling |
| `app/core/errors.py` | Domain exceptions and global exception handlers |
| `app/core/forms.py` | Converts validation errors into form messages |
| `app/core/params.py` | Safe parsing of ids and numbers from paths, query strings and forms |
| `app/core/templating.py` | Jinja2 configuration, flash messages, render/redirect helpers, safe `next` URLs, fingerprinted static URLs |
| `app/core/profiling.py` | Request timing and SQL counting: `Server-Timing` header, slow-request and slow-query logging |

### Models (`app/models/`)

| File | Purpose |
|------|---------|
| `__init__.py` | Exports all models |
| `base.py` | UTC timestamp helper |
| `associations.py` | `item_tags` and `collection_items` many-to-many tables (composite keys, lookup indexes) |
| `user.py` | `User` model |
| `item.py` | `Item` model with rating constraint and helper properties |
| `tag.py` | `Tag` model (unique per user) |
| `collection.py` | `Collection` model with share token and a case-insensitive name key (unique per user) |

### Schemas (`app/schemas/`)

| File | Purpose |
|------|---------|
| `user.py` | Registration, profile update, password change, user output |
| `item.py` | Item input validation (genres, tags, URLs, ranges) and output |
| `collection.py` | Collection input and output |
| `metadata.py` | Normalised external metadata result and source status |
| `recommendation.py` | Recommendation JSON output |
| `stats.py` | Dashboard statistics JSON output |

### Services (`app/services/`)

| File | Purpose |
|------|---------|
| `user_service.py` | Registration, authentication, profile, password, deletion, account summary |
| `item_service.py` | Item CRUD, tags, keywords, search, filters, sorting, pagination, facets |
| `collection_service.py` | Collection CRUD, duplicate-safe membership, counts and covers in one query |
| `metadata_service.py` | Chooses the right provider and converts errors |
| `recommendation_engine.py` | Pure-Python content-based recommender (features, profile, IDF, cosine, explanations) |
| `recommendation_service.py` | Builds catalogue, community and online candidates (online in parallel), runs the engine and caches the rankings |
| `library_versions.py` | Change counters, updated after each commit, that tell cached recommendations they are out of date |
| `stats_service.py` | Dashboard statistics (counts, shares, monthly activity, largest collections) from one pass over the library |
| `chart_utils.py` | Axis ticks and whole-number percentages for the dashboard charts |
| `sharing_service.py` | Share tokens and public lookup |
| `pdf_export.py` | ReportLab PDF generation, styled like the app |
| `pdf_covers.py` | Cover thumbnails for PDFs, downloaded only from the providers' image servers and cached |
| `text_utils.py` | Genre canonicalisation, list cleaning, keyword extraction |
| `demo_data.py` | Optional demo account for presentations |
| `cover_service.py` | Automatic cover art for items and recommendations without an image |

### External API clients (`app/clients/`)

| File | Purpose |
|------|---------|
| `base.py` | Shared HTTP helper, error mapping, TTL cache, year/HTTPS helpers |
| `tmdb.py` | TMDB search, details (credits, keywords), genres, discover |
| `google_books.py` | Google Books search, details, subject discovery |
| `itunes.py` | iTunes song/album search, lookup, genre search |
| `open_library.py` | Open Library book-cover search (keyless fallback for covers) |

### Routes (`app/routers/`)

| File | Purpose |
|------|---------|
| `pages.py` | Landing page |
| `auth.py` | Register, login, logout |
| `profile.py` | Profile page, updates, password, deletion, `/api/me` |
| `dashboard.py` | Dashboard page, `/api/stats` |
| `items.py` | Library, item forms, detail, delete, collections, `/api/items` |
| `collections.py` | Collections list, detail, edit, delete, membership, `/api/collections` |
| `metadata.py` | `/api/metadata/sources`, `/search`, `/details` |
| `recommendations.py` | Recommendations and Discover pages, background results (`/recommendations/results`), save suggestion, `/api/recommendations` |
| `sharing.py` | Enable/disable sharing, public page and public PDF |
| `export.py` | Collection and library PDF downloads |

### Data

| File | Purpose |
|------|---------|
| `app/data/catalogue.json` | Starter catalogue of 65 titles for recommendations |

### Interface (`frontend/`)

The templates and static files live outside the Python package; `app/config.py` points FastAPI at them. See `frontend/README.md` for the design system.

| File | Purpose |
|------|---------|
| `frontend/templates/base.html` | Document skeleton: fonts, Bootstrap, toasts, confirmation dialog, scripts |
| `frontend/templates/layouts/app.html` | Signed-in shell: collapsible sidebar, top bar with global search, phone bottom navigation |
| `frontend/templates/layouts/public.html`, `auth.html` | Public site header/footer; split-screen log-in and sign-up layout |
| `frontend/templates/landing.html` | Product landing page with the name and tagline |
| `frontend/templates/dashboard.html` | Personal overview with statistics, galleries, recommendations and charts |
| `frontend/templates/auth/login.html`, `register.html` | Authentication forms |
| `frontend/templates/profile/profile.html` | Profile and Settings tabs: details, password, data export, sources, account deletion |
| `frontend/templates/items/list.html`, `form.html`, `detail.html` | Library, step-by-step add/edit flow with online lookup, item page with one-click rating and status |
| `frontend/templates/collections/list.html`, `detail.html` | Collections overview and detail with sharing panel |
| `frontend/templates/discover/index.html` | Discover page |
| `frontend/templates/recommendations/index.html`, `_results.html` | Recommendations page; its results part, also served on its own when online suggestions arrive |
| `frontend/templates/shared/collection.html` | Public shared collection page |
| `frontend/templates/errors/error.html` | Friendly error page |
| `frontend/templates/partials/_macros.html` | Reusable UI macros (covers, mosaics, stars, star input, labels, empty states, charts, pagination) |
| `frontend/templates/partials/_item_card.html`, `_recommendation_card.html`, `_logo.html` | Card components and logo |
| `frontend/static/css/curio.css` | Design system: colour, type, spacing, radius and shadow tokens; components; layouts; validated chart colours; responsive, reduced-motion and print rules |
| `frontend/static/js/curio.js` | Shared helpers and behaviour: toasts, confirmation dialogs, favourites, saving suggestions, on-screen-only cover lookups, sending forms once, duplicate collection-name warnings, content that loads later, copy link, filters, tabs, galleries |
| `frontend/static/js/motion.js` | Scroll reveals, staggered cards, growing charts, counters, the gliding sidebar marker, navigation feedback and artwork tilt |
| `frontend/static/js/shell.js` | Sidebar collapse and the global search combobox |
| `frontend/static/js/charts.js` | Chart tooltips and chart/table toggles |
| `frontend/static/js/lookup.js` | Add/edit flow and "Find it online" lookup |
| `frontend/static/js/item-detail.js` | One-click rating and status changes on the item page |
| `frontend/static/js/discover.js` | Online search on the Discover page |
| `frontend/static/img/logo-mark.png`, `logo-tile.png`, `favicon.png`, `apple-touch-icon.png` | Curio logo and icons |

### Scripts and tests

| File | Purpose |
|------|---------|
| `scripts/init_db.py` | Creates tables and applies upgrades; `--demo` adds a demo account |
| `scripts/fetch_covers.py` | Fills in missing cover art for all items |
| `tests/conftest.py` | Test configuration with a temporary database and fixtures |
| `tests/test_security_and_text.py` | Hashing and text-utility unit tests |
| `tests/test_recommendation_engine.py` | Recommendation engine unit tests |
| `tests/test_app_flows.py` | End-to-end application flow tests |
| `tests/test_covers_and_ui.py` | Cover matching/endpoints and password show/hide tests |
| `tests/test_regressions.py` | Regression tests for the bugs fixed during code review, plus dashboard chart tests |
| `tests/test_discover.py` | Discover page, popular picks and genre browsing |
| `tests/test_metadata_clients.py` | Retried connections and friendly errors for unreachable providers |
| `tests/test_collection_integrity.py` | Duplicate collection names and memberships, including repeated and simultaneous requests |
| `tests/test_migrations.py` | Upgrading an old-schema database that contains duplicates |
| `tests/test_performance.py` | Per-page SQL budgets (no N+1), caching, background online suggestions, static caching, profiler |

## 3. Submission archive

`personal-interest-collections-platform.zip`, in the project root, contains all of the files listed above. It excludes `.git`, `.env` and other secrets, the SQLite database, virtual environments and caches. The archive itself is git-ignored.

## 4. Items requiring your input

* **TMDB credentials:** add your own key to `.env` to enable movie and TV lookup (see README).
* **Hosting and deployment:** to be decided (see `docs/PROJECT_DOCUMENTATION.md` §9).
* **Licence:** to be decided.
