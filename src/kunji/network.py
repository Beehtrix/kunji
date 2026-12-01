"""Proxy support: the network.proxy setting, NO_PROXY handling and URL redaction.

Without network.proxy, httpx reads HTTPS_PROXY / HTTP_PROXY / ALL_PROXY / NO_PROXY from the
environment on its own and kunji changes nothing. With it, kunji's requests go through that
proxy, except to loopback and unspecified addresses (so a local Ollama never goes through a
corporate proxy) and to hosts listed in NO_PROXY. The decision is made per request by a small
transport, because httpx mount patterns cannot express "all of 127.0.0.0/8" or CIDR ranges.

The setting never holds a password: config.toml is plain text, so a proxy that needs one belongs
in the HTTPS_PROXY / HTTP_PROXY environment variable.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from urllib.request import getproxies

import httpx

PROXY_SCHEMES = ("http", "https")
DEFAULT_PORTS = {"http": 80, "https": 443}
# user:password@ inside any text. The password runs to the last @ before a slash or space.
_CREDENTIALS = re.compile(r"([^\s:/@]*):[^\s/]+@")
CREDENTIALS_HELP = (
    "network.proxy must not contain a password, because config.toml is plain text. "
    "Put the proxy URL in the environment instead: HTTPS_PROXY for https:// addresses, "
    "HTTP_PROXY for http:// ones, or ALL_PROXY for both."
)


def redact_url(url: str) -> str:
    """The text with any password replaced by ****, e.g. http://user:****@proxy:8080.

    A URL is parsed first, so a password with spaces is masked too. Other text (a mistyped
    `http//user:pw@host`, or an error message holding a URL) goes through a pattern instead.
    """
    try:
        parts = urlsplit(url)
        if parts.scheme and parts.netloc and parts.password is not None:
            userinfo, _, hostinfo = parts.netloc.rpartition("@")
            user = userinfo.partition(":")[0]
            return urlunsplit(parts._replace(netloc=f"{user}:****@{hostinfo}"))
    except ValueError:
        pass
    return _CREDENTIALS.sub(r"\1:****@", url)


def redact_value(value: Any) -> Any:
    """`value` with passwords hidden in every string, also inside dicts and lists."""
    if isinstance(value, str):
        return redact_url(value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    return value


def redact_proxy(text: str, proxy: str | None = None) -> str:
    """Remove passwords from `text` before it is shown. `proxy` is the URL kunji is using."""
    text = redact_url(text)
    if proxy:
        try:
            password = urlsplit(proxy).password
        except ValueError:
            password = None
        if password:
            text = text.replace(password, "****")
    return text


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
            problem = "must be only scheme://[user@]host[:port]"
    except ValueError:
        problem = "is not a valid URL"
    if problem is None and parts.password is not None:
        raise ValueError(CREDENTIALS_HELP)
    if problem:
        # a rejected value that holds an @ may hold a password, so it is not echoed
        shown = "" if "@" in value else f" (got {value!r})"
        raise ValueError(f"network.proxy {problem}{shown}. Example: http://proxy.example.com:8080")
    return value


def _host_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(host.strip("[]").partition("%")[0])
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def is_local_host(host: str) -> bool:
    """localhost, any loopback address (127.0.0.0/8, ::1, ::ffff:127.x) or 0.0.0.0 / ::."""
    host = host.lower().rstrip(".")
    if host == "localhost":
        return True
    ip = _host_ip(host)
    return ip is not None and (ip.is_loopback or ip.is_unspecified)


def _split_host_port(rest: str) -> tuple[str, int | None]:
    port_text = ""
    if rest.startswith("[") and "]" in rest:
        host, _, tail = rest[1:].partition("]")
        port_text = tail.lstrip(":")
    elif rest.count(":") == 1:
        host, _, port_text = rest.partition(":")
    else:  # a name, or a bare IPv6 address / CIDR range
        host = rest
    if port_text and not (port_text.isdigit() and int(port_text) < 65536):
        raise ValueError("bad port")
    return host, int(port_text) if port_text else None


def _no_proxy_matcher(entry: str) -> Callable[[httpx.URL], bool]:
    """A function telling whether a URL is covered by one NO_PROXY entry; ValueError if odd."""
    scheme = None
    if "://" in entry:
        scheme, _, entry = entry.partition("://")
        scheme = None if scheme == "all" else scheme
    host, port = _split_host_port(entry.rstrip("/"))
    if not host:
        raise ValueError("no host")

    def covers(url: httpx.URL) -> bool:
        if scheme and url.scheme != scheme:
            return False
        if port is not None and (url.port or DEFAULT_PORTS.get(url.scheme)) != port:
            return False
        return match_host(url.host.lower().rstrip("."))

    try:
        network = ipaddress.ip_network(host, strict=False)
    except ValueError:
        network = None
    if network is not None:

        def match_host(name: str) -> bool:
            ip = _host_ip(name)
            return ip is not None and ip.version == network.version and ip in network

    else:
        suffix = host.lstrip("*")
        if suffix == "localhost":  # like httpx: exactly localhost, not foo.localhost
            exact, subdomains = "localhost", False
        elif suffix.startswith("."):  # ".example.com": subdomains only, like httpx
            exact, subdomains = "", True
        else:  # "example.com": the host and its subdomains
            exact, subdomains = suffix, True
            suffix = "." + suffix

        def match_host(name: str) -> bool:
            return name == exact or (subdomains and name.endswith(suffix))

    return covers


def no_proxy_entries() -> list[str]:
    """The NO_PROXY entries from the environment (as httpx reads them), blanks removed."""
    return [item.strip().lower() for item in getproxies().get("no", "").split(",") if item.strip()]


def no_proxy_matchers() -> list[Callable[[httpx.URL], bool]]:
    """One matcher per usable NO_PROXY entry; entries kunji cannot read are skipped."""
    matchers = []
    for entry in no_proxy_entries():
        if entry == "*":
            matchers.append(lambda url: True)
            continue
        try:
            matchers.append(_no_proxy_matcher(entry))
        except ValueError:
            continue
    return matchers


class ProxyRouter(httpx.BaseTransport):
    """Sends a request through the proxy unless its host is local or listed in NO_PROXY."""

    def __init__(self, proxy: str):
        self.proxied = httpx.HTTPTransport(proxy=proxy)
        self.direct = httpx.HTTPTransport()
        self.bypass = no_proxy_matchers()

    def select(self, url: httpx.URL) -> httpx.BaseTransport:
        if is_local_host(url.host) or any(matches(url) for matches in self.bypass):
            return self.direct
        return self.proxied

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self.select(request.url).handle_request(request)

    def close(self) -> None:
        self.proxied.close()
        self.direct.close()


def client_options(proxy: str | None) -> dict[str, Any]:
    """Keyword arguments for httpx.Client so that it uses network.proxy (empty if none set)."""
    return {"transport": ProxyRouter(proxy)} if proxy else {}


def proxy_status(proxy: str | None) -> tuple[str, str]:
    """(label, source) for `kunji doctor`: the redacted proxy used for HTTPS requests, and why."""
    info = getproxies()
    if "*" in no_proxy_entries():
        if proxy or info.get("https") or info.get("all") or info.get("http"):
            return "none", "NO_PROXY=* sends every request direct, so no proxy is used"
        return "none", ""
    if proxy:
        return redact_url(proxy), "network.proxy setting"
    for key, name in (("https", "HTTPS_PROXY"), ("all", "ALL_PROXY")):  # httpx's order for https://
        value = info.get(key)
        if value:
            return redact_url(value), f"{name} environment variable"
    if info.get("http"):
        return "none", "HTTP_PROXY only applies to http:// addresses, not to HTTPS requests"
    return "none", ""
