"""改板前后 DFM 差异对比引擎（dfm-guard diff）。

支持离线对比任意两份几何快照（.json）或嘉立创 EDA 专业版工程文件（.epcb2 / .eprj3）：
  - 精准归类：已解决（resolved）、新增回归（introduced）、持续存在（persisting）
  - 量化板框变化与嘉立创 ≤100×100mm 特价打样框资格变化
  - 输出结构化 JSON、终端摘要与独立 HTML 对比报告
  - CI 退出码：若新增任何 fatal 回归返回 1，否则返回 0
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import load_config
from .epcb2 import parse_epcb2, to_geometry_dict
from .extractor import from_dict, from_json_file
from .models import Geometry, ScanResult, Severity, Violation
from .scanner import scan


def load_board_any(path: str | Path) -> Geometry:
    """自动识别 .json / .epcb2 / .eprj3（或含 .epcb2 的目录）并离线加载为 Geometry。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"目标文件不存在: {p}")
    if p.is_dir():
        epcbs = sorted(p.rglob("*.epcb2"))
        if not epcbs:
            raise FileNotFoundError(f"目录下未找到 .epcb2 文件: {p}")
        return from_dict(to_geometry_dict(parse_epcb2(epcbs[0])))
    suf = p.suffix.lower()
    if suf == ".json":
        return from_json_file(p)
    if suf == ".epcb2":
        return from_dict(to_geometry_dict(parse_epcb2(p)))
    if suf == ".eprj3":
        epcbs = sorted(p.parent.rglob("*.epcb2"))
        if not epcbs:
            raise FileNotFoundError(f".eprj3 同级目录下未找到 .epcb2 文件: {p}")
        return from_dict(to_geometry_dict(parse_epcb2(epcbs[0])))
    raise ValueError(f"不支持的文件格式（需 .json / .epcb2 / .eprj3）: {p.name}")


def _vkey(v: Violation) -> tuple[str, tuple[str, ...]]:
    return (v.rule_id, tuple(sorted(v.objects)))


@dataclass
class DiffReport:
    before_path: str
    after_path: str
    before: ScanResult
    after: ScanResult
    resolved: list[Violation]
    introduced: list[Violation]
    persisting: list[Violation]
    board_before: dict[str, Any]
    board_after: dict[str, Any]

    @property
    def introduced_fatal(self) -> int:
        return sum(1 for v in self.introduced if v.severity == Severity.MORTAL)

    @property
    def verdict(self) -> str:
        if self.introduced_fatal > 0 or self.after.fatal_count > self.before.fatal_count:
            return "regressed"
        if self.after.fatal_count == 0 and self.before.fatal_count > 0:
            return "improved_clean" if len(self.introduced) == 0 else "improved"
        if len(self.resolved) > len(self.introduced):
            return "improved"
        if len(self.introduced) > len(self.resolved):
            return "regressed"
        return "unchanged"

    def exit_code(self) -> int:
        return 1 if self.introduced_fatal > 0 else 0

    def to_dict(self, deterministic: bool = False) -> dict[str, Any]:
        return {
            "before_path": self.before_path,
            "after_path": self.after_path,
            "verdict": self.verdict,
            "exit_code": self.exit_code(),
            "board": {
                "before": self.board_before,
                "after": self.board_after,
                "area_delta_mm2": round(
                    self.board_after["area_mm2"] - self.board_before["area_mm2"], 2
                ),
                "special_100x100_changed": (
                    self.board_before["within_100x100"] != self.board_after["within_100x100"]
                ),
            },
            "summary": {
                "before": {
                    "total": len(self.before.violations),
                    "fatal": self.before.fatal_count,
                    "cost": self.before.cost_count,
                    "delay": self.before.delay_count,
                },
                "after": {
                    "total": len(self.after.violations),
                    "fatal": self.after.fatal_count,
                    "cost": self.after.cost_count,
                    "delay": self.after.delay_count,
                },
                "delta": {
                    "total": len(self.after.violations) - len(self.before.violations),
                    "fatal": self.after.fatal_count - self.before.fatal_count,
                    "cost": self.after.cost_count - self.before.cost_count,
                    "delay": self.after.delay_count - self.before.delay_count,
                },
                "resolved_count": len(self.resolved),
                "introduced_count": len(self.introduced),
                "introduced_fatal_count": self.introduced_fatal,
                "persisting_count": len(self.persisting),
            },
            "resolved": [v.to_dict() for v in self.resolved],
            "introduced": [v.to_dict() for v in self.introduced],
            "persisting": [v.to_dict() for v in self.persisting],
        }


def _board_meta(geo: Geometry) -> dict[str, Any]:
    w = round(float(geo.board.width), 3)
    h = round(float(geo.board.height), 3)
    return {
        "width_mm": w,
        "height_mm": h,
        "area_mm2": round(w * h, 2),
        "within_100x100": (w <= 100.0 + 1e-6 and h <= 100.0 + 1e-6),
        "has_polygon_outline": bool(geo.board.outline),
        "stats": geo.stats(),
    }


