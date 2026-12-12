"""Refuse links that would trick people or loop back to us.

Each check returns a reason string when the URL is NOT ok, or None when it is.
"""

import ipaddress
from urllib.parse import urlsplit

from pydantic import HttpUrl

from app import models
from app.config import settings


def _host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _is_same_or_subdomain(host: str, domain: str) -> bool:
    domain = domain.lower().lstrip(".")
    return host == domain or host.endswith("." + domain)


def problem_with(url: HttpUrl) -> str | None:
    text = str(url)
    host = (url.host or "").lower()

    if len(text) > models.MAX_URL_LENGTH:
        return f"URL is longer than {models.MAX_URL_LENGTH} characters"

    # https://paypal.com@evil.example/ really goes to evil.example. The part before "@"
    # is a username, but people read it as the website. Phishers love this trick.
    if url.username or url.password:
        return "URLs with a username or password in them are not allowed"

    # A short link pointing at another of our short links can loop forever.
    if _is_same_or_subdomain(host, _host_of(settings.base_url)):
        return "Links to this shortener itself are not allowed"

    # Links to someone's own router or computer (192.168.x.x, localhost) can be used to
    # attack the person who clicks them.
    if host == "localhost" or host.endswith(".localhost"):
        return "Links to local addresses are not allowed"
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved):
        return "Links to private or local network addresses are not allowed"

    for blocked in settings.blocked_domains:
        if _is_same_or_subdomain(host, blocked):
            return "Links to this domain are not allowed"

    return None
