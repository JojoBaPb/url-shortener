# 1. Redis cache in front of PostgreSQL, and optional

Status: accepted

## Context

A URL shortener is read-heavy: one link is created, then followed many times. Every redirect
used to read the row from PostgreSQL and write the click back, so the database did work on
every single visit.

## Decision

Cache-aside with Redis: look the code up in Redis first; on a miss, read PostgreSQL and store
the answer with a one-hour TTL. Remember unknown codes for 60 seconds ("negative caching") so
bots guessing codes can't keep hitting the database. Clear the cached entry whenever a link is
disabled, enabled or deleted.

Redis stays optional. If `REDIS_URL` is unset or Redis fails at runtime, the app logs a
warning and uses the database directly.

## Consequences

- A cache hit serves a redirect with zero database queries.
- Changes made outside the API (by hand in SQL) can be stale for up to the TTL.
- Every API test runs twice, with and without Redis, so both paths stay correct.
- Measured on one laptop with SQLite: redirects went from 60 to 181 requests/second and from
  4 errors to 0 when the Redis path was enabled (see the README for details).
