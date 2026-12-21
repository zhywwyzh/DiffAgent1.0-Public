# -*- coding: utf-8 -*-
"""HTTP helpers for proxy-safe local connectivity."""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit


def should_bypass_env_proxy(url: str | None) -> bool:
    """Return True when *url* targets a loopback/localhost address.

    VS Code SSH port-forwarding commonly exposes remote services via
    ``127.0.0.1``/``localhost`` locally. In environments with global proxy
    variables, Python HTTP clients may otherwise send those requests through
    the proxy and receive a 502.
    """
    value = (url or "").strip()
    if not value:
        return False

    try:
        host = (urlsplit(value).hostname or "").strip()
    except ValueError:
        return False

    if not host:
        return False

    if host == "localhost" or host.endswith(".localhost"):
        return True

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ensure_no_proxy_for_url(url: str | None) -> None:
    """Add loopback hosts for *url* into NO_PROXY/no_proxy if needed."""
    if not should_bypass_env_proxy(url):
        return

    try:
        host = (urlsplit((url or "").strip()).hostname or "").strip()
    except ValueError:
        return
    if not host:
        return

    for env_name in ("NO_PROXY", "no_proxy"):
        current = os.environ.get(env_name, "")
        entries = [item.strip() for item in current.split(",") if item.strip()]
        if host not in entries:
            entries.append(host)
            os.environ[env_name] = ",".join(entries)
