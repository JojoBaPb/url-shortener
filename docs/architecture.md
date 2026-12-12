# Architecture

## The pieces

```mermaid
flowchart LR
    U[Visitor / API client] -->|HTTP| A[FastAPI app<br/>uvicorn]
    A -->|1. look up code<br/>2. count click| R[(Redis<br/>cache + click buffer)]
    A -->|on cache miss,<br/>create, manage| P[(PostgreSQL<br/>urls, link_daily_clicks)]
    F[Background flusher<br/>every 5 s] -->|RENAME buffer, read| R
    F -->|batched UPDATE + upsert| P
    M[Prometheus] -->|scrape /metrics| A
    C[cron: purge-expired] --> P
```

Redis is optional. Without it, every arrow to Redis goes to PostgreSQL instead.

## Following a short link (`GET /{code}`)

```mermaid
sequenceDiagram
    participant V as Visitor
    participant A as App
    participant R as Redis
    participant P as PostgreSQL
    V->>A: GET /abc1234
    A->>A: code looks valid? (else 404, no lookups)
    A->>R: GET link:abc1234
    alt cache hit
        R-->>A: {id, target_url, is_active, expires_at}
    else cache miss
        A->>P: SELECT ... WHERE key = 'abc1234'
        P-->>A: row (or nothing -> cache "missing" 60 s, 404)
        A->>R: SET link:abc1234 (TTL 1 h)
    end
    A->>A: disabled or expired? -> 410
    A->>R: HINCRBY clicks:pending "<id>:<today>" 1
    A-->>V: 302 Location: target_url
```

On a cache hit the database is not touched at all.

## Data model

| Table | Columns | Notes |
|---|---|---|
| `urls` | `id`, `key` (unique), `secret_hash`, `target_url`, `is_active`, `clicks`, `created_at`, `expires_at` | `secret_hash` is HMAC-SHA256 of the owner's secret; the secret itself is never stored |
| `link_daily_clicks` | `link_id` → `urls.id` (ON DELETE CASCADE), `day`, `clicks` | primary key (`link_id`, `day`) |

## Code layout

| File | Job |
|---|---|
| `app/main.py` | builds the app, middleware, startup/shutdown (Redis, flusher) |
| `app/routes.py` | HTTP endpoints; no SQL in here |
| `app/crud.py` | all database reads and writes |
| `app/cache.py` | Redis cache and click buffer, with fall-back when Redis is down |
| `app/clicks.py` | moves buffered clicks into the database |
| `app/security.py` | secret creation, fingerprinting, constant-time comparison |
| `app/rate_limit.py` | per-visitor request limits |
| `app/url_safety.py` | refuses dangerous target URLs |
| `app/observability.py` | request IDs, logs, `/health`, `/ready`, `/metrics` |
| `app/maintenance.py` | command-line housekeeping (`purge-expired`) |
| `migrations/` | Alembic migrations, one per schema change |

## Decisions

The reasons behind the main choices are written down as short decision records in
[`docs/adr/`](adr/).
