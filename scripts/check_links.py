"""仓库内 Markdown 相对链接与扩展资产引用死链检查（零依赖）。

检查范围：
  1. 第一方 Markdown（README / SKILL / CHANGELOG / docs/** / extensions/**）中的相对链接目标是否存在；
  2. `extensions/*/extension.json` 的 `images.*` 资产是否真实存在（`entry` 属构建产物，由 build_eext.mjs 打包前校验）；
  3. 显式拦截 `docs/` 目录内文档再用 `docs/...` 前缀（GitHub 上会渲染成 `docs/docs/...` 404）。

用法：
    python scripts/check_links.py

退出码：0 全部可达 / 1 存在死链
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]*\]\(\s*<?([^)>\s]+)>?(?:\s+\"[^\"]*\")?\s*\)")
SKIP_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:", "#")


def first_party_markdown() -> list[Path]:
    files = [p for p in ROOT.glob("*.md")]
    for sub in ("docs", "extensions", ".github"):
        base = ROOT / sub
        if base.exists():
            files.extend(base.rglob("*.md"))
    return sorted({p.resolve() for p in files})


def check_markdown(path: Path) -> list[str]:
    problems: list[str] = []
    text = path.read_text(encoding="utf-8", errors="ignore")
    for raw in LINK_RE.findall(text):
        target = raw.strip()
        if not target or target.startswith(SKIP_SCHEMES):
            continue
        if target.startswith("{{") or target.startswith("<"):
            continue
        rel = unquote(target.split("#", 1)[0].split("?", 1)[0])
        if not rel:
            continue
        resolved = (path.parent / rel).resolve()
        if not resolved.exists():
            problems.append(f"{path.relative_to(ROOT)}: 死链 -> {target}")
        elif path.parent.name == "docs" and rel.startswith("docs/"):
            problems.append(f"{path.relative_to(ROOT)}: docs/ 内不应再用 docs/ 前缀 -> {target}")
    return problems


def check_extension_assets() -> list[str]:
    problems: list[str] = []
    for manifest_path in sorted((ROOT / "extensions").glob("*/extension.json")):
        ext_root = manifest_path.parent
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        rels: list[str] = []
        images = manifest.get("images") or {}
        if isinstance(images, dict):
            rels.extend(str(v) for v in images.values() if v)
        for rel in rels:
            if not (ext_root / rel).exists():
                problems.append(f"{manifest_path.relative_to(ROOT)}: 资产缺失 -> {rel}")
    return problems


def main() -> int:
    problems: list[str] = []
    for md in first_party_markdown():
        problems.extend(check_markdown(md))
    problems.extend(check_extension_assets())

    if problems:
        print(f"[FAIL] 发现 {len(problems)} 处死链/缺失资产：")
        for item in problems:
            print(f"  - {item}")
        return 1
    print(f"[PASS] {len(first_party_markdown())} 份第一方 Markdown 相对链接与扩展资产引用全部可达")
    return 0


if __name__ == "__main__":
    sys.exit(main())
