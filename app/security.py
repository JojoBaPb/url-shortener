"""Everything about the private secret key that lets a link's owner manage it.

We never store the secret itself, only a fingerprint of it (an HMAC-SHA256 hash).
If someone steals a copy of the database, the fingerprints are useless to them:
you can't turn a fingerprint back into the secret.

Why HMAC-SHA256 and not bcrypt/argon2 (which are used for passwords)? Passwords are
short and guessable, so they need a deliberately SLOW hash. Our secrets are 32 random
bytes (256 bits) made by the computer: nobody can guess them, slow or fast. A fast
hash is safe here and keeps every request quick.

The "pepper" is an extra server-side secret mixed into every fingerprint. It lives in
the environment, not in the database, so a stolen database alone is not enough.
"""

import hashlib
import hmac
import secrets

from app.config import settings

SECRET_BYTES = 32


def new_secret() -> str:
    """A new random secret, about 43 URL-safe characters long."""
    return secrets.token_urlsafe(SECRET_BYTES)


def hash_secret(secret: str) -> str:
    return hmac.new(settings.secret_pepper.encode(), secret.encode(), hashlib.sha256).hexdigest()


def secret_matches(secret: str, stored_hash: str) -> bool:
    # compare_digest takes the same time whether the first or the last character
    # differs, so an attacker can't learn the answer by timing our replies.
    return hmac.compare_digest(hash_secret(secret), stored_hash)
