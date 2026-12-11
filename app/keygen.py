import re
import secrets
import string

ALPHABET = string.ascii_letters + string.digits

# What a short code is allowed to look like. Anything else can't be a link, so the
# redirect route can answer 404 without asking the database.
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,32}$")

# Words that are (or may become) real pages of this app. A link must never get one of
# these as its short code, or it would hide that page.
RESERVED_KEYS = frozenset(
    {"admin", "api", "create", "docs", "favicon.ico", "health", "metrics", "openapi.json"}
    | {"ready", "redoc", "robots.txt", "stats"}
)


def is_reserved(key: str) -> bool:
    return key.lower() in RESERVED_KEYS


def is_valid_key(key: str) -> bool:
    return bool(KEY_PATTERN.fullmatch(key)) and not is_reserved(key)


def create_random_key(length: int = 7) -> str:
    """Random letters and digits. 62^7 = about 3.5 trillion possible codes."""
    while True:
        key = "".join(secrets.choice(ALPHABET) for _ in range(length))
        if not is_reserved(key):
            return key


def create_unique_random_key(length: int = 12) -> str:
    """A longer random string used as the private secret key."""
    return create_random_key(length=length)
