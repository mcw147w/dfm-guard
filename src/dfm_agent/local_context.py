"""违例局部物理拓扑上下文提取器（为 Agent / 工程师提供语义级改板指导输入）。

纯确定性几何计算（零大模型依赖）：
针对任意 DFM 违例（尤其是 `MANUAL` 转人工或 `fatal` 违例），提取半径 `radius_mm` 内的：
  1. 涉及对象、器件位号（component）与网络敏感类别（差分 / 电源 / 时钟射频 / 普通信号）；
  2. 周边相邻器件与相邻网络列表；
  3. 四向（右 +X / 左 -X / 上 +Y / 下 -Y）到最近异网铜或板边的可用净空余量（mm）；
  4. 工程护栏与面向 Agent 的单句可落地改板建议摘要。
"""

from __future__ import annotations

import math
import re
from typing import Any

from .fixer import via_clearance_guidance
from .models import Geometry, ScanResult, Severity, Violation

_DIFF_RE = re.compile(
    r"(?:^|[_\-\s])(DP|DM|D_P|D_N|USB_D[PMN]|TXP|TXN|RXP|RXN|CAN[HL]|LVDS|DIFF|MDI[0-3][PN])(?:$|[_\-\s])|[_\-][PN]$|[+\-]$",
    re.I,
)
_PWR_RE = re.compile(
    r"(?:^|[_\-\s])(VCC|VDD|VSS|GND|AGND|DGND|PGND|VBAT|VBUS|VIN|VOUT|3V3|3\.3V|5V|12V|24V|PWR)(?:$|[_\-\s0-9])",
    re.I,
)
_CLK_RF_RE = re.compile(
    r"(?:^|[_\-\s])(CLK|SCLK|MCLK|BCLK|XTAL|OSC|HSE|LSE|RF|ANT|SWCLK|SWDIO)(?:$|[_\-\s0-9])",
    re.I,
)


def classify_net_sensitivity(net: str | None) -> str:
    """按网络名确定性分类敏感度：differential / power / clock_rf / signal。"""
    n = (net or "").strip()
    if not n:
        return "unassigned"
    if _DIFF_RE.search(n):
        return "differential"
    if _PWR_RE.search(n):
        return "power"
    if _CLK_RF_RE.search(n):
        return "clock_rf"
    return "signal"


def _pt_xy(pt: Any) -> tuple[float, float]:
    if hasattr(pt, "x") and hasattr(pt, "y"):
        return (float(pt.x), float(pt.y))
    return (float(pt[0]), float(pt[1]))


def _board_bbox(geo: Geometry) -> tuple[float, float, float, float]:
    pts = [_pt_xy(p) for p in (geo.board.outline or [])]
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    w = float(getattr(geo.board, "width", 0.0) or 0.0)
    h = float(getattr(geo.board, "height", 0.0) or 0.0)
    if w > 0 and h > 0:
        return (0.0, 0.0, w, h)
    xs = [p.x for p in geo.pads] + [v.x for v in geo.vias]
    ys = [p.y for p in geo.pads] + [v.y for v in geo.vias]
    if xs and ys:
        return (min(xs), min(ys), max(xs), max(ys))
    return (0.0, 0.0, 100.0, 100.0)


def _index_primitives(geo: Geometry) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    for p in geo.pads:
        idx[p.id] = {
            "id": p.id,
            "kind": "pad",
            "x": float(p.x),
            "y": float(p.y),
            "radius": max(float(p.w), float(p.h)) / 2.0,
            "net": (p.net or "").strip(),
            "component": (p.component or "").strip(),
            "layer": p.layer or "top",
        }
    for v in geo.vias:
        idx[v.id] = {
            "id": v.id,
            "kind": "via",
            "x": float(v.x),
            "y": float(v.y),
            "radius": float(v.pad) / 2.0,
            "net": (v.net or "").strip(),
            "component": "",
            "layer": "all",
        }
    for t in geo.tracks:
        pts = [_pt_xy(pt) for pt in (t.pts or [])]
        if pts:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
        else:
            cx, cy = 0.0, 0.0
        idx[t.id] = {
            "id": t.id,
            "kind": "track",
            "x": cx,
            "y": cy,
            "radius": float(t.width) / 2.0,
            "net": (t.net or "").strip(),
            "component": "",
            "layer": t.layer or "top",
        }
    return idx


