# 4. Fixed-window rate limiting per visitor

Status: accepted

## Context

Anyone could create unlimited links (spam, filling the database) or hammer the management
endpoints.

## Decision

Count requests per visitor (IP address) per 60-second window: `INCR` + `EXPIRE` in one Redis
pipeline, or an in-memory counter without Redis. Creating links is limited to 30/minute and
management to 120/minute by default; over the limit returns `429` with `Retry-After`.
`X-Forwarded-For` is trusted only when `TRUST_PROXY_HEADERS=true`.

## Alternatives considered

- Sliding window or token bucket: smoother (no burst at a window edge) but more Redis work
  and more code. Not needed at this scale.
- Limiting redirects: not done. They are the product, and negative caching already protects
  the database from code-guessing.

## Consequences

- A visitor can make up to twice the limit across a window boundary (end of one, start of the
  next). Acceptable for abuse protection.
- Visitors sharing one IP (an office, a mobile carrier) share one limit.
- Without Redis, each app instance counts separately.
