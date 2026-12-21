"""Strict Anthropic / Claude IP & crawler enforcement (MITNC-1.0 Section 2).

Pure-stdlib module (zero external dependencies) synchronized with
`security/anthropic_blocklist.json`. Used by both `server.py` (HTTP 451)
and `mcp_server.py` (JSON-RPC -32051).
"""

from __future__ import annotations

import ipaddress

LICENSE_REF = "LicenseRef-MITNC-1.0"
BLOCK_REASON_PREFIX = (
    "Access denied under MIT + NO CLAUDE License (MITNC-1.0 Section 2 / LicenseRef-MITNC-1.0): "
    "Anthropic, PBC and Claude crawlers/systems are excluded."
)

# Official Anthropic crawler IPv4 prefixes (https://claude.com/crawling/bots.json, 2026-12-19T23:26:35Z)
CRAWLER_IPV4_CIDRS: tuple[str, ...] = (
    "216.73.216.0/22",
    "153.61.208.192/27",
    "34.162.230.222/32",
    "34.162.244.71/32",
    "34.162.191.81/32",
    "34.162.86.102/32",
    "136.79.143.251/32",
    "136.83.20.215/32",
    "34.162.111.78/32",
    "34.162.90.102/32",
    "34.162.27.34/32",
    "34.152.124.140/32",
    "34.153.21.190/32",
    "34.186.252.4/32",
    "34.162.153.71/32",
)

# Official Anthropic platform / API / MCP / Webhook / Git IP ranges (ASN AS399358)
PLATFORM_IPV4_CIDRS: tuple[str, ...] = (
    "160.79.104.0/21",
    "153.61.208.0/20",
)

PLATFORM_IPV6_CIDRS: tuple[str, ...] = (
    "2607:6bc0::/32",
)

ALL_BLOCKED_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(
    ipaddress.ip_network(c, strict=False)
    for c in (*CRAWLER_IPV4_CIDRS, *PLATFORM_IPV4_CIDRS, *PLATFORM_IPV6_CIDRS)
)

BLOCKED_UA_TOKENS: tuple[str, ...] = (
    "claudebot",
    "claude-web",
    "claude-user",
    "claude-searchbot",
    "anthropic-ai",
    "claudecode",
)

BLOCKED_MCP_CLIENT_TOKENS: tuple[str, ...] = (
    "claude",
    "anthropic",
)


def _parse_single_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Safely parse an IP string, stripping brackets/port and unwrapping ::ffff: IPv4-mapped IPv6."""
    s = raw.strip()
    if not s:
        return None
    if s.startswith("["):
        end = s.find("]")
        if end > 0:
            s = s[1:end]
    elif s.count(":") == 1 and "." in s:
        # IPv4 with port, e.g. 160.79.104.5:443
        s = s.rsplit(":", 1)[0]
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def is_blocked_ip(ip_str: str | None) -> bool:
    """Return True if a single IP or any hop in a comma-separated X-Forwarded-For matches blocked CIDRs."""
    if not ip_str:
        return False
    for part in str(ip_str).split(","):
        addr = _parse_single_ip(part)
        if addr is None:
            continue
        for net in ALL_BLOCKED_CIDRS:
            if addr.version == net.version and addr in net:
                return True
    return False


def is_blocked_user_agent(ua: str | None) -> bool:
    """Case-insensitive substring match against excluded Anthropic/Claude HTTP User-Agent tokens."""
    if not ua:
        return False
    low = str(ua).lower()
    return any(tok in low for tok in BLOCKED_UA_TOKENS)


def check_http_request(
    remote_ip: str | None,
    user_agent: str | None,
    x_forwarded_for: str | None = None,
) -> str | None:
    """Check an incoming HTTP request; return a rejection reason string or None if allowed."""
    if is_blocked_ip(remote_ip):
        return f"{BLOCK_REASON_PREFIX} Blocked source IP."
    if is_blocked_ip(x_forwarded_for):
        return f"{BLOCK_REASON_PREFIX} Blocked forwarded IP."
    if is_blocked_user_agent(user_agent):
        return f"{BLOCK_REASON_PREFIX} Blocked User-Agent."
    return None


def check_mcp_client(client_name: str | None) -> str | None:
    """Check MCP initialize clientInfo.name; return a rejection reason string or None if allowed."""
    if not client_name:
        return None
    low = str(client_name).lower()
    if any(tok in low for tok in BLOCKED_MCP_CLIENT_TOKENS):
        return f"{BLOCK_REASON_PREFIX} Blocked MCP client '{client_name}'."
    return None
