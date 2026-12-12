"""Health checks, request IDs, logs and metrics."""

import json
import logging

from app import observability
from app.cache import cache
from app.config import settings


async def test_health_is_always_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_checks_database_and_redis(client, cache_mode):
    response = await client.get("/ready")

    assert response.status_code == 200
    checks = response.json()["checks"]
    assert checks["database"] == "ok"
    assert checks["redis"] == ("ok" if cache_mode == "with-redis" else "disabled")


async def test_not_ready_when_the_database_is_down(client, monkeypatch):
    async def database_down():
        raise OSError("connection refused")

    monkeypatch.setattr(observability, "check_database", database_down)

    response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "error: OSError"


async def test_not_ready_when_redis_is_down(client):
    from tests.test_cache import BrokenRedis

    cache.client = BrokenRedis()
    response = await client.get("/ready")
    assert response.status_code == 503


async def test_every_response_has_a_request_id(client):
    response = await client.get("/health")
    assert len(response.headers["x-request-id"]) == 32


async def test_a_safe_request_id_from_the_caller_is_kept(client):
    response = await client.get("/health", headers={"X-Request-ID": "trace-123"})
    assert response.headers["x-request-id"] == "trace-123"


async def test_a_dangerous_request_id_is_replaced(client):
    fake_log_line = 'abc\n{"level": "ERROR", "message": "forged"}'
    response = await client.get("/health", headers={"X-Request-ID": fake_log_line})
    assert response.headers["x-request-id"] != fake_log_line


async def test_metrics_use_route_templates_not_real_codes(client, created):
    await client.get(f"/{created['key']}")

    text = (await client.get("/metrics")).text

    assert 'route="/{short_key}"' in text
    assert created["key"] not in text  # one series per link would explode memory
    assert "redirects_total" in text
    assert "links_created_total" in text


async def test_metrics_can_be_protected_with_a_token(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "s3cret")

    assert (await client.get("/metrics")).status_code == 401
    ok = await client.get("/metrics", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200


def test_json_log_lines_include_the_request_id():
    token = observability.request_id_var.set("req-42")
    record = logging.LogRecord("app", logging.INFO, __file__, 1, "hello", None, None)
    record.status = 200

    line = json.loads(observability.JsonFormatter().format(record))

    observability.request_id_var.reset(token)
    assert line["message"] == "hello"
    assert line["request_id"] == "req-42"
    assert line["status"] == 200
