# 3. Count clicks in Redis and save them in batches

Status: accepted

## Context

Counting a click with `clicks = clicks + 1` in Python lost updates: 25 simultaneous clicks
were saved as 1 (proved by a test). An atomic SQL `UPDATE ... SET clicks = clicks + 1` fixed
correctness, but still meant one database write per visit, and on SQLite those writes
queue behind a single lock ("database is locked" under load).

## Decision

`HINCRBY clicks:pending "<link id>:<day>" 1` per click (atomic in Redis). A background task
flushes every `CLICK_FLUSH_INTERVAL_SECONDS`:

1. take a lock (`SET NX EX`) so only one app instance flushes;
2. `RENAME` the live buffer to a private name (atomic: new clicks go to a fresh buffer);
3. add each count to `urls.clicks` and upsert `link_daily_clicks` in one transaction;
4. delete the private buffer only after the commit; leftovers from a crash are picked up
   by the next flush.

Stats add clicks still waiting in Redis to the saved total, so users always see exact numbers.

## Consequences

- One database write per link per flush instead of one per click.
- Delivery is at-least-once: a crash between steps 3 and 4 can count a batch twice. We accept
  that over losing clicks. Exactly-once would need a batch ID stored in the same transaction.
- If Redis is lost entirely, up to one flush interval of clicks is lost.
