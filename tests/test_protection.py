"""Rate limiting and URL safety. Uses `client`, so each test runs with and without Redis."""

import pytest

from app.config import settings
from app.rate_limit import limiter

NEW = {"target_url": "https://example.com"}
WINDOW_START = 60 * 16_667  # some moment exactly at the start of a one-minute window


@pytest.fixture
def frozen_clock():
    """Stop time in the middle of a window, so a test can't cross into the next minute."""
    real = limiter.clock
    limiter.clock = lambda: WINDOW_START + 20  # 20 seconds into a window
    yield
    limiter.clock = real


@pytest.fixture
def limit_of_3(monkeypatch, frozen_clock):
    monkeypatch.setattr(settings, "create_rate_limit_per_minute", 3)


async def test_fourth_create_in_a_minute_is_refused(client, limit_of_3):
    for _ in range(3):
        assert (await client.post("/api/links", json=NEW)).status_code == 201

    refused = await client.post("/api/links", json=NEW)

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "40"  # 60 - 20 seconds already gone


async def test_the_old_create_endpoint_shares_the_limit(client, limit_of_3):
    for _ in range(3):
        await client.post("/api/links", json=NEW)
    assert (await client.post("/create", json=NEW)).status_code == 429


async def test_limit_resets_in_the_next_minute(client, limit_of_3):
    for _ in range(4):
        await client.post("/api/links", json=NEW)

    limiter.clock = lambda: WINDOW_START + 20 + 60  # one minute later

    assert (await client.post("/api/links", json=NEW)).status_code == 201


async def test_forwarded_for_is_ignored_unless_trusted(client, limit_of_3):
    for n in range(3):
        await client.post("/api/links", json=NEW, headers={"X-Forwarded-For": f"10.0.0.{n}"})
    # Changing the header doesn't help: we don't trust it, so it's still the same visitor.
    response = await client.post("/api/links", json=NEW, headers={"X-Forwarded-For": "10.0.0.9"})
    assert response.status_code == 429


async def test_behind_a_trusted_proxy_each_visitor_has_their_own_limit(
    client, limit_of_3, monkeypatch
):
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    for _ in range(3):
        await client.post("/api/links", json=NEW, headers={"X-Forwarded-For": "203.0.113.1"})

    other_visitor = {"X-Forwarded-For": "203.0.113.2"}
    assert (await client.post("/api/links", json=NEW, headers=other_visitor)).status_code == 201


async def test_zero_means_unlimited(client, monkeypatch, frozen_clock):
    monkeypatch.setattr(settings, "create_rate_limit_per_minute", 0)
    for _ in range(40):
        assert (await client.post("/api/links", json=NEW)).status_code == 201


@pytest.mark.parametrize(
    "url",
    [
        "https://paypal.com@evil.example/login",  # looks like paypal, goes to evil.example
        "https://user:pass@example.com/",
        "http://localhost:8000/abc",  # our own address (and local)
        "http://127.0.0.1/",
        "http://192.168.1.1/admin",  # someone's home router
        "http://[::1]/",
    ],
)
async def test_unsafe_urls_are_refused(client, url):
    response = await client.post("/api/links", json={"target_url": url})
    assert response.status_code == 422


async def test_blocked_domains_and_their_subdomains_are_refused(client, monkeypatch):
    monkeypatch.setattr(settings, "blocked_domains", ["spam.example"])

    for url in ["https://spam.example/x", "https://www.spam.example/y"]:
        assert (await client.post("/api/links", json={"target_url": url})).status_code == 422
    # A similar-looking but different domain is fine.
    ok = await client.post("/api/links", json={"target_url": "https://notspam.example/"})
    assert ok.status_code == 201


async def test_the_reason_is_explained(client):
    response = await client.post("/api/links", json={"target_url": "https://a@b.example"})
    assert "username or password" in response.text
