"""Tests for the HTTP API.

Each test follows the same pattern: Arrange (set things up), Act (make a request),
Assert (check what came back).
"""

import asyncio

from sqlalchemy import select

from app import models
from app.database import SessionLocal


async def clicks_of(client, created, owner):
    return (await client.get(f"/api/links/{created['key']}", headers=owner)).json()["clicks"]


# --- creating links -------------------------------------------------------------------


async def test_root_says_online(client):
    response = await client.get("/")
    assert response.status_code == 200
    assert "online" in response.json()["message"]


async def test_create_returns_short_link_and_secret(client):
    response = await client.post("/api/links", json={"target_url": "https://example.com/page"})

    assert response.status_code == 201
    body = response.json()
    assert body["target_url"] == "https://example.com/page"
    assert len(body["key"]) == 7
    assert body["short_url"] == f"http://localhost:8000/{body['key']}"
    assert len(body["secret_key"]) >= 40
    assert body["clicks"] == 0
    assert body["is_active"] is True


async def test_the_secret_is_never_stored_in_plain_text(client, created):
    async with SessionLocal() as db:
        link = (
            await db.execute(select(models.URL).where(models.URL.key == created["key"]))
        ).scalar_one()

    assert created["secret_key"] not in link.secret_hash
    assert len(link.secret_hash) == 64  # a SHA-256 fingerprint
    assert not hasattr(link, "secret_key")


async def test_create_rejects_something_that_is_not_a_url(client):
    response = await client.post("/api/links", json={"target_url": "not a url"})
    assert response.status_code == 422


async def test_create_rejects_non_http_schemes(client):
    response = await client.post("/api/links", json={"target_url": "javascript:alert(1)"})
    assert response.status_code == 422


async def test_create_rejects_urls_too_long_for_the_database(client):
    too_long = "https://example.com/" + "a" * 2100
    response = await client.post("/api/links", json={"target_url": too_long})
    assert response.status_code == 422


async def test_two_links_get_different_keys(client):
    first = (await client.post("/api/links", json={"target_url": "https://a.example"})).json()
    second = (await client.post("/api/links", json={"target_url": "https://a.example"})).json()
    assert first["key"] != second["key"]
    assert first["secret_key"] != second["secret_key"]


async def test_old_create_endpoint_still_works_but_is_deprecated(client):
    response = await client.post("/create", json={"target_url": "https://example.com"})
    assert response.status_code == 200
    assert "secret_key" in response.json()

    schema = (await client.get("/openapi.json")).json()
    assert schema["paths"]["/create"]["post"]["deprecated"] is True


# --- following links ------------------------------------------------------------------


async def test_redirect_sends_you_to_the_target(client, created):
    response = await client.get(f"/{created['key']}")

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/page"


async def test_redirect_counts_clicks(client, created, owner):
    for _ in range(3):
        await client.get(f"/{created['key']}")
    assert await clicks_of(client, created, owner) == 3


async def test_simultaneous_clicks_are_all_counted(client, created, owner):
    # This failed before stage 05: 25 clicks at once were counted as 1.
    await asyncio.gather(*(client.get(f"/{created['key']}") for _ in range(25)))
    assert await clicks_of(client, created, owner) == 25


async def test_codes_that_cannot_exist_are_404_without_a_database_lookup(client):
    for path in ["/wp-login.php", "/a", "/" + "x" * 40]:
        assert (await client.get(path)).status_code == 404


async def test_unknown_key_is_404(client):
    response = await client.get("/doesnotexist")
    assert response.status_code == 404


# --- managing links (owner only) ------------------------------------------------------


async def test_stats_need_the_secret_header(client, created):
    response = await client.get(f"/api/links/{created['key']}")
    assert response.status_code == 401


async def test_stats_with_wrong_secret_are_forbidden(client, created):
    response = await client.get(
        f"/api/links/{created['key']}", headers={"X-Secret-Key": "wrong-secret"}
    )
    assert response.status_code == 403


async def test_stats_for_unknown_link_are_404(client, owner):
    response = await client.get("/api/links/nopeNope", headers=owner)
    assert response.status_code == 404


async def test_stats_never_show_the_secret_again(client, created, owner):
    body = (await client.get(f"/api/links/{created['key']}", headers=owner)).json()
    assert "secret_key" not in body
    assert created["secret_key"] not in str(body)


async def test_owner_can_disable_and_enable_a_link(client, created, owner):
    url = f"/api/links/{created['key']}"

    disabled = await client.patch(url, json={"is_active": False}, headers=owner)
    assert disabled.status_code == 200
    assert disabled.json()["is_active"] is False
    assert (await client.get(f"/{created['key']}")).status_code == 410

    await client.patch(url, json={"is_active": True}, headers=owner)
    assert (await client.get(f"/{created['key']}")).status_code == 302


async def test_strangers_cannot_disable_a_link(client, created):
    response = await client.patch(
        f"/api/links/{created['key']}",
        json={"is_active": False},
        headers={"X-Secret-Key": "guess"},
    )
    assert response.status_code == 403


async def test_delete_removes_the_link_for_good(client, created, owner):
    response = await client.delete(f"/api/links/{created['key']}", headers=owner)
    assert response.status_code == 204

    assert (await client.get(f"/{created['key']}")).status_code == 404
    assert (await client.get(f"/api/links/{created['key']}", headers=owner)).status_code == 404


async def test_deleting_twice_is_404_the_second_time(client, created, owner):
    await client.delete(f"/api/links/{created['key']}", headers=owner)
    response = await client.delete(f"/api/links/{created['key']}", headers=owner)
    assert response.status_code == 404


async def test_old_secret_in_url_endpoints_are_gone(client, created):
    # The old /stats/{secret} and /admin/{secret} put the secret in the URL. Removed.
    assert (await client.get(f"/stats/{created['secret_key']}")).status_code == 404
    assert (await client.delete(f"/admin/{created['secret_key']}")).status_code in (404, 405)
