"""SSRF and external URL validation utilities."""

import ipaddress
import socket
from urllib.parse import urlsplit

from fastapi import HTTPException

_BLOCKED_METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
    "100.100.100.200",
    "fd00:ec2::254",
}

_LOCAL_DEV_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_external_url(
    raw_url: str,
    *,
    allow_http_local: bool = False,
    allow_path: bool = True,
    field_name: str = "URL",
    resolve_dns: bool = False,
) -> str:
    """Validate an external HTTP/HTTPS URL and block loopback, private, and link-local SSRF targets."""
    value = (raw_url or "").strip()
    if not value or any(ch.isspace() for ch in value):
        raise HTTPException(422, f"{field_name} must be a valid URL without whitespace")

    parsed = urlsplit(value)
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname or not parsed.netloc:
        raise HTTPException(422, f"{field_name} must include a valid host")
    if parsed.username or parsed.password:
        raise HTTPException(422, f"{field_name} cannot embed credentials")
    if not allow_path and (parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise HTTPException(422, "Enter an origin without path, credentials, query or fragment")

    is_local_host = hostname in _LOCAL_DEV_HOSTS
    if parsed.scheme == "https":
        pass
    elif parsed.scheme == "http" and allow_http_local and is_local_host:
        pass
    else:
        raise HTTPException(422, f"{field_name} must use HTTPS")

    if hostname in _BLOCKED_METADATA_HOSTS:
        raise HTTPException(422, f"{field_name} cannot target internal or metadata endpoints")

    # Reject literal private/loopback/link-local IPs (unless explicit local dev http allowed)
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if _is_disallowed_ip(ip_obj):
            if not (allow_http_local and is_local_host):
                raise HTTPException(422, f"{field_name} cannot target private, loopback, or link-local addresses")
            return value.rstrip("/")
    except ValueError:
        if hostname.endswith((".local", ".internal", ".localhost")) and not allow_http_local:
            raise HTTPException(422, f"{field_name} cannot target internal hostnames")

    if resolve_dns and not (allow_http_local and is_local_host):
        try:
            addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        except OSError as exc:
            raise HTTPException(422, f"{field_name} host could not be resolved safely") from exc
        for info in addr_infos:
            ip_str = info[4][0].split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip):
                raise HTTPException(422, f"{field_name} resolves to a disallowed private or link-local IP")

    return value.rstrip("/")


def is_safe_http_display_url(raw_url: str | None) -> bool:
    """Strict scheme guard for external URLs surfaced in links/HTML attributes."""
    if not raw_url:
        return False
    parsed = urlsplit(raw_url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc) and not (parsed.username or parsed.password)
