from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from environment variables or a .env file.

    Every setting has a safe default so the app starts on a laptop with zero setup
    (it uses a local SQLite file). In production you override them, for example
    DATABASE_URL=postgresql+asyncpg://user:password@host:5432/dbname
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./shortener.db"
    # Printing every SQL query is useful while debugging, but slow and noisy in production.
    sql_echo: bool = False
    # The public address of this service, used to build the short links we hand out.
    base_url: str = "http://localhost:8000"
    # Server-side secret mixed into every secret-key fingerprint. CHANGE IT in production,
    # and never change it afterwards: existing secret keys would stop working.
    secret_pepper: str = "dev-only-change-me"

    # Redis is optional. Without it the app works the same, just with more database load.
    redis_url: str | None = None
    # How long Redis remembers where a code points (changes clear it immediately anyway).
    cache_ttl_seconds: int = 3600
    # How long Redis remembers that a code does NOT exist (stops bots hammering the database).
    negative_cache_ttl_seconds: int = 60
    # How often clicks counted in Redis are written to the database.
    click_flush_interval_seconds: float = 5.0

    # Requests per minute, per visitor (0 = unlimited).
    create_rate_limit_per_minute: int = 30
    manage_rate_limit_per_minute: int = 120
    # Only turn this on behind a reverse proxy that sets X-Forwarded-For (see app/rate_limit.py).
    trust_proxy_headers: bool = False
    # Domains nobody may link to, e.g. BLOCKED_DOMAINS='["evil.example"]'.
    # A blocked domain also blocks all its subdomains.
    blocked_domains: list[str] = []

    # Logging: INFO shows one line per request. JSON is best for log tools.
    log_level: str = "INFO"
    log_json: bool = False
    # If set, /metrics requires the header  Authorization: Bearer <token>
    metrics_token: str | None = None


settings = Settings()