def diff_geometries(
    geo_before: Geometry,
    geo_after: Geometry,
    *,
    cfg: dict[str, Any] | None = None,
    only: list[str] | None = None,
    skip: list[str] | None = None,
    before_label: str = "before",
    after_label: str = "after",
) -> DiffReport:
    """对两份 Geometry 执行 DFM 扫描并计算结构化差异。"""
    active_cfg = cfg if cfg is not None else load_config()
    res_before = scan(geo_before, cfg=active_cfg, only=only, skip=skip, with_fixes=False)
    res_after = scan(geo_after, cfg=active_cfg, only=only, skip=skip, with_fixes=False)

    b_map = {_vkey(v): v for v in res_before.violations}
    a_map = {_vkey(v): v for v in res_after.violations}

    _sev_rank = {Severity.DELAY: 1, Severity.COST: 2, Severity.MORTAL: 3}
    resolved = [v for k, v in b_map.items() if k not in a_map]
    introduced = []
    persisting = []
    for k, v in a_map.items():
        if k not in b_map:
            introduced.append(v)
        elif _sev_rank.get(v.severity, 0) > _sev_rank.get(b_map[k].severity, 0):
            # 同对象违例严重度升级（如 cost/delay -> fatal）必须记为 introduced
            introduced.append(v)
        else:
            persisting.append(v)

    return DiffReport(
        before_path=before_label,
        after_path=after_label,
        before=res_before,
        after=res_after,
        resolved=resolved,
        introduced=introduced,
        persisting=persisting,
        board_before=_board_meta(geo_before),
        board_after=_board_meta(geo_after),
    )


def diff_files(
    before_path: str | Path,
    after_path: str | Path,
    *,
    cfg: dict[str, Any] | None = None,
    only: list[str] | None = None,
    skip: list[str] | None = None,
) -> DiffReport:
    """加载两份文件（.json / .epcb2 / .eprj3）并生成 DFM 差异报告。"""
    g1 = load_board_any(before_path)
    g2 = load_board_any(after_path)
    return diff_geometries(
        g1,
        g2,
        cfg=cfg,
        only=only,
        skip=skip,
        before_label=str(before_path),
        after_label=str(after_path),
    )


def write_diff_html(report: DiffReport, out_path: str | Path) -> Path:
    """生成零外部依赖的单文件 HTML 改板对比报告。"""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = report.to_dict()
    s = d["summary"]

    def _rows(items: list[dict[str, Any]], tag: str, cls: str) -> str:
        if not items:
            return f'<tr><td colspan="4" class="empty">无{tag}项</td></tr>'
        out = []
        for it in items:
            objs = html.escape(", ".join(it.get("objects", [])))
            msg = html.escape(it.get("message", ""))
            sev = html.escape(it.get("severity", ""))
            rid = html.escape(it.get("rule_id", ""))
            out.append(
                f'<tr><td><span class="badge {cls}">{tag}</span></td>'
                f'<td><code>{rid}</code> ({sev})</td><td>{objs}</td><td>{msg}</td></tr>'
            )
        return "\n".join(out)

    verdict_map = {
        "improved_clean": ("✅ 改板通过（致命清零）", "ok"),
        "improved": ("✅ 质量改善", "ok"),
        "unchanged": ("➖ 无变化", "neutral"),
        "regressed": ("⛔ 出现新增回归", "bad"),
    }
    v_label, v_cls = verdict_map.get(report.verdict, (report.verdict, "neutral"))

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>dfm-guard 改板对比报告</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:24px}}
.wrap{{max-width:980px;margin:0 auto}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:12px;padding:18px;margin-bottom:16px}}
h1{{margin:0 0 8px;font-size:20px}} .meta{{color:#94a3b8;font-size:13px}}
.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:12px}}
.kpi{{background:#0f172a;border:1px solid #334155;border-radius:8px;padding:12px}}
.kpi b{{font-size:22px;display:block;margin-top:4px}}
.ok{{color:#34d399}} .bad{{color:#f87171}} .neutral{{color:#94a3b8}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin-top:10px}}
th,td{{border-bottom:1px solid #334155;padding:8px;text-align:left}}
.badge{{padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600}}
.badge.ok{{background:#064e3b;color:#6ee7b7}} .badge.bad{{background:#7f1d1d;color:#fca5a5}}
.badge.neutral{{background:#334155;color:#cbd5e1}} .empty{{color:#64748b;text-align:center}}
</style></head><body><div class="wrap">
<div class="card">
  <h1>dfm-guard 改板前后 DFM 差异报告 <span class="{v_cls}" style="font-size:15px;margin-left:8px">{v_label}</span></h1>
  <div class="meta">改板前: <code>{html.escape(report.before_path)}</code> ({d['board']['before']['width_mm']}×{d['board']['before']['height_mm']} mm)
  → 改板后: <code>{html.escape(report.after_path)}</code> ({d['board']['after']['width_mm']}×{d['board']['after']['height_mm']} mm)</div>
  <div class="grid">
    <div class="kpi">改板前违例<b>{s['before']['total']} (致命 {s['before']['fatal']})</b></div>
    <div class="kpi">改板后违例<b>{s['after']['total']} (致命 {s['after']['fatal']})</b></div>
    <div class="kpi">已解决<b class="ok">-{s['resolved_count']}</b></div>
    <div class="kpi">新增回归<b class="{'bad' if s['introduced_count'] else 'ok'}">+{s['introduced_count']} (致命 {s['introduced_fatal_count']})</b></div>
  </div>
</div>
<div class="card"><h3>新增回归 ({s['introduced_count']})</h3><table><tr><th>状态</th><th>规则</th><th>对象</th><th>说明</th></tr>{_rows(d['introduced'], '新增', 'bad')}</table></div>
<div class="card"><h3>已解决 ({s['resolved_count']})</h3><table><tr><th>状态</th><th>规则</th><th>对象</th><th>说明</th></tr>{_rows(d['resolved'], '已解决', 'ok')}</table></div>
<div class="card"><h3>持续存在 ({s['persisting_count']})</h3><table><tr><th>状态</th><th>规则</th><th>对象</th><th>说明</th></tr>{_rows(d['persisting'], '未改', 'neutral')}</table></div>
</div></body></html>"""
    p.write_text(doc, encoding="utf-8")
    return p