def extract_violation_context(
    geo: Geometry,
    violation: Violation,
    *,
    radius_mm: float = 3.0,
) -> dict[str, Any]:
    """为单条违例提取半径 `radius_mm` 内的局部物理拓扑上下文。"""
    prim_idx = _index_primitives(geo)
    involved_objs = [prim_idx[oid] for oid in violation.objects if oid in prim_idx]

    if violation.location is not None:
        cx, cy = _pt_xy(violation.location)
    elif involved_objs:
        cx = sum(o["x"] for o in involved_objs) / len(involved_objs)
        cy = sum(o["y"] for o in involved_objs) / len(involved_objs)
    else:
        minx, miny, maxx, maxy = _board_bbox(geo)
        cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0

    involved_ids = set(violation.objects)
    involved_nets = sorted({o["net"] for o in involved_objs if o["net"]})
    involved_components = sorted({o["component"] for o in involved_objs if o["component"]})
    net_sensitivity = {n: classify_net_sensitivity(n) for n in involved_nets}

    nearby_components: set[str] = set()
    nearby_nets: set[str] = set()

    # 四向可用净空（初始受限于板框边缘与搜索半径）
    minx, miny, maxx, maxy = _board_bbox(geo)
    dir_state: dict[str, dict[str, Any]] = {
        "east": {"label": "右 (+X)", "clearance_mm": min(radius_mm, max(0.0, maxx - cx)), "blocker": "板边 (+X)" if (maxx - cx) < radius_mm else None},
        "west": {"label": "左 (-X)", "clearance_mm": min(radius_mm, max(0.0, cx - minx)), "blocker": "板边 (-X)" if (cx - minx) < radius_mm else None},
        "north": {"label": "上 (+Y)", "clearance_mm": min(radius_mm, max(0.0, maxy - cy)), "blocker": "板边 (+Y)" if (maxy - cy) < radius_mm else None},
        "south": {"label": "下 (-Y)", "clearance_mm": min(radius_mm, max(0.0, cy - miny)), "blocker": "板边 (-Y)" if (cy - miny) < radius_mm else None},
    }

    for oid, obj in prim_idx.items():
        if oid in involved_ids:
            continue
        dx = obj["x"] - cx
        dy = obj["y"] - cy
        dist = math.hypot(dx, dy)
        if dist > radius_mm:
            continue
        if obj["component"]:
            nearby_components.add(obj["component"])
        if obj["net"]:
            nearby_nets.add(obj["net"])

        # 计算从中心沿主轴方向到该邻近对象的净空距离
        edge_dist = max(0.0, dist - obj["radius"])
        if abs(dx) >= abs(dy):
            dkey = "east" if dx >= 0 else "west"
        else:
            dkey = "north" if dy >= 0 else "south"

        if edge_dist < dir_state[dkey]["clearance_mm"]:
            blocker_tag = f"{obj['component'] or obj['id']}({obj['net'] or '空网'})"
            dir_state[dkey]["clearance_mm"] = edge_dist
            dir_state[dkey]["blocker"] = blocker_tag

    directions_list = [
        {
            "key": k,
            "direction": v["label"],
            "clearance_mm": round(float(v["clearance_mm"]), 3),
            "blocker": v["blocker"],
        }
        for k, v in dir_state.items()
    ]
    directions_sorted = sorted(directions_list, key=lambda d: d["clearance_mm"], reverse=True)
    open_dirs = [d for d in directions_sorted if d["clearance_mm"] >= 0.30]
    blocked_dirs = [d for d in directions_sorted if d["clearance_mm"] < 0.30]

    # 生成工程护栏
    guardrails: list[str] = []
    sens_vals = set(net_sensitivity.values())
    if "differential" in sens_vals:
        guardrails.append("涉及差分/高速网络，禁止直接收窄线宽；建议保持等距并向空旷方向整体平移避让。")
    if "power" in sens_vals:
        guardrails.append("涉及电源/地网络，禁止随意收窄载流线宽；优先调整相邻信号线或过孔位置。")
    if "clock_rf" in sens_vals:
        guardrails.append("涉及时钟/射频网络，调整走线或过孔时须保持参考地平面完整。")
    if not guardrails:
        guardrails.append("建议优先向空旷方向微调间距或平移过孔，修改后复扫确认无新增回归。")

    # 面向 Agent 的单句可落地摘要
    subj = (
        f"器件 {'/'.join(involved_components)}（网络 {'/'.join(involved_nets) or '未命名'}）"
        if involved_components
        else f"对象 {', '.join(violation.objects)}（网络 {'/'.join(involved_nets) or '未命名'}）"
    )
    if open_dirs:
        best = open_dirs[0]
        move_advice = f"最空旷方向为{best['direction']}（净空约 {best['clearance_mm']:.2f} mm）"
    else:
        move_advice = "四周 0.30 mm 内均较拥挤，建议局部重排或微调周边器件布局"
    summary = f"{subj}触发 {violation.rule_id}；{move_advice}。{guardrails[0]}"
    if violation.rule_id == "clearance_via_via":
        # 四向净空未证明移动后仍能连通，面板优先显示人工复核步骤。
        guardrails.insert(0, via_clearance_guidance(violation))
        summary = f"{subj}。{guardrails[0]}"

    return {
        "rule_id": violation.rule_id,
        "severity": violation.severity.value,
        "objects": list(violation.objects),
        "location_mm": [round(cx, 3), round(cy, 3)],
        "radius_mm": radius_mm,
        "involved_components": involved_components,
        "involved_nets": involved_nets,
        "net_sensitivity": net_sensitivity,
        "nearby_components": sorted(nearby_components - set(involved_components)),
        "nearby_nets": sorted(nearby_nets - set(involved_nets)),
        "directions": directions_sorted,
        "open_directions": open_dirs,
        "blocked_directions": blocked_dirs,
        "guardrails": guardrails,
        "agent_guidance_summary": summary,
    }


def extract_scan_contexts(
    geo: Geometry,
    scan_result: ScanResult,
    *,
    radius_mm: float = 3.0,
    max_items: int = 10,
    only_fatal_or_manual: bool = False,
) -> list[dict[str, Any]]:
    """批量提取扫描结果中关键违例的局部拓扑上下文。"""
    targets = list(scan_result.violations)
    if only_fatal_or_manual:
        targets = [v for v in targets if v.severity == Severity.MORTAL] or targets
    return [
        extract_violation_context(geo, v, radius_mm=radius_mm)
        for v in targets[:max_items]
    ]
