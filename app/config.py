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


settings = Settings()
