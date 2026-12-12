"""Housekeeping commands, run from the command line (or a scheduled job).

    python -m app.maintenance purge-expired --grace-days 30

Deletes links that expired more than 30 days ago, with their history, cache entries
and pending clicks. Keeping data you no longer need is a privacy risk (GDPR calls this
"storage limitation"), so schedule it, e.g. once a day with cron.
"""

import argparse
import asyncio

from app import crud
from app.cache import cache, connect_redis
from app.database import SessionLocal, engine


async def purge_expired(grace_days: int) -> int:
    async with SessionLocal() as db:
        removed = await crud.purge_expired(db, grace_days)
    for link_id, key in removed:
        await cache.forget(key)
        await cache.drop_pending_clicks(link_id)
    return len(removed)


async def _main(args: argparse.Namespace) -> None:
    cache.client = connect_redis()
    try:
        if args.command == "purge-expired":
            count = await purge_expired(args.grace_days)
            print(f"Deleted {count} link(s) that expired more than {args.grace_days} days ago.")
    finally:
        if cache.client is not None:
            await cache.client.aclose()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.maintenance")
    commands = parser.add_subparsers(dest="command", required=True)
    purge = commands.add_parser("purge-expired", help="delete long-expired links")
    purge.add_argument("--grace-days", type=int, default=30)
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
