"""pre-commit 钩子入口：支持一次扫描多个 .epcb2 / .eprj3 / extracted.json 文件。

用法（通常由 `.pre-commit-hooks.yaml` 自动调用）：
  dfm-guard-precommit [--profile jlc_default] [--baseline .dfm-baseline.json] [--fail-on fatal|all|new|new-fatal] <file1> [file2 ...]
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .config import ConfigError, load_config
from .extractor import ExtractError, load_geometry
from .scanner import scan


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _load_one(path: Path):
    suf = path.suffix.lower()
    if suf == ".json":
        return load_geometry(snapshot=str(path))
    if suf in {".epcb2", ".eprj3"} or path.is_dir():
        return load_geometry(project=str(path))
    return load_geometry(snapshot=str(path))


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="dfm-guard-precommit",
        description="dfm-guard pre-commit 门禁：批量预检变更的板级文件",
    )
    parser.add_argument("--config", default=None, help="工艺配置文件路径")
    parser.add_argument(
        "--profile",
        default=None,
        help="内置嘉立创工艺预设：jlc_default / jlc_4layer / jlc_6layer / jlc_black_mask / jlc_2oz / jlc_2026q1",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="基线快照路径（配合 --fail-on new / new-fatal 抑制存量违例）",
    )
    parser.add_argument(
        "--fail-on",
        choices=["fatal", "all", "new", "new-fatal"],
        default="fatal",
        help="门禁策略：fatal（默认）/ all / new（任意新增）/ new-fatal（仅新增致命）",
    )
    parser.add_argument("files", nargs="*", help="待扫描的 .epcb2 / .eprj3 / extracted.json 文件")
    args = parser.parse_args(argv)

    if not args.files:
        return 0

    try:
        cfg = load_config(args.config, profile=args.profile)
    except ConfigError as exc:
        print(f"[dfm-guard pre-commit 配置错误] {exc}", file=sys.stderr)
        return 2

    from .__main__ import _eval_baseline_gate

    failed = 0
    for raw in args.files:
        p = Path(raw)
        if not p.exists():
            print(f"[dfm-guard pre-commit] 跳过不存在的路径: {raw}", file=sys.stderr)
            continue
        try:
            geo = _load_one(p)
        except (ExtractError, ValueError, OSError) as exc:
            print(f"[dfm-guard pre-commit 解析失败] {raw}: {exc}", file=sys.stderr)
            failed += 1
            continue
        res = scan(geo, cfg=cfg, with_fixes=False)
        try:
            gate, _, rc = _eval_baseline_gate(res, args.baseline, args.fail_on)
        except Exception as exc:
            print(f"[dfm-guard pre-commit 基线错误] {exc}", file=sys.stderr)
            return 2
        sev = res.by_severity()
        hit = rc != 0
        status = "FAIL" if hit else "PASS"
        extra = ""
        if gate is not None:
            extra = f" | new={gate['new_total']} (new_fatal={gate['new_fatal']}, suppressed={gate['suppressed']})"
        print(
            f"[dfm-guard {status}] {raw} — total={len(res.violations)} "
            f"(fatal={sev['fatal']}, cost={sev['cost']}, delay={sev['delay']}){extra}"
        )
        if hit:
            failed += 1

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
