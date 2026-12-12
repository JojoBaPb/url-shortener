<h1 align="center">🚀 URL Shortener</h1>

[![CI](https://github.com/JojoBaPb/url-shortener/actions/workflows/ci.yml/badge.svg)](https://github.com/JojoBaPb/url-shortener/actions/workflows/ci.yml)

A URL shortening service built with FastAPI, SQLAlchemy 2.0 and PostgreSQL (or SQLite for local
development). Every link comes with a private `secret_key` that lets its owner see stats or
permanently delete the link (right to be forgotten).

> Work in progress: this README is updated at each upgrade stage.

---

## 📦 Quick Start (Docker)

```bash
docker compose up --build
```

This starts PostgreSQL, Redis and the app, runs the database migrations, and serves the API on
http://localhost:8000. Interactive docs: http://localhost:8000/docs

## ⚙️ Manual Installation

```bash
python -m venv venv
# Windows:            venv\Scripts\activate
# Linux/macOS/Termux: source venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # optional: the defaults already work
alembic upgrade head          # create or update the database tables
uvicorn app.main:app --reload
```

## 🗄 Database Migrations

The database schema is managed with [Alembic](https://alembic.sqlalchemy.org/).

```bash
alembic upgrade head                                 # apply all migrations
alembic revision --autogenerate -m "describe change" # after changing app/models.py
alembic downgrade -1                                 # undo the last migration
```

Already running a database created by the old version of this app? Tell Alembic the table
already exists instead of creating it again: `alembic stamp 0001`.

## 🧪 Run the Tests

```bash
pytest                                      # quick run
pytest --cov=app --cov-report=term-missing  # also show which lines are untested
```

Tests use a temporary SQLite database, so no setup is needed. To run them against PostgreSQL,
set `DATABASE_URL` first. GitHub Actions runs the linter and the full test suite on both SQLite
and PostgreSQL for every push and pull request (see `.github/workflows/ci.yml`).

## 📡 API

| Method | Path | Who | What it does |
|---|---|---|---|
| POST | `/api/links` | anyone | Shorten a URL. Returns `short_url`, `key` and the private `secret_key` (shown only once). |
| GET | `/{key}` | anyone | Redirects (302) to the original URL and counts the click. 404 if unknown, 410 if disabled. |
| GET | `/api/links/{key}` | owner | Click count, status and creation time. |
| PATCH | `/api/links/{key}` | owner | Disable or re-enable the link: `{"is_active": false}`. |
| GET | `/api/links/{key}/clicks?days=30` | owner | Clicks per day (UTC), newest first. |
| GET | `/api/links/{key}/export` | owner | Everything stored about the link (GDPR right of access). |
| DELETE | `/api/links/{key}` | owner | Permanently delete the link, its history and its cached copies. |
| POST | `/create` | anyone | Deprecated alias of `POST /api/links`. |

"Owner" means the request carries the link's secret in a header: `X-Secret-Key: <secret_key>`.

Optional fields when creating a link: `"alias": "my-cv"` for a custom code (409 if taken) and
`"expires_in_days": 30` (the link then answers 410 Gone).

```bash
curl -X POST localhost:8000/api/links -H "Content-Type: application/json"      -d '{"target_url": "https://example.com/a/very/long/page"}'
curl localhost:8000/api/links/<key> -H "X-Secret-Key: <secret_key>"
```

### 🔐 How Secret Keys Are Protected

- Secrets are 32 random bytes, shown once and never stored. The database keeps only an
  HMAC-SHA256 fingerprint mixed with a server-side `SECRET_PEPPER`.
- Secrets travel in a header, never in the URL, so they don't end up in logs or browser history.
- Fingerprints are compared in constant time.

## 🔏 Privacy by Design

- We store the target URL, the short code, a fingerprint of the secret key, status, creation and
  expiry times, and click counts per day. **No IP addresses, browser details or cookies.**
- Deleting a link removes its row, its daily history (database `ON DELETE CASCADE`), its cached
  copy and its pending clicks in Redis.
- Expired links can be purged automatically. Run this daily (cron, a Kubernetes CronJob, ...):

  ```bash
  python -m app.maintenance purge-expired --grace-days 30
  # with Docker: docker compose exec app python -m app.maintenance purge-expired
  ```

## 🛡 Abuse Protection

- **Rate limits:** 30 new links and 120 management calls per minute per visitor by default
  (`CREATE_RATE_LIMIT_PER_MINUTE`, `MANAGE_RATE_LIMIT_PER_MINUTE`). Going over returns
  `429 Too Many Requests` with a `Retry-After` header. Counts are shared through Redis when
  it is available.
- **Behind a proxy?** Set `TRUST_PROXY_HEADERS=true` so each visitor is identified by
  `X-Forwarded-For`. Leave it off otherwise: anyone can fake that header.
- **Unsafe links are refused** (422 with the reason): `user@host` tricks such as
  `https://paypal.com@evil.example`, links back to this shortener, `localhost` and private
  network addresses, and anything in `BLOCKED_DOMAINS` (including subdomains).

## 📊 Monitoring

| Path | Purpose |
|---|---|
| `/health` | Liveness: the process is running. Used by the Docker `HEALTHCHECK`. |
| `/ready` | Readiness: database and Redis answer. Returns 503 with details when they don't. |
| `/metrics` | Prometheus metrics: requests, latency histograms, cache hits/misses, links created, clicks flushed. Set `METRICS_TOKEN` to require `Authorization: Bearer <token>`. |

Every response carries an `X-Request-ID` header, and every log line written while handling the
request includes the same ID. Set `LOG_JSON=true` (the Docker setup does) for one JSON object per
line:

```json
{"level": "INFO", "message": "GET /{short_key} -> 302", "request_id": "31d9...", "route": "/{short_key}", "status": 302, "duration_ms": 1.9}
```

## ⚡ How It Stays Fast

```
GET /abc123 ─► Redis has "link:abc123"? ── yes ─► 302 redirect   (no database query)
                       │ no
                       ▼
                 PostgreSQL lookup ─► save in Redis for next time ─► 302 redirect

Each click ─► +1 in Redis ─► every 5 s, one batched UPDATE per link in PostgreSQL
```

- Redis is optional. Without `REDIS_URL`, or if Redis goes down, the app reads and counts in
  the database instead. Slower, but nothing breaks.
- Unknown codes are remembered for a minute, so bots guessing random codes can't overload
  the database.
- Stats add clicks still waiting in Redis to the saved total, so the numbers are always exact.
- Every change to a link (disable, enable, delete) clears its cached copy immediately.

## 🛠 Tech Stack

FastAPI · SQLAlchemy 2.0 (async) · Alembic · Pydantic v2 · PostgreSQL 16 / SQLite · Redis 7 · Docker
