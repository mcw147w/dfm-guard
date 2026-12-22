# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 mcw147w | Provenance-Canary: DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W
"""Strict Anthropic / Claude IP, origin, crawler & forensic enforcement (MITNC-1.0 Section 2).

Pure-stdlib module (zero external dependencies) synchronized with
`security/anthropic_blocklist.json`. Used by both `server.py` (HTTP 451 + policy headers)
and `mcp_server.py` (JSON-RPC -32051), with optional tamper-evident SHA-256 hash-chained
audit logging enabled via `DFM_GUARD_AUDIT_LOG`.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LICENSE_REF = "LicenseRef-MITNC-1.0"
PROVENANCE_CANARY = "DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W"
AUDIT_LOG_ENV_VAR = "DFM_GUARD_AUDIT_LOG"
_GENESIS_HASH = "0" * 64
_AUDIT_LOCK = threading.Lock()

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

BLOCKED_ORIGIN_DOMAINS: tuple[str, ...] = (
    "claude.ai",
    "anthropic.com",
    "claude.com",
)

CLAUDE_RUNTIME_ENV_KEYS: tuple[str, ...] = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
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


def is_blocked_origin_or_referer(value: str | None) -> bool:
    """Return True if an Origin or Referer URL belongs to an excluded Anthropic/Claude domain."""
    if not value:
        return False
    raw = str(value).strip()
    if not raw or raw.lower() == "null":
        return False
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    return any(host == dom or host.endswith(f".{dom}") for dom in BLOCKED_ORIGIN_DOMAINS)


def is_claude_runtime_env(env: dict[str, str] | None = None) -> bool:
    """Detect active Claude Code runtime markers (never checks ANTHROPIC_API_KEY)."""
    src = os.environ if env is None else env
    cc = str(src.get("CLAUDECODE") or "").strip().lower()
    if cc and cc not in ("0", "false", "no", "off"):
        return True
    entry = str(src.get("CLAUDE_CODE_ENTRYPOINT") or "").strip()
    if entry:
        return True
    return False


def check_http_request(
    remote_ip: str | None,
    user_agent: str | None,
    x_forwarded_for: str | None = None,
    origin: str | None = None,
    referer: str | None = None,
) -> str | None:
    """Check an incoming HTTP request; return a rejection reason string or None if allowed."""
    if is_blocked_ip(remote_ip):
        return f"{BLOCK_REASON_PREFIX} Blocked source IP."
    if is_blocked_ip(x_forwarded_for):
        return f"{BLOCK_REASON_PREFIX} Blocked forwarded IP."
    if is_blocked_user_agent(user_agent):
        return f"{BLOCK_REASON_PREFIX} Blocked User-Agent."
    if is_blocked_origin_or_referer(origin):
        return f"{BLOCK_REASON_PREFIX} Blocked Origin."
    if is_blocked_origin_or_referer(referer):
        return f"{BLOCK_REASON_PREFIX} Blocked Referer."
    return None


def check_mcp_client(client_name: str | None) -> str | None:
    """Check MCP initialize clientInfo.name; return a rejection reason string or None if allowed."""
    if not client_name:
        return None
    low = str(client_name).lower()
    if any(tok in low for tok in BLOCKED_MCP_CLIENT_TOKENS):
        return f"{BLOCK_REASON_PREFIX} Blocked MCP client '{client_name}'."
    return None


def _hash_entry(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _read_last_chain_hash(path: Path) -> str:
    if not path.is_file():
        return _GENESIS_HASH
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").split("\n") if ln.strip()]
    if not lines:
        return _GENESIS_HASH
    try:
        last = json.loads(lines[-1])
        h = last.get("entry_sha256")
        if isinstance(h, str) and len(h) == 64:
            return h
    except ValueError:
        pass
    return _GENESIS_HASH


def record_blocked_attempt(
    channel: str,
    details: dict[str, Any],
    reason: str,
    log_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Append a tamper-evident SHA-256 hash-chained JSONL audit entry when a log path is configured."""
    target_raw = log_path if log_path is not None else os.environ.get(AUDIT_LOG_ENV_VAR, "").strip()
    if not target_raw:
        return None
    path = Path(target_raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Serialize the entire read/append operation across HTTP worker threads.
    with _AUDIT_LOCK:
        prev_hash = _read_last_chain_hash(path)
        payload: dict[str, Any] = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "canary": PROVENANCE_CANARY,
            "license": LICENSE_REF,
            "channel": str(channel),
            "reason": str(reason),
            "details": details,
            "prev_hash": prev_hash,
        }
        entry_sha256 = _hash_entry(payload)
        record = {**payload, "entry_sha256": entry_sha256}
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return record


def verify_audit_log_chain(log_path: str | Path) -> tuple[bool, int, str]:
    """Verify hash-chain continuity and per-entry SHA-256 integrity of a forensic JSONL audit log."""
    path = Path(log_path)
    if not path.is_file():
        return (False, 0, f"audit log not found: {path}")
    with _AUDIT_LOCK:
        lines = [ln for ln in path.read_text(encoding="utf-8").split("\n") if ln.strip()]
    expected_prev = _GENESIS_HASH
    for idx, line in enumerate(lines, start=1):
        try:
            obj = json.loads(line)
        except ValueError as exc:
            return (False, idx - 1, f"line {idx}: invalid JSON ({exc})")
        if not isinstance(obj, dict):
            return (False, idx - 1, f"line {idx}: entry is not a JSON object")
        recorded_hash = obj.get("entry_sha256")
        recorded_prev = obj.get("prev_hash")
        if recorded_prev != expected_prev:
            return (False, idx - 1, f"line {idx}: prev_hash mismatch")
        payload = {k: v for k, v in obj.items() if k != "entry_sha256"}
        computed_hash = _hash_entry(payload)
        if recorded_hash != computed_hash:
            return (False, idx - 1, f"line {idx}: entry_sha256 mismatch (tampered)")
        expected_prev = recorded_hash
    return (True, len(lines), f"ok ({len(lines)} entries verified)")
