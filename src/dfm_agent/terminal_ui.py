"""终端 TUI 界面：零依赖，纯 ANSI 渲染。

为什么做终端而不是 Web：
  1. 工程师日常就在终端里，dfm-guard 本来就跑在命令行
  2. 零依赖：CI 环境没有浏览器，但有终端
  3. 不用起服务、不用开端口，一条命令就出界面

设计原则：
  - 只用 ANSI 转义序列，不引入 rich/textual
  - 自动检测是否支持颜色（管道输出时降级为纯文本）
  - 中文宽度按 2 列计算，保证表格对齐
"""

from __future__ import annotations

import os
import sys
import unicodedata
from typing import Any

# --------------------------------------------------------------------------
# 颜色与终端能力
# --------------------------------------------------------------------------
class C:
    """ANSI 颜色码。"""

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    BG_RED = "\033[41m"
    BG_GREEN = "\033[42m"
    BG_YELLOW = "\033[43m"
    BG_BLUE = "\033[44m"


def supports_color(stream=None) -> bool:
    """判断终端是否支持颜色。

    NO_COLOR 环境变量存在则禁用（通用约定）；
    非 TTY（如管道、重定向）默认禁用。
    """
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("DFM_FORCE_COLOR"):
        return True
    s = stream if stream is not None else sys.stdout
    try:
        return bool(s.isatty())
    except Exception:
        return False


def disp_width(text: str) -> int:
    """显示宽度：东亚宽字符按 2 列算。"""
    w = 0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 2
        elif unicodedata.combining(ch):
            w += 0
        else:
            w += 1
    return w


