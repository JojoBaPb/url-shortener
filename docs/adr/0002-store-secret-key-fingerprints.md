# 2. Store fingerprints of secret keys, not the keys

Status: accepted

## Context

The first version stored each link's secret key in plain text and put it in the URL
(`/stats/{secret}`, `/admin/{secret}`). Anyone with a copy of the database, or of a server
or proxy log, could manage every link.

## Decision

- Secrets are 32 random bytes (`secrets.token_urlsafe(32)`), shown once at creation.
- The database stores `HMAC-SHA256(SECRET_PEPPER, secret)`. The pepper lives in the
  environment, not the database.
- Secrets travel in the `X-Secret-Key` header, never in a URL.
- Comparisons use `hmac.compare_digest` (constant time).

We chose a fast keyed hash instead of bcrypt/argon2 because these secrets are random and
long. Slow hashes protect short, human-chosen passwords from guessing; 256 random bits can't
be guessed at any speed, and a fast hash keeps every request quick.

## Consequences

- A leaked database alone is useless for managing links.
- Lost secrets can't be recovered, only replaced (a future "rotate secret" endpoint).
- `SECRET_PEPPER` must never change, or every existing secret stops working.
- Migration 0003 fingerprinted existing secrets, so owners kept their keys.
