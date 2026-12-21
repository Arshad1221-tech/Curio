# Curio

Curio is a FastAPI application for tracking books, films, TV shows, songs and albums. Users can organise items into collections, rate them, discover related works, share a public link and export a PDF.

## Run locally

Extract the ZIP and open the Curio folder. Run these commands from the directory containing `requirements.txt`. Python 3.14 was used for verification.

```sh
python -m venv .venv
```

Activate with `.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS and Linux. Then run

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python -m uvicorn app.main:app
```

Open [Curio](http://127.0.0.1:8000/) and register. The [health check](http://127.0.0.1:8000/health) and [interactive API documentation](http://127.0.0.1:8000/api/docs) are available from the same server. Curio creates the SQLite database at `data/curio.db` on first startup. To use PostgreSQL, set `CURIO_DATABASE_URL` before starting the app. Back up existing databases before applying schema changes.

For a local demo, run `python -m scripts.init_db --demo` and sign in as `demo` with password `CurioDemo123`. Keep that account off public deployments. Use `python -m scripts.init_db --fetch-covers` to look up missing artwork. To disable automatic cover downloads, set `CURIO_AUTO_COVERS=false` and `CURIO_PDF_COVERS=false` before seeding. The browser still needs internet access for Bootstrap, icons, web fonts and external artwork.

## Submission

The source archive contains one `Curio/` directory. Keep its subdirectories intact when extracting it. Submit the final report separately.

To recreate the ZIP from a Git checkout, commit the intended source changes and run this from the project root.

```sh
git archive --format=zip --prefix=Curio/ --output=Curio.zip HEAD
```

Check that the archive includes `.env.example`, `requirements.txt`, the README, the guide, application sources, static assets, tests and the setup script. Keep `.env`, databases, caches, virtual environments, Git history and report drafts out of the ZIP.

## Project structure

| Path | Responsibility |
|---|---|
| `app/main.py`, `app/core/` | Application startup, settings, authentication, sessions, request handling and template helpers |
| `app/routers/` | FastAPI routes grouped by feature, including page and JSON endpoints |
| `app/database.py`, `app/migrations.py` | Connections, sessions and schema upgrades |
| `app/models/`, `app/schemas/` | SQLAlchemy relationships and Pydantic validation |
| `app/clients/` | TMDB, Google Books, iTunes and Open Library clients |
| `app/services/` | Accounts, items, collections, sharing, statistics, metadata, cover lookup and PDF generation |
| `app/recommendations/` | Candidate selection, feature extraction, scoring, explanations and caching |
| `app/data/`, `app/assets/fonts/` | Offline catalogue, Fraunces fonts and their licence |
| `frontend/templates/` | 25 Jinja templates with shared layouts, partials and pages grouped by feature |
| `frontend/static/` | Stylesheets, browser scripts and PNG images |
| `scripts/init_db.py` | Database setup, sample records and optional cover lookup |
| `tests/` | Test groups, shared fixtures in `conftest.py` and reusable helpers in `helpers.py` |

## Tests

Run `python -m pytest -q -W error` to run all 130 cases with warnings treated as errors. Use `-v` to see individual names. Tests use temporary SQLite databases, disable automatic downloads and simulate provider responses.

| Command | Cases | Scope |
|---|---:|---|
| `python -m pytest tests/unit` | 29 | Individual functions, validators, recommendation scoring and provider parsing |
| `python -m pytest tests/integration` | 74 | Interactions between routes, services, storage, migrations, exports and provider clients |
| `python -m pytest tests/acceptance` | 16 | Complete user workflows through FastAPI's HTTP test client |
| `python -m pytest tests/non_functional` | 11 | Privacy, concurrent updates, query counts, caching and performance |

### Live provider checks

With the optional credentials configured, use a disposable account and rate a film, TV show, book, song and album. Give each a genre. Open the Recommendations page and select each media type. In the same session, inspect `/api/recommendations?type=movie` and repeat for `tv`, `book`, `song` and `album`. Successful online matches have `online_used` set to true, an empty `online_errors` list and `origin` set to `online`. Save a suggestion and verify that it appears in the wishlist and disappears from subsequent suggestions. Use `/api/recommendations?online=0` to check local picks.

Browser interaction and PostgreSQL compatibility require separate checks.

## Configuration

Curio reads environment variables and an optional local `.env` file beside `requirements.txt`. No credentials are needed for the local catalogue or manual item entry. Keep real keys and connection strings out of the submission.

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `CURIO_SECRET_KEY` | Recommended | random per start-up | Signs session cookies. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. If empty, everyone is logged out whenever the server restarts. |
| `CURIO_DATABASE_URL` | No | `sqlite:///<project>/data/curio.db` | SQLAlchemy database URL. For Neon/PostgreSQL paste the `postgresql://…?sslmode=require` connection string as given. Curio uses the psycopg driver automatically |
| `CURIO_ENV` | No | `development` | `production` refuses to start without `CURIO_SECRET_KEY`, turns Secure cookies on by default and ignores `CURIO_DEBUG` |
| `CURIO_DEBUG` | No | `false` | FastAPI debug mode (development only) |
| `CURIO_SESSION_MAX_AGE` | No | `1209600` (14 days) | Session lifetime in seconds |
| `CURIO_SECURE_COOKIES` | No | `false` (`true` in production) | Marks cookies Secure. Use `true` whenever Curio is served over HTTPS |
| `CURIO_HTTP_TIMEOUT` | No | `8` | Timeout (seconds) for external API calls |
| `TMDB_READ_ACCESS_TOKEN` | For movie/TV lookup | – | TMDB v4 read access token (preferred) |
| `TMDB_API_KEY` | For movie/TV lookup | – | TMDB v3 API key (alternative to the token) |
| `GOOGLE_BOOKS_API_KEY` | No | – | Google Books also supports keyless lookup |
| `ITUNES_COUNTRY` | No | `US` | Two-letter iTunes store country |
| `CURIO_AUTO_COVERS` | No | `true` | Find cover art automatically for items and recommendations that have none |
| `CURIO_PDF_COVERS` | No | `true` | Put cover thumbnails in PDF exports (downloaded from the providers' image servers only). Setting this to `false` uses drawn artwork tiles |
| `CURIO_PROFILE` | No | `false` | Log every request with its time and SQL statements, and add a `Server-Timing` header |
| `CURIO_SLOW_REQUEST_MS` | No | `1000` | Requests slower than this are always logged as warnings |
| `CURIO_SLOW_QUERY_MS` | No | `300` | SQL statements slower than this are always logged as warnings (the SQL text only, never the values) |

## JSON API

Every page is server-rendered, but the main data is also available as JSON for the signed-in user. The full list is in `/api/docs`.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/me` | Current user profile |
| GET | `/api/items` | List or search items (`q`, `type`, `tag`, `genre`, `status`, `rating`, `favourites`, `sort`, `page`) |
| GET | `/api/items/{item_id}` | One item |
| POST | `/api/items/{item_id}/favourite` | Toggle favourite (requires the `X-CSRF-Token` header) |
| GET | `/api/collections` | List collections |
| GET | `/api/metadata/sources` | Which metadata providers are configured |
| GET | `/api/metadata/search?type=&q=` | Search TMDB / Google Books / iTunes |
| GET | `/api/metadata/details?type=&source=&id=` | Full details for one result |
| GET | `/api/recommendations` | Ranked recommendations (`type`, `online`, `limit`) |
| GET | `/recommendations/results` | The results part of the Recommendations page as HTML (`type`, `online`), fetched in the background |
| GET | `/api/stats` | Dashboard statistics |
| GET | `/api/metadata/cover` | Look up artwork by type and title |
| POST | `/api/items/{item_id}/cover` | Save a matching cover (requires a CSRF token) |

## Data model

SQLite uses `PRAGMA foreign_keys=ON`. PostgreSQL uses the same SQLAlchemy models. The application creates missing tables and checks for upgrades on each startup.

**`users`**

| Column | Type | Notes |
|--------|------|-------|
| id | INTEGER PK | |
| username | VARCHAR(30) | unique, indexed. Case-insensitive uniqueness enforced in the service |
| email | VARCHAR(255) | unique, indexed, stored lower-case |
| password_hash | VARCHAR(255) | `pbkdf2_sha256$iterations$salt$hash` |
| display_name | VARCHAR(80) | optional |
| bio | TEXT | optional |
| created_at, updated_at | DATETIME | UTC |

**`items`**

| Column | Type | Notes |
|--------|------|-------|
| id | INTEGER PK | |
| user_id | FK → users.id | `ON DELETE CASCADE`, indexed |
| media_type | VARCHAR(20) | book, movie, tv, song, album, other. Composite index with user_id |
| title | VARCHAR(255) | required |
| creator | VARCHAR(255) | author, director, show creator or artist |
| release_year | INTEGER | 1000–2100 |
| description | TEXT | |
| genres | VARCHAR(500) | comma-separated canonical genres (e.g. `Science Fiction,Drama`) |
| keywords | VARCHAR(1000) | comma-separated keywords (from TMDB plus extracted terms) |
| image_url | VARCHAR(1000) | cover or poster URL |
| external_source | VARCHAR(30) | manual, tmdb, google_books, itunes, catalogue, community |
| external_id / external_url | VARCHAR | provider id and link |
| rating | INTEGER | nullable, `CHECK rating BETWEEN 1 AND 5` |
| is_favourite | BOOLEAN | |
| status | VARCHAR(20) | wishlist, in_progress, completed |
| notes | TEXT | private personal notes |
| created_at, updated_at | DATETIME | |

**`tags`** stores `id`, `user_id` (FK → users, cascade) and `name` (VARCHAR(40), lower-case), with a unique constraint on (`user_id`, `name`). Tags are private to each user.

**`collections`** stores `id`, `user_id` (FK → users, cascade), `name` (VARCHAR(100)), `name_key` (VARCHAR(300), normalised with NFKC, case folding and collapsed spaces, set automatically), `description`, `share_token` (VARCHAR(64), unique, nullable, present when shared), `shared_at`, `created_at` and `updated_at`. The unique index `uq_collections_user_name_key` on (`user_id`, `name_key`) means a user can't have two collections whose names differ only by case or spacing. Different users may share a name.

**Association tables**

* **`item_tags`** (`item_id` FK, `tag_id` FK, composite PK, cascading deletes) links items to tags.
* **`collection_items`** (`collection_id` FK, `item_id` FK, `added_at`, composite PK, cascading deletes) links collections to items. The composite primary key means an item can appear only once in a collection, while it can belong to any number of collections. Rows are added with `INSERT … ON CONFLICT DO NOTHING`, so repeated or simultaneous requests are harmless. The index `ix_collection_items_item_id` serves "which collections hold this item", and `ix_item_tags_tag_id` serves the tag lookups.

The upgrade steps in `app/migrations.py` add missing indexes and name keys. They preserve collections with duplicate names by adding a numeric suffix and remove repeated membership rows. Running the upgrade again leaves the schema unchanged.

## Recommendations

Curio uses a **content-based recommender** in `app/recommendations/`, written in plain Python without external machine-learning libraries or paid AI APIs.

### Candidate pool

| Source | Description |
|--------|-------------|
| Online | Curio automatically queries TMDB for movies and TV, Google Books for books and iTunes for music. It searches up to two preferred genres for each of up to three media types. Filtering by type restricts the search to that type. |
| Local catalogue | The 65 titles in `app/data/catalogue.json` supply fallback matches and starter picks. |
| Community | The fallback pool also includes items from other users’ publicly shared collections. The query excludes tags, notes, statuses, ratings and favourite flags. |

The dashboard, Discover and Recommendations pages show local picks immediately while the browser requests personalised online matches in the background. Genre searches send the media type and genre to the provider. Personal tags and ratings stay on the server.

Each genre search supplies up to 20 candidates. Curio checks up to 100 iTunes results for a matching genre and media type, skips singles in album searches and keeps up to two results per artist per search. Before scoring, it removes duplicate titles and works already in the library, including common remaster variants.

If any online matches qualify, the personalised list uses those matches alone. If providers fail, lack credentials or return no usable results, Curio scores the local pool instead. The Discover starter row always uses the local catalogue.

Use `/recommendations?online=0` for local recommendations or `/recommendations?wait=1` to load online results without JavaScript. The JSON endpoint `/api/recommendations` also defaults to online search and accepts `online=0`. The `online_used` field indicates whether the results came from providers. `online_errors` lists provider failures, including partial failures.

### Feature extraction

Each item becomes a sparse vector of weighted features.

| Feature | Example | Weight |
|---------|---------|--------|
| `genre:<name>` | `genre:science fiction` | 1.00 |
| Google Books subject match | `genre:fantasy` | 0.50 |
| `tag:<name>` | `tag:rewatch` | 0.80 |
| `creator:<name>` | `creator:christopher nolan` | 0.70 |
| `keyword:<term>` | `keyword:space` | 0.45 |
| `type:<media type>` | `type:movie` | 0.25 |

Genres are **canonicalised** so that different providers' labels match. For example, "Sci-Fi" becomes "science fiction", TMDB's "Sci-Fi & Fantasy" becomes "science fiction" and "fantasy", and Google Books' "Fiction / Science Fiction / General" becomes "fiction" and "science fiction". Keywords come from TMDB keyword lists and from a simple frequency-based extractor (stop words removed) applied to titles and descriptions.

If Google Books lists only broad categories such as Fiction or supplies none, Curio gives the search subject half the usual genre weight. Saving a suggestion preserves the provider's categories.

### User profile

The profile `P` is the weighted sum of the vectors of the user's items.

```
P = Σ_items  w(item) · v(item)

w(item) = 1.0                  if unrated
        = (rating − 2.5) × 0.8 if rated   → 1★ −1.2, 2★ −0.4, 3★ +0.4, 4★ +1.2, 5★ +2.0
        + 1.5                  if the item is a favourite
```

Low ratings produce **negative** weights, so traits of disliked items push similar candidates down.

### IDF weighting and scoring

Features that occur on nearly every item (for example "Drama") carry little information, so each feature `f` is scaled by its inverse document frequency over the library and the candidate pool.

```
idf(f) = ln((1 + N) / (1 + df(f))) + 1
```

Each candidate `c` is scored with **cosine similarity** in the IDF-weighted space.

```
score(c) = Σ_f (P_f·idf_f)(c_f·idf_f) / ( ‖P·idf‖ · ‖c·idf‖ )
```

A candidate needs a positive score and at least one matching genre, tag, creator or keyword. Curio ranks candidates by score. In mixed lists, it initially reserves at most half the slots per media type, rounded up, then fills any gaps with the highest remaining scores. The strongest suggestion shows 95% and the others are scaled against it.

### Explanations

The features that contributed most to a candidate's score produce explanations like these.

* *Matches your taste for Science Fiction and Drama*
* *Found in Google Books’ Fantasy results*
* *More from Denis Villeneuve*
* *Similar to things you tagged “rewatch”*
* *Shares themes like “space” and “astronaut”*

The recommendations page also shows the user's **taste profile** with their strongest positive genres, creators and tags.

### Starter picks and caching

If the ranking is empty and the user has fewer than three items, Curio offers starter titles from the catalogue. Each item can store 20 keywords. The scorer uses the first 15. Library and shared collection changes invalidate related cached rankings after a successful commit. The caches are local to each server process.

## Access controls and limitations

- Passwords use salted PBKDF2-HMAC-SHA256. Curio throttles failed logins and checks signed sessions against the current password hash. Changing a password signs out other sessions.
- Forms and state-changing API requests require a CSRF token. Private queries use the signed-in user's ID. Public sharing uses revocable tokens and omits private notes, tags and statuses from the page and PDF.
- Curio sends the Google Books key in a request header. It disables HTTPX request logging at INFO because TMDB v3 URLs can include an API key.
- PDF cover retrieval checks each redirect against allowed HTTPS image hosts, caps image size and falls back to a drawn tile on failure. The browser loads remote cover images directly.
- Dashboard query counts and recommendation cache invalidation have regression tests. Set `CURIO_PROFILE=true` to log timings and inspect the `Server-Timing` response header.
- Login throttling and caches are in memory. Restarting the server resets them. PDF text uses Helvetica and Fraunces and may lack glyphs for some scripts.
