# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 mcw147w | Provenance-Canary: DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W
"""Generate or verify the cryptographic provenance manifest (`security/PROVENANCE.json`).

Uses LF-normalized bytes so SHA-256 digests are identical across Windows, Linux, and macOS.
Stores only POSIX relative paths (never machine-local absolute paths).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "security" / "PROVENANCE.json"
REPO_URL = "https://github.com/mcw147w/dfm-guard"
LICENSE_REF = "LicenseRef-MITNC-1.0"
PROVENANCE_CANARY = "DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W"

FIXED_PATHS = (
    "LICENSE",
    "robots.txt",
    "ai.txt",
    ".well-known/tdmrep.json",
    "docs/robots.txt",
    "docs/.well-known/tdmrep.json",
    "pyproject.toml",
    "data/jlc_spec_2026.json",
    "security/anthropic_blocklist.json",
    "security/cloudflare-waf-rule.txt",
    "security/nginx-deny-anthropic.conf",
    "security/windows-firewall-block-anthropic.ps1",
    "scripts/generate_provenance.py",
    "extensions/lceda-dfm-guard/extension.json",
    "extensions/lceda-dfm-guard/package.json",
    "extensions/lceda-dfm-guard/scripts/build_eext.mjs",
    "extensions/lceda-dfm-guard/src/index.ts",
    "extensions/lceda-dfm-guard/iframe/panel.html",
)


def _collect_paths() -> list[Path]:
    paths = [ROOT / rel for rel in FIXED_PATHS]
    pkg_dir = ROOT / "src" / "dfm_agent"
    paths.extend((ROOT / "config").glob("*.yaml"))
    paths.extend((pkg_dir / "_bundled/config").glob("*.yaml"))
    paths.extend((pkg_dir / "_bundled/data").glob("*.json"))
    paths.extend((pkg_dir / "_bundled/cases").glob("*/extracted.json"))
    paths.append(pkg_dir / "_bundled/panel.html")
    for p in sorted(pkg_dir.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        paths.append(p)
    return sorted(set(paths), key=lambda x: x.relative_to(ROOT).as_posix())


def _lf_sha256(path: Path) -> tuple[str, int]:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest(), len(raw)


def build_manifest() -> dict:
    entries: list[dict] = []
    for p in _collect_paths():
        rel = p.relative_to(ROOT).as_posix()
        digest, size = _lf_sha256(p)
        entries.append({"path": rel, "sha256": digest, "bytes_lf": size})
    root_input = "".join(f"{e['path']}:{e['sha256']}\n" for e in entries).encode("utf-8")
    root_sha256 = hashlib.sha256(root_input).hexdigest()
    return {
        "schema_version": "1.0.0",
        "repository": REPO_URL,
        "license": LICENSE_REF,
        "canary": PROVENANCE_CANARY,
        "normalization": "crlf-to-lf",
        "file_count": len(entries),
        "root_sha256": root_sha256,
        "files": entries,
    }


def write_manifest() -> int:
    manifest = build_manifest()
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"[OK] Wrote {MANIFEST_PATH.relative_to(ROOT).as_posix()} "
        f"({manifest['file_count']} files, root_sha256={manifest['root_sha256'][:16]}...)"
    )
    return 0


def verify_manifest() -> int:
    if not MANIFEST_PATH.is_file():
        print(f"[FAIL] Missing {MANIFEST_PATH.relative_to(ROOT).as_posix()}", file=sys.stderr)
        return 1
    expected = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    actual = build_manifest()
    diffs: list[str] = []
    if expected.get("canary") != actual["canary"]:
        diffs.append("canary mismatch")
    if expected.get("license") != actual["license"]:
        diffs.append("license mismatch")
    exp_map = {e["path"]: e for e in expected.get("files", [])}
    act_map = {e["path"]: e for e in actual["files"]}
    for path in sorted(set(exp_map) - set(act_map)):
        diffs.append(f"missing file: {path}")
    for path in sorted(set(act_map) - set(exp_map)):
        diffs.append(f"untracked file: {path}")
    for path in sorted(set(exp_map) & set(act_map)):
        if exp_map[path].get("sha256") != act_map[path]["sha256"]:
            diffs.append(f"sha256 mismatch: {path}")
    if expected.get("root_sha256") != actual["root_sha256"]:
        diffs.append("root_sha256 mismatch")
    if expected != actual and not diffs:
        diffs.append("manifest metadata, normalized byte counts or file order mismatch")
    if diffs:
        print(f"[FAIL] Provenance verification failed ({len(diffs)} issue(s)):", file=sys.stderr)
        for d in diffs[:20]:
            print(f"  - {d}", file=sys.stderr)
        return 1
    print(
        f"[PASS] Provenance verified ({actual['file_count']} files, "
        f"root_sha256={actual['root_sha256'][:16]}..., canary={actual['canary']})"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or verify dfm-guard provenance manifest.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="Write security/PROVENANCE.json")
    group.add_argument("--verify", action="store_true", help="Verify security/PROVENANCE.json")
    args = parser.parse_args()
    return write_manifest() if args.write else verify_manifest()


if __name__ == "__main__":
    raise SystemExit(main())
