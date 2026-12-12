"""Seeing what the app is doing while it runs: logs, request IDs, health checks, metrics.

- Logs: one line per request (method, route, status, how long it took), as JSON when
  LOG_JSON=true so log tools can search them.
- Request IDs: every request gets an ID, returned in the X-Request-ID header and added
  to every log line written while handling it. A user reports a problem with that ID,
  and you can find exactly what happened.
- /health: "is the process alive?"  /ready: "can it do its job (database, Redis)?"
- /metrics: numbers for Prometheus (request counts, latencies, cache hits).
"""

import contextvars
import json
import logging
import re
import time
import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text

from app.cache import cache
from app.config import settings
from app.database import engine

log = logging.getLogger("app.requests")

# ---- request IDs ---------------------------------------------------------------------

# A ContextVar is like a global variable, except each request sees its own value.
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
# We accept an ID sent by the caller (e.g. from a proxy) only if it looks harmless:
# anything else could be used to forge fake lines in our logs.
SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def pick_request_id(header_value: str | None) -> str:
    if header_value and SAFE_REQUEST_ID.fullmatch(header_value):
        return header_value
    return uuid.uuid4().hex


# ---- logging -------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    """Turn each log record into one line of JSON."""

    EXTRA_FIELDS = ("method", "route", "status", "duration_ms")

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for field in self.EXTRA_FIELDS:
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        record.request_id = request_id_var.get()
        return super().format(record)


def setup_logging() -> None:
    handler = logging.StreamHandler()
    if settings.log_json:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            TextFormatter("%(asctime)s %(levelname)-7s [%(request_id)s] %(message)s")
        )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level.upper())


# ---- metrics -------------------------------------------------------------------------

# Labels use the route TEMPLATE ("/{short_key}"), never the real path ("/abc1234").
# Each different label value creates a new time series; one per short link would
# eventually swallow all of Prometheus's memory.
HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "Time spent handling a request",
    ["method", "route"],
    buckets=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
REDIRECTS = Counter("redirects_total", "Short links followed", ["cache"])  # hit / miss / off
LINKS_CREATED = Counter("links_created_total", "Short links created")
CLICKS_FLUSHED = Counter("clicks_flushed_total", "Clicks moved from Redis to the database")


# ---- middleware: runs around every request ------------------------------------------


async def observe_requests(request: Request, call_next):
    request_id = pick_request_id(request.headers.get("x-request-id"))
    token = request_id_var.set(request_id)
    start = time.perf_counter()
    status_code = 500  # if the handler crashes, that's what the user gets
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        duration = time.perf_counter() - start
        route = request.scope.get("route")
        template = getattr(route, "path", "unmatched")
        HTTP_REQUESTS.labels(request.method, template, str(status_code)).inc()
        HTTP_LATENCY.labels(request.method, template).observe(duration)
        log.info(
            "%s %s -> %s",
            request.method,
            template,
            status_code,
            extra={
                "method": request.method,
                "route": template,
                "status": status_code,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        request_id_var.reset(token)


# ---- routes --------------------------------------------------------------------------

router = APIRouter(tags=["status"])


@router.get("/health")
async def health():
    """Liveness: answers as long as the process is running. Checks nothing else on purpose,
    so a slow database doesn't make the orchestrator restart a perfectly healthy process."""
    return {"status": "ok"}


async def check_database() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def check_redis() -> str:
    if not cache.enabled:
        return "disabled"
    await cache.client.ping()
    return "ok"


@router.get("/ready")
async def ready(response: Response):
    """Readiness: can this copy of the app do real work right now?

    A load balancer stops sending traffic to a copy that answers 503 here, without
    killing it, and starts again when it recovers.
    """
    checks: dict[str, str] = {}
    try:
        await check_database()
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001 (any failure means "not ready")
        checks["database"] = f"error: {type(exc).__name__}"
    try:
        checks["redis"] = await check_redis()
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"

    is_ready = all(v in ("ok", "disabled") for v in checks.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if is_ready else "not ready", "checks": checks}


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    """Prometheus scrapes this page. Protect it with METRICS_TOKEN if it's on the internet."""
    if settings.metrics_token:
        expected = f"Bearer {settings.metrics_token}"
        if request.headers.get("authorization") != expected:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Missing or wrong token")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