def pad(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐/截断。"""
    cur = disp_width(text)
    if cur > width:
        # 按宽度截断
        out = ""
        w = 0
        for ch in text:
            cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
            if w + cw > width:
                break
            out += ch
            w += cw
        return out + " " * (width - w)
    gap = width - cur
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


class Term:
    """把带颜色标记的文本渲染成实际输出（或纯文本）。"""

    def __init__(self, color: bool | None = None):
        self.color = supports_color() if color is None else color

    def paint(self, text: str, *codes: str) -> str:
        if not self.color:
            return text
        return "".join(codes) + text + C.RESET

    # 常用语义色
    def fatal(self, t: str) -> str:
        return self.paint(t, C.BOLD, C.RED)

    def cost(self, t: str) -> str:
        return self.paint(t, C.YELLOW)

    def ok(self, t: str) -> str:
        return self.paint(t, C.GREEN)

    def dim(self, t: str) -> str:
        return self.paint(t, C.DIM)

    def bold(self, t: str) -> str:
        return self.paint(t, C.BOLD)

    def head(self, t: str) -> str:
        return self.paint(t, C.BOLD, C.CYAN)


# --------------------------------------------------------------------------
# 组件
# --------------------------------------------------------------------------
def hr(width: int = 72, ch: str = "─", term: Term | None = None) -> str:
    raw = ch * width
    return term.dim(raw) if term else raw


def box(lines: list[str], width: int = 72, title: str = "",
        term: Term | None = None) -> list[str]:
    """画一个带标题的框。lines 里的内容不做宽度校验（调用方保证）。"""
    term = term or Term()
    out = []
    top = "┌" + "─" * (width - 2) + "┐"
    if title:
        t = f" {title} "
        tw = disp_width(t)
        if tw < width - 4:
            top = "┌" + t + "─" * (width - 2 - tw) + "┐"
    out.append(term.head(top) if title else term.dim(top))
    for ln in lines:
        w = disp_width(ln)
        padn = max(0, width - 2 - w)
        out.append("│" + ln + " " * padn + "│")
    out.append(term.dim("└" + "─" * (width - 2) + "┘"))
    return out


def severity_badge(sev: str, term: Term) -> str:
    if sev == "fatal":
        return term.paint(" 致命 ", C.BG_RED, C.WHITE, C.BOLD)
    if sev == "cost":
        return term.paint(" 加价 ", C.BG_YELLOW, C.BOLD)
    return term.paint(" 拖延 ", C.BG_BLUE, C.WHITE)


def bar(count: int, total: int, width: int = 24, term: Term | None = None,
        ch: str = "█") -> str:
    """比例条。"""
    term = term or Term()
    if total <= 0:
        return term.dim("─" * width)
    n = max(0, min(width, round(width * count / total)))
    return ch * n + term.dim("░" * (width - n))


# --------------------------------------------------------------------------
# 主界面
# --------------------------------------------------------------------------
def render_panel_plan(board_w: float, board_h: float, result, spec,
                      cost: dict | None = None,
                      qty_cmp: dict | None = None,
                      dfm_check=None,
                      top_plans: list | None = None,
                      term: Term | None = None,
                      width: int = 72) -> str:
    """渲染拼板方案：ASCII 拼板图 + 数字。

    Args:
        board_w/h: 单板尺寸 mm
        result: panelize.PackingResult
        spec: panelize.PanelSpec
        cost: panelize.panel_cost() 结果
        qty_cmp: panelize.compare_max_vs_qty() 结果
    """
    term = term or Term()
    out: list[str] = []
    out.append("")
    out.append(term.head("  ╔══════════════════════════════════════════════════╗"))
    out.append(term.head("  ║        dfm-guard · 拼板编排求解                   ║"))
    out.append(term.head("  ╚══════════════════════════════════════════════════╝"))
    out.append("")

    out.append(term.bold("  【输入】"))
    out.append(f"    单板 {board_w:.2f} × {board_h:.2f} mm")
    out.append(f"    拼板上限 {spec.max_w:.0f} × {spec.max_h:.0f} mm   "
               f"工艺边 {spec.rail:.1f} mm   间距 {spec.spacing:.1f} mm")
    out.append(f"    分离方式 {spec.cut.value.upper()}")
    out.append("")

    if not result.ok:
        out.append(term.fatal(f"  ✗ 无法拼板：{result.reason}"))
        out.append("")
        return "\n".join(out)

    out.append(term.bold("  【最优排布】"))
    out.append(f"    {result.total} 块/拼板   "
               f"{result.row_count} 行 × 最多 {result.max_cols} 列")
    out.append(f"    实际拼板 {result.panel_w:.2f} × {result.panel_h:.2f} mm")
    out.append(f"    材料利用率 {term.bold(f'{result.utilization*100:.1f}%')}   "
               f"可用区利用率 {result.usable_utilization*100:.1f}%")
    out.append("")

    # ---- ASCII 拼板图 ----
    out.append(term.bold("  【拼板示意】"))
    out.append(term.dim(f"    ┌{'─' * 34}┐  ← 工艺边 {spec.rail:.0f}mm"))
    for row in result.rows:
        cells = []
        for _ in range(row.count):
            tag = "▭" if not row.rotated else "▯"
            cells.append(tag)
        line = "  ".join(cells)
        out.append("    │ " + pad(line, 30) + " │")
    out.append(term.dim(f"    └{'─' * 34}┘"))
    out.append(term.dim("    ▭ 正常朝向   ▯ 旋转 90°"))
    out.append("")

    # ---- 成本 ----
    if cost and cost.get("ok"):
        out.append(term.bold("  【成本】"))
        out.append(f"    需要拼板 {cost['panels_needed']} 块  "
                   f"共产 {cost['produced']} 片（余 {cost['surplus']} 片）")
        out.append(f"    用料 {cost['panel_area_m2']*1e4:.0f} cm²   "
                   f"浪费 {cost['waste_area_m2']*1e4:.0f} cm²")
        out.append("    料费 " + term.bold(f"¥{cost['cost_actual']:.2f}"))
        out.append("")

    # ---- 按量优化对比 ----
    if qty_cmp and qty_cmp.get("saving_cny", 0) > 0:
        qo = qty_cmp["qty_optimized"]
        out.append(term.paint(
            f"  💰 按订单量优化可省 ¥{qty_cmp['saving_cny']}"
            f"（{qty_cmp['saving_pct']}%）", C.GREEN))
        out.append(f"    改用 {qo['rows']}行×{qo['cols']}列 = {qo['per_panel']}块/拼板 "
                   f"× {qo['panels']}块 = {qo['produced']}片（余 {qo['surplus']}）")
        out.append("")

    # ---- DFM × 拼板联动预检 ----
    if dfm_check is not None:
        out.append(term.bold("  【DFM × 拼板联动预检】"))
        if not dfm_check.stamp_safe:
            out.append(term.fatal("    ⛔ 板边存在 <0.20mm 露铜风险（V-CUT 与邮票孔均不安全）"))
        elif not dfm_check.vcut_safe:
            out.append(term.cost(
                "    ⚠ V-CUT 存在工艺冲突，推荐切换为 STAMP（邮票孔 1.6mm）"
            ))
        elif dfm_check.geometry_checked:
            out.append(term.ok("    ✅ 板边几何与外框尺寸均满足 V-CUT 工艺要求"))
        for note in dfm_check.notes:
            out.append("    · " + note)
        for c in dfm_check.conflicts[:5]:
            out.append(term.dim(
                f"      - [{c.kind}] {c.object_id} 距 {c.edge} 边 "
                f"{c.distance_mm:.3f}mm < 限值 {c.limit_mm:.2f}mm"
            ))
        if len(dfm_check.conflicts) > 5:
            out.append(term.dim(f"      … 另有 {len(dfm_check.conflicts) - 5} 处板边冲突"))
        out.append("")

    # ---- TOP-3 候选方案对比 ----
    if top_plans:
        out.append(term.bold("  【TOP-3 候选方案对比（含 100×100mm 特价框评估）】"))
        for idx, p in enumerate(top_plans, 1):
            star = term.ok("★ 推荐") if p.recommended else term.dim(f"#{idx}")
            box_tag = " [≤100×100]" if p.within_100x100 else ""
            safe_tag = "" if p.dfm_safe else " [⚠工艺风险]"
            rot_tag = " (混排)" if p.mixed_rotation else (" (旋转90°)" if p.rotated else "")
            out.append(
                f"    {star} {term.bold(p.title)}{box_tag}{safe_tag}"
            )
            out.append(
                f"       {p.cut.upper()} (间距 {p.spacing_mm:.1f}mm) | "
                f"{p.rows}行×{p.cols}列{rot_tag} = {p.per_panel}片/板 × {p.panels_needed}板 "
                f"= {p.produced}片"
            )
            out.append(
                f"       拼板 {p.panel_w:.1f}×{p.panel_h:.1f}mm | "
                f"利用率 {p.utilization*100:.1f}% | "
                f"料费 ¥{p.total_cost_cny:.2f} (均摊 ¥{p.unit_cost_cny:.2f}/片)"
            )
            if p.reason:
                out.append(term.dim(f"       理由：{p.reason}"))
        out.append("")

    out.append(term.dim("  拼板参数已符合嘉立创官方约束；实际下单前请复核工艺边与 V-CUT 间距。"))
    out.append("")
    return "\n".join(out)


def render_dashboard(result, clusters=None, cost=None,
                     term: Term | None = None,
                     width: int = 72) -> str:
    """渲染扫描结果仪表盘。

    Args:
        result: ScanResult
        clusters: 可选，clustering.Cluster 列表
        cost: 可选，cost.CostEstimate
        term: Term 实例
    """
    term = term or Term()
    out: list[str] = []
    s = result.by_severity()
    total = len(result.violations)

    # ---- 标题 ----
    out.append("")
    out.append(term.head("  ╔══════════════════════════════════════════════════╗"))
    out.append(term.head("  ║        dfm-guard · 板厂工艺合规检查               ║"))
    out.append(term.head("  ╚══════════════════════════════════════════════════╝"))
    out.append("")

    # ---- 概览 ----
    geo = result.geometry_stats
    out.append(term.bold("  【几何概览】"))
    out.append(f"    焊盘 {geo.get('pads',0):<6} 过孔 {geo.get('vias',0):<6} "
               f"走线 {geo.get('tracks',0):<7} 网络 {geo.get('nets',0)}")
    out.append(f"    扫描耗时 {term.dim(str(result.elapsed_ms) + ' ms')}")
    out.append("")

    # ---- 结果 ----
    out.append(term.bold("  【检查结果】"))
    if total == 0:
        out.append(term.ok("    ✅ 本次已检查的规则未发现违例"))
    else:
        rows = [
            ("致命（会报废）", s["fatal"], term.fatal),
            ("加价（能做过贵）", s["cost"], term.cost),
            ("拖延（需确认）", s.get("delay", 0), lambda t: term.paint(t, C.BLUE)),
        ]
        for label, cnt, colorize in rows:
            b = bar(cnt, max(total, 1), 20, term)
            out.append(f"    {pad(label, 16)} {colorize(pad(str(cnt), 4, 'right'))}  {b}")
    out.append("")

    # ---- 聚类 ----
    if clusters:
        out.append(term.bold(f"  【告警聚类】{total} 条 → {len(clusters)} 组"))
        out.append(term.dim("    （同一组代表同一根因，改一处可解一片）"))
        out.append("")
        shown = clusters[:8]
        out.append("    " + term.dim(pad("规则", 22) + pad("数量", 6) +
                                     pad("实测值", 20) + "建议"))
        out.append("    " + term.dim("─" * (width - 6)))
        for c in shown:
            sev = severity_badge(c.severity, term)
            line = "    " + pad(c.rule_id, 22) + pad(f"×{c.count}", 6) + \
                   pad(c.measured_span, 20)
            out.append(line + sev)
            out.append(term.dim("      └ " + c.action[:60]))
        if len(clusters) > len(shown):
            out.append(term.dim(f"    … 另有 {len(clusters)-len(shown)} 组"))
        out.append("")

    # ---- 成本 ----
    if cost is not None:
        out.append(term.bold("  【成本影响】"))
        total_line = (f"    板费 ¥{cost.board_cost_cny:.2f}  "
                      f"表面处理 ¥{cost.finish_cost_cny:.2f}  "
                      f"合计 {term.bold(f'¥{cost.total_cny:.2f}')}")
        out.append(total_line)
        if cost.avoidable_rework_cny:
            out.append(term.paint(
                f"    ⚠ 返工风险 ¥{cost.avoidable_rework_cny:.0f}"
                f"（{s['fatal']} 条致命项，一次改版成本远超板费）",
                C.YELLOW))
        out.append("")

    # ---- 结论 ----
    out.append(term.dim("  " + "─" * (width - 4)))
    if s["fatal"]:
        out.append(term.fatal(f"  ⛔ 存在 {s['fatal']} 条致命违例，不建议直接下单"))
    elif total:
        out.append(term.cost(f"  ⚠ 已检查项无致命违例，另有 {total} 条加价/拖延项待确认"))
    else:
        out.append(term.ok("  ✅ 已检查项全部通过"))
    out.append(term.dim("  结论仅覆盖已实现的几何工艺规则；不含电气/阻抗/载流/热/装配。"))
    out.append("")
    return "\n".join(out)
