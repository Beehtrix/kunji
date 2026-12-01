"""Proxy support: the network.proxy setting, NO_PROXY handling and URL redaction.

Without network.proxy, httpx reads HTTPS_PROXY / HTTP_PROXY / ALL_PROXY / NO_PROXY from the
environment on its own and kunji changes nothing. With it, every kunji request goes through that
proxy, except hosts listed in NO_PROXY and loopback addresses (so a local Ollama never goes
through a corporate proxy).
"""

from __future__ import annotations

import ipaddress
import os
from typing import Any
from urllib.parse import urlsplit

import httpx

PROXY_SCHEMES = ("http", "https")
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")
ENV_PROXY_VARS = ("ALL_PROXY", "HTTPS_PROXY", "HTTP_PROXY")


def redact_url(url: str) -> str:
    """The URL with any password replaced by ****, e.g. http://user:****@proxy:8080."""
    try:
        parts = urlsplit(url)
        if parts.password is None:
            return url
        host = parts.netloc.rpartition("@")[2]
        user = parts.netloc.rpartition("@")[0].partition(":")[0]
        return parts._replace(netloc=f"{user}:****@{host}").geturl()
    except ValueError:
        return "(unreadable URL)"


def redact_proxy(text: str, proxy: str | None) -> str:
    """Remove the proxy password (and the raw proxy URL) from `text` before it is shown."""
    if not proxy:
        return text
    text = text.replace(proxy, redact_url(proxy))
    try:
        password = urlsplit(proxy).password
    except ValueError:
        password = None
    return text.replace(password, "****") if password else text


def validate_proxy(value: Any) -> str:
    """Return the proxy URL if usable, else raise ValueError (the message never has a password)."""
    if not isinstance(value, str):
        raise ValueError("network.proxy must be a URL such as http://proxy.example.com:8080.")
    value = value.strip()
    problem = None
    try:
        parts = urlsplit(value)
        host, _ = parts.hostname, parts.port  # .port raises ValueError for a bad port
        if parts.scheme.lower() not in PROXY_SCHEMES:
            problem = (
                "must start with http:// or https:// (SOCKS proxies are not supported)"
                if parts.scheme
                else "must start with http:// or https://"
            )
        elif not host:
            problem = "needs a host name"
        elif parts.path not in ("", "/") or parts.query or parts.fragment:
            problem = "must be only scheme://[user:password@]host[:port]"
    except ValueError:
        problem = "is not a valid URL"
    if problem:
        shown = redact_url(value) if "@" in value else value
        raise ValueError(
            f"network.proxy {problem} (got {shown!r}). Example: http://proxy.example.com:8080"
        )
    return value


def _no_proxy_patterns() -> list[str]:
    """httpx mount patterns for NO_PROXY entries, using httpx's own rules."""
    patterns: list[str] = []
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    for entry in (item.strip() for item in raw.split(",")):
        if entry == "*":
            return ["all://"]
        if not entry:
            continue
        if "://" in entry:
            patterns.append(entry)
            continue
        try:
            ipaddress.ip_address(entry.strip("[]"))
            patterns.append(f"all://{entry}")
        except ValueError:
            patterns.append(f"all://*{entry}")
    return patterns


def client_options(proxy: str | None) -> dict[str, Any]:
    """Keyword arguments for httpx.Client so that it uses network.proxy (empty if none set)."""
    if not proxy:
        return {}
    direct = [f"all://{host}" for host in LOOPBACK_HOSTS] + _no_proxy_patterns()
    return {
        "proxy": proxy,
        "mounts": {pattern: httpx.HTTPTransport() for pattern in direct},
    }


def proxy_status(proxy: str | None) -> tuple[str, str]:
    """(label, source) for `kunji doctor`: the redacted proxy in use and where it came from."""
    if proxy:
        return redact_url(proxy), "network.proxy setting"
    for name in ENV_PROXY_VARS:
        value = os.environ.get(name) or os.environ.get(name.lower())
        if value:
            url = value if "://" in value else f"http://{value}"
            return redact_url(url), f"{name} environment variable"
    return "none", ""
