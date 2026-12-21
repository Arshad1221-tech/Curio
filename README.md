# Curio

Curio is a personal library for books, films, TV shows, songs and albums. Search for a title or enter it manually, then add a rating, tags and private notes. Group items into collections, share a read-only link or export a PDF. Shared views and PDFs leave out private notes, tags and reading or viewing status.

Curio automatically searches TMDB, Google Books and iTunes by genre. It ranks matches locally using your ratings, favourites and tags. It checks music genres, limits repeated artists and makes room for different media types. Book suggestions explain when a match comes from a Google Books subject search.

If the providers return no usable matches, Curio falls back to its 65-title catalogue and public collections. Choose **Show local picks only** on the Recommendations page to skip online discovery.

## Run locally

Use Python 3.14 to match the tested environment. Run the commands from the project root, alongside `requirements.txt`.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS or Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

**Install and start**

```sh
python -m pip install -r requirements.txt
python -m uvicorn app.main:app
```

Open [Curio](http://127.0.0.1:8000/) and register. The server creates the default SQLite database at `data/curio.db` on first startup. Check [server health](http://127.0.0.1:8000/health) or browse the [API documentation](http://127.0.0.1:8000/api/docs).

### Try the demo

For local use, run `python -m scripts.init_db --demo` and sign in as `demo` with password `CurioDemo123`. Skip this step on public deployments. To look up missing artwork later, run `python -m scripts.init_db --fetch-covers`.

### Configure optional services

The default SQLite setup works without API keys. To customise it, copy [`.env.example`](.env.example) to `.env` beside `requirements.txt`. Keep `.env` private.

| Setting | When to use it |
|---|---|
| `CURIO_SECRET_KEY` | Set a random key to keep sessions valid across restarts. Production requires one. |
| `CURIO_DATABASE_URL` | Supply a PostgreSQL connection URL to use a hosted database. |
| `TMDB_READ_ACCESS_TOKEN` or `TMDB_API_KEY` | Enable film and TV lookup. |
| `GOOGLE_BOOKS_API_KEY` | Use a personal quota for book searches. iTunes lookup needs no key. |
| `CURIO_AUTO_COVERS` and `CURIO_PDF_COVERS` | Set both to `false` to disable automatic cover lookup and PDF image downloads. |

Bootstrap, icons, web fonts and remote artwork need internet access. See the [configuration guide](docs/PROJECT_DOCUMENTATION.md#configuration) for all settings.

## Run the tests

```sh
python -m pytest -q
```

The 130 tests run against temporary SQLite databases with simulated provider responses. Run one group with a command such as `python -m pytest tests/unit -q`.

| Group | Cases | Coverage |
|---|---:|---|
| [Unit](tests/unit) | 29 | Scoring, validation, security, text helpers and provider parsing |
| [Integration](tests/integration) | 74 | Database, migrations, collections, discovery, exports and online recommendation logic |
| [Acceptance](tests/acceptance) | 16 | Account, library and sharing workflows through HTTP |
| [Non-functional](tests/non_functional) | 11 | Concurrency, privacy, query counts and caching |

Live provider checks are separate. See the [testing guide](docs/PROJECT_DOCUMENTATION.md#tests).

## Find the code

| Area | Location |
|---|---|
| App startup, middleware and security | [main.py](app/main.py), [core](app/core) |
| Page and API handlers | [routers](app/routers) |
| Persistence and validation | [database.py](app/database.py), [migrations.py](app/migrations.py), [models](app/models), [schemas](app/schemas) |
| Library, sharing, dashboards and PDF exports | [services](app/services) |
| Online lookups and recommendations | [clients](app/clients), [recommendations](app/recommendations), [local catalogue](app/data/catalogue.json) |
| Layouts, pages and browser assets | [Jinja templates](frontend/templates), [styles](frontend/static/css), [scripts](frontend/static/js), [images](frontend/static/img) |
| Database setup and demo data | [init_db.py](scripts/init_db.py) |

## Submission

Submit the project as a single ZIP and attach the report separately. The [packaging guide](docs/PROJECT_DOCUMENTATION.md#submission) explains how to reproduce the archive and which local files to exclude.
