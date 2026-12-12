"""A small load test you can run with only Python (no k6 needed).

1. Start the app (e.g. docker compose up).
2. In another terminal:   python loadtest/bench_redirects.py --url http://localhost:8000

It creates a few links, then follows them as fast as it can with many requests in
flight at once, and prints how many requests per second the app handled and how long
they took (p50 = half of requests were faster than this, p95 = 95% were faster...).

Numbers depend heavily on the machine. Always say what you measured on.
"""

import argparse
import asyncio
import random
import statistics
import time

import httpx


async def make_links(client: httpx.AsyncClient, count: int) -> list[str]:
    keys = []
    for n in range(count):
        response = await client.post(
            "/api/links", json={"target_url": f"https://example.com/bench/{n}"}
        )
        response.raise_for_status()
        keys.append(response.json()["key"])
    return keys


async def worker(client, keys, deadline, latencies, errors):
    while time.perf_counter() < deadline:
        start = time.perf_counter()
        try:
            response = await client.get(f"/{random.choice(keys)}")
            if response.status_code != 302:
                errors.append(response.status_code)
        except httpx.HTTPError as exc:
            errors.append(type(exc).__name__)
        latencies.append(time.perf_counter() - start)


def percentile(sorted_values: list[float], p: float) -> float:
    index = min(len(sorted_values) - 1, int(len(sorted_values) * p / 100))
    return sorted_values[index]


async def main(url: str, links: int, concurrency: int, seconds: float) -> None:
    limits = httpx.Limits(max_connections=concurrency)
    async with httpx.AsyncClient(base_url=url, limits=limits, timeout=10) as client:
        keys = await make_links(client, links)
        for key in keys:  # warm-up: fill the cache, like real traffic would
            await client.get(f"/{key}")

        latencies: list[float] = []
        errors: list = []
        deadline = time.perf_counter() + seconds
        await asyncio.gather(
            *(worker(client, keys, deadline, latencies, errors) for _ in range(concurrency))
        )

    latencies.sort()
    ms = [v * 1000 for v in latencies]
    print(f"Requests: {len(ms)} in {seconds:.0f}s  ->  {len(ms) / seconds:,.0f} requests/second")
    print(f"Errors:   {len(errors)}")
    print(
        f"Latency:  p50 {percentile(ms, 50):.1f} ms | p95 {percentile(ms, 95):.1f} ms | "
        f"p99 {percentile(ms, 99):.1f} ms | mean {statistics.fmean(ms):.1f} ms"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--links", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--seconds", type=float, default=20)
    args = parser.parse_args()
    asyncio.run(main(args.url, args.links, args.concurrency, args.seconds))
