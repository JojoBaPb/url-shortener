<h1 align="center">🚀 URL Shortener</h1>

[![CI](https://github.com/JojoBaPb/url-shortener/actions/workflows/ci.yml/badge.svg)](https://github.com/JojoBaPb/url-shortener/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.14-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A fast, privacy-friendly URL shortener: FastAPI + PostgreSQL, with an optional Redis layer that
serves most redirects without touching the database. Every link comes with a private secret
that lets only its owner see stats, switch the link off, export its data or delete it for good.

---

## ✨ Key Features

- 🏁 **Correctness under concurrency** – atomic click counting (a test proves the old code turned 25
  simultaneous clicks into 1) and race-free key generation using the database's unique index.
- 🔐 **Security** – secrets stored only as HMAC-SHA256 fingerprints, sent in a header (never in URLs),
  compared in constant time; rate limiting; refusal of phishing-style and internal URLs.
- ⚡ **Performance** – Redis cache-aside with negative caching, and batched click counting with a
  crash-safe flush.
- 📊 **Operations** – Alembic migrations (tested for drift), Docker Compose, CI on SQLite and real
  PostgreSQL + Redis, request IDs, JSON logs, health/readiness checks, Prometheus metrics.
- 🔏 **Privacy** – no IPs or cookies stored, data export, deletion that reaches every copy, purge job.

## 📦 Quick Start (Docker)

```bash
docker compose up --build
```

Starts PostgreSQL, Redis and the app, runs the migrations, and serves the API on
http://localhost:8000. Interactive docs: http://localhost:8000/docs

```bash
curl -X POST localhost:8000/api/links -H "Content-Type: application/json" \
     -d '{"target_url": "https://example.com/a/very/long/page", "alias": "demo"}'
curl -i localhost:8000/demo                                  # 302 to the long URL
curl localhost:8000/api/links/demo -H "X-Secret-Key: <secret_key from the first reply>"
```

## ⚙️ Manual Installation

```bash
python -m venv venv
# Windows:            venv\Scripts\activate
# Linux/macOS/Termux: source venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # optional: the defaults use a local SQLite file, no Redis
alembic upgrade head
uvicorn app.main:app --reload
```

## 📡 API

| Method | Path | Who | What it does |
|---|---|---|---|
| POST | `/api/links` | anyone | Shorten a URL. Optional `alias` and `expires_in_days`. Returns `short_url`, `key` and the private `secret_key` (shown only once). |
| GET | `/{key}` | anyone | 302 redirect and count the click. 404 unknown, 410 disabled or expired. |
| GET | `/api/links/{key}` | owner | Clicks, status, creation and expiry time. |
| PATCH | `/api/links/{key}` | owner | `{"is_active": false}` to switch the link off (or back on). |
| GET | `/api/links/{key}/clicks?days=30` | owner | Clicks per day (UTC), newest first. |
| GET | `/api/links/{key}/export` | owner | Everything stored about the link (GDPR right of access). |
| DELETE | `/api/links/{key}` | owner | Delete the link, its history and every cached copy. |
| POST | `/create` | anyone | Deprecated alias of `POST /api/links`. |
| GET | `/health`, `/ready`, `/metrics` | ops | Liveness, readiness (database + Redis), Prometheus metrics. |

"Owner" means the request carries the header `X-Secret-Key: <secret_key>`. Errors: 401 missing
secret, 403 wrong secret, 409 alias taken, 422 invalid or unsafe URL, 429 rate limited.

## 🔧 Configuration

All settings are environment variables (or a `.env` file); see `.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./shortener.db` | e.g. `postgresql+asyncpg://user:pass@host:5432/db` |
| `BASE_URL` | `http://localhost:8000` | Public address, used to build `short_url` |
| `SECRET_PEPPER` | `dev-only-change-me` | Server secret for key fingerprints. **Set it in production and never change it.** |
| `REDIS_URL` | empty (no Redis) | e.g. `redis://localhost:6379/0` |
| `CACHE_TTL_SECONDS` | `3600` | How long a link stays cached |
| `NEGATIVE_CACHE_TTL_SECONDS` | `60` | How long an unknown code is remembered |
| `CLICK_FLUSH_INTERVAL_SECONDS` | `5` | How often buffered clicks are saved |
| `CREATE_RATE_LIMIT_PER_MINUTE` | `30` | New links per visitor per minute (0 = off) |
| `MANAGE_RATE_LIMIT_PER_MINUTE` | `120` | Owner requests per visitor per minute (0 = off) |
| `TRUST_PROXY_HEADERS` | `false` | Use `X-Forwarded-For`; only behind a real reverse proxy |
| `BLOCKED_DOMAINS` | `[]` | JSON list; subdomains are blocked too |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `false` | One line per request; JSON for log tools |
| `METRICS_TOKEN` | empty | If set, `/metrics` needs `Authorization: Bearer <token>` |
| `SQL_ECHO` | `false` | Print every SQL statement (debugging) |

## 🔄 How It Works

See [docs/architecture.md](docs/architecture.md) for diagrams, and [docs/adr/](docs/adr/) for
why each main decision was made.

```
GET /abc1234 ─► Redis has it? ── yes ─► 302 redirect   (no database query)
                     │ no
                     ▼
               PostgreSQL ─► cache it ─► 302 redirect

Each click ─► +1 in Redis ─► every 5 s, one batched UPDATE per link in PostgreSQL
```

## ⚡ Performance

Measured with `loadtest/bench_redirects.py` (20 concurrent clients, 8 seconds, warm cache) on
one Windows laptop: Intel 32-thread CPU, one uvicorn worker, **SQLite**, Redis replaced by an
in-memory fake. Only the comparison between the two rows is meaningful:

| Setup | Requests/s | p50 | p95 | Errors |
|---|---|---|---|---|
| Database only (every click is a write) | 60 | 105 ms | 1,663 ms | 4 ("database is locked") |
| With the Redis path (cache + batched clicks) | 181 | 83 ms | 293 ms | 0 |

Measured with `python loadtest/bench_redirects.py --url http://localhost:8000` (50 concurrent clients, 20s, warm cache, 0 errors) against `docker compose up` in WSL/Linux (not a production cloud baseline):

| Setup | Requests/s | p50 | p95 | p99 |
|---|---|---|---|---|
| Docker Compose, PostgreSQL 16 + Redis 7, 1 worker | 136 | 252.1 ms | 1,140.2 ms | 1,659.3 ms |

## 🔏 Privacy by Design

- Stored: target URL, short code, secret fingerprint, status, creation and expiry times, click
  counts per day. **Not stored: IP addresses, browser details, cookies.**
- Deleting a link removes its row, its daily history (`ON DELETE CASCADE`), its cached copy and
  its pending clicks.
- Purge long-expired links daily (cron, Kubernetes CronJob...):
  `python -m app.maintenance purge-expired --grace-days 30`

## 🛡 Abuse Protection

- Rate limits per visitor, shared across app instances through Redis; `429` + `Retry-After`.
- Refused targets (422 with the reason): `user@host` tricks such as
  `https://paypal.com@evil.example`, links back to this shortener, `localhost` and private
  network addresses, and `BLOCKED_DOMAINS`.

## 🧑‍💻 Development

```bash
pytest                                      # 138 tests; API tests run with and without Redis
pytest --cov=app --cov-report=term-missing  # coverage
ruff check . && ruff format --check .       # lint and formatting
alembic revision --autogenerate -m "..."    # after changing app/models.py
```

Tests use a temporary SQLite database and an in-memory Redis by default. Set `DATABASE_URL` and
`TEST_REDIS_URL` to run them against real servers, as CI does on every push.

Already running a database created by the very first version of this app? Run
`alembic stamp 0001`, then `alembic upgrade head`.

## 📜 Project History

This started as a small FastAPI service and was upgraded in eleven reviewed steps: structure,
tests, Docker and migrations, CI, concurrency fixes, secret-key security, caching, abuse
protection, observability, features, and documentation. `git log` tells the story one commit
at a time.

## 📄 License

MIT
