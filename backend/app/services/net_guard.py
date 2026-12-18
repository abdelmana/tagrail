"""Outbound HTTP guard (anti-SSRF) for connectors and webhooks."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from ..config import get_settings

MAX_RESPONSE_BYTES = 5 * 1024 * 1024
DEFAULT_TIMEOUT = 15.0


class OutboundBlocked(ValueError):
    pass


def validate_url(url: str) -> str:
    settings = get_settings()
    allow_private = settings.outbound_allow_private_networks
    parsed = urlparse(url)
    allowed_schemes = {"https", "http"} if allow_private else {"https"}
    if parsed.scheme not in allowed_schemes:
        raise OutboundBlocked(f"Scheme must be one of {sorted(allowed_schemes)}.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise OutboundBlocked("Invalid host (credentials in URL are not allowed).")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as e:
        raise OutboundBlocked(f"Cannot resolve host: {parsed.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise OutboundBlocked("Destination address is not allowed.")
        if ip.is_private and not allow_private:
            raise OutboundBlocked("Private network destinations are disabled (OUTBOUND_ALLOW_PRIVATE_NETWORKS).")
    return url


def safe_request(
    method: str,
    url: str,
    headers: dict | None = None,
    json_body: dict | list | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    verify: bool = True,
    form: dict | None = None,
    basic_auth: tuple[str, str] | None = None,
) -> tuple[int, bytes]:
    """`verify=False` skips the TLS certificate check (self-signed chain); the SSRF checks still apply."""
    validate_url(url)
    with httpx.Client(follow_redirects=False, timeout=timeout, verify=verify) as client:
        with client.stream(method, url, headers=headers or {}, json=json_body, data=form, auth=basic_auth) as resp:
            chunks: list[bytes] = []
            size = 0
            for chunk in resp.iter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise OutboundBlocked("Response too large.")
                chunks.append(chunk)
            return resp.status_code, b"".join(chunks)
