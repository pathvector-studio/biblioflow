"""``METADATA_PLUGINS`` (specs/plugin-stage2-metadata.md 5.2, 6): ``name=url`` pairs, comma separated, at most 4.

The order is the priority. The URLs are written by the administrator, so they are not sent through ``safe_client``
(reaching an internal address is the point); instead they are checked statically when the settings load, and a bad
value stops the API and the worker from starting. Error messages name the entry by position only: a URL path may
carry a token, and a broken name is not echoed either.

This module is imported by ``app.core.config``: it must not import ``app.core`` (``net`` imports the settings).
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

import httpx

MAX_PLUGINS = 4
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


@dataclass(frozen=True)
class MetadataPlugin:
    """One configured plugin. ``base_url`` has no trailing slash; never log it (its path may carry a token)."""

    name: str
    base_url: str

    @property
    def resolve_url(self) -> str:
        return self.base_url + "/resolve"

    def __repr__(self) -> str:  # keep the URL out of reprs that end up in logs or tracebacks
        return f"MetadataPlugin(name={self.name!r})"


def _refused_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or ip.is_unspecified


def _check_url(raw: str) -> str:
    """The normalized base URL, or ``ValueError`` with a reason that does not quote the URL."""
    if "?" in raw or "#" in raw:
        raise ValueError("the URL must not have a query or a fragment")
    try:
        u = httpx.URL(raw)
        host = u.host  # decodes IDNA: a bad "xn--" label raises a UnicodeError
    except (httpx.InvalidURL, UnicodeError, TypeError):
        raise ValueError("the URL is not valid") from None
    if u.scheme not in ("http", "https"):
        raise ValueError("the URL must start with http:// or https://")
    if u.userinfo:
        raise ValueError("the URL must not contain credentials")
    if not host:
        raise ValueError("the URL has no host")
    if _refused_ip(host):
        raise ValueError("loopback, link-local and unspecified addresses are not allowed")
    return str(u.copy_with(path=u.path.rstrip("/") or "/")).rstrip("/")


def parse_metadata_plugins(raw: str) -> tuple[MetadataPlugin, ...]:
    """Parse and check the setting. Empty means plugins are off. Raises ``ValueError`` (no values in the message)."""
    entries = [e.strip() for e in raw.split(",")]
    entries = [e for e in entries if e]
    if len(entries) > MAX_PLUGINS:
        raise ValueError(f"METADATA_PLUGINS lists {len(entries)} plugins; at most {MAX_PLUGINS} are allowed")
    plugins: list[MetadataPlugin] = []
    for position, entry in enumerate(entries, start=1):
        name, sep, url = entry.partition("=")
        name, url = name.strip(), url.strip()
        if not sep or not url:
            raise ValueError(f"METADATA_PLUGINS entry {position} is not name=url")
        if not NAME_RE.fullmatch(name):
            raise ValueError(
                f"METADATA_PLUGINS entry {position}: the name must be a lowercase letter followed by up to 31 "
                "lowercase letters, digits or hyphens"
            )
        if any(p.name == name for p in plugins):
            raise ValueError(f"METADATA_PLUGINS entry {position}: the name {name!r} is used twice")
        try:
            base_url = _check_url(url)
        except ValueError as exc:
            raise ValueError(f"METADATA_PLUGINS entry {position} ({name}): {exc}") from None
        plugins.append(MetadataPlugin(name=name, base_url=base_url))
    return tuple(plugins)
