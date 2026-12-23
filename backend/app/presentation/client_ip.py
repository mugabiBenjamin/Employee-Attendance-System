"""Trusted-proxy-aware client IP resolution shared by audit and rate-limiting layers."""

from __future__ import annotations

import ipaddress


def _normalize_ip(candidate: str) -> str | None:
    """Return a canonical IP string when ``candidate`` is a valid IPv4/IPv6 literal."""
    value = candidate.strip()
    if not value:
        return None
    if value.startswith("[") and "]" in value:
        value = value[1:].split("]", 1)[0]
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def resolve_client_ip(
    *,
    client_host: str | None,
    x_forwarded_for: str | None,
    trusted_proxy_hops: int = 0,
) -> str | None:
    """Resolve the effective client IP without trusting spoofable XFF prefixes.

    ``X-Forwarded-For`` is ignored unless ``trusted_proxy_hops`` is positive. When
    trusted, only the entry appended by the outermost trusted proxy (counted from
    the right) is considered, so a client-supplied spoofed prefix cannot change the
    resolved address. Invalid or short chains safely fall back to the direct peer.
    """
    if trusted_proxy_hops > 0 and x_forwarded_for:
        chain = [part.strip() for part in x_forwarded_for.split(",") if part.strip()]
        if len(chain) >= trusted_proxy_hops:
            candidate = _normalize_ip(chain[-trusted_proxy_hops])
            if candidate is not None:
                return candidate

    if not client_host:
        return None
    stripped = client_host.strip()
    if not stripped:
        return None
    return _normalize_ip(stripped) or stripped
