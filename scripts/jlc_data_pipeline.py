"""dfm-guard 嘉立创数据清洗与边界对抗样本生成流水线（零外部依赖）。

用法：
  1. 生成 5 组边界对抗样本：
     python scripts/jlc_data_pipeline.py --gen-adversarial --out cases/adversarial
  2. 清洗本地批量 extracted.json 并输出分层清单与审计报告：
     python scripts/jlc_data_pipeline.py --clean-dir data/raw_extracted --out data/cleaned

与原始草稿相比的仓库兼容修正：
  - 把 F.Cu / B.Cu / Top Layer / 0 / 2 等层名归一化为 top / bottom，
    否则 Geometry.from_dict 不认这些焊盘，扫描会以零焊盘假绿通过；
  - 按“声明层数 / 已用铜层 / 合理 layer_stack”重建 layer_stack，
    避免 .epcb2 模板层表把 2 层板写成 34 层；
  - 单位换算覆盖焊盘、过孔、走线、区域、丝印与板框，而不只是板宽高；
  - 拓扑指纹纳入焊盘/过孔/走线/区域/丝印的全量摘要与数量，
    避免只差一笔走线、一块铺铜填充或一处位号丝印的缺陷变体被误去重；
  - `variants/` 下的策展缺陷样本永不参与拓扑去重：项目级缺陷
    （如缺层 Gerber、缺 GBS）可能与基线 PCB 几何完全一致，不能被误删。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

UNIT_TO_MM = {"mm": 1.0, "mil": 0.0254, "inch": 25.4, "in": 25.4, "um": 0.001}

_LAYER_ALIASES = {
    "top": "top",
    "f.cu": "top",
    "toplayer": "top",
    "top_layer": "top",
    "top layer": "top",
    "l1": "top",
    "0": "top",
    "1": "top",
    "bottom": "bottom",
    "b.cu": "bottom",
    "bottomlayer": "bottom",
    "bottom_layer": "bottom",
    "bottom layer": "bottom",
    "l2": "bottom",
    "2": "bottom",
    "multi": "multi",
    "multi_layer": "multi",
    "multilayer": "multi",
    "all": "multi",
    "through": "multi",
    "top_silk": "top_silk",
    "f.silks": "top_silk",
    "f.silkscreen": "top_silk",
    "topsilk": "top_silk",
    "top_overlay": "top_silk",
    "3": "top_silk",
    "bottom_silk": "bottom_silk",
    "b.silks": "bottom_silk",
    "b.silkscreen": "bottom_silk",
    "bottomsilk": "bottom_silk",
    "bottom_overlay": "bottom_silk",
    "4": "bottom_silk",
}


def _to_mm(val: Any, unit: str = "mm") -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return 0.0
    return round(v * UNIT_TO_MM.get(str(unit).lower(), 1.0), 4)


def _canon_layer(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "top"
    if isinstance(value, (int, float)) and float(value).is_integer():
        n = int(value)
        if n in (0, 1):
            return "top"
        if n == 2:
            return "bottom"
        if n == 3:
            return "top_silk"
        if n == 4:
            return "bottom_silk"
        if n < 0:
            return "top"
        return f"inner_{n}"
    s = str(value).strip().lower()
    if s in _LAYER_ALIASES:
        return _LAYER_ALIASES[s]
    s2 = s.replace("-", "_").replace(" ", "_")
    if s2 in _LAYER_ALIASES:
        return _LAYER_ALIASES[s2]
    if "top" in s2 and "silk" in s2:
        return "top_silk"
    if "bottom" in s2 and "silk" in s2:
        return "bottom_silk"
    if s2.startswith("inner") or s2.startswith("in"):
        return s2
    return s2 or "top"


def _layer_num(layer: str) -> int | None:
    if layer == "top":
        return 1
    if layer == "bottom":
        return 2
    m = re.fullmatch(r"inner_(\d+)", layer)
    if m:
        return int(m.group(1))
    return None


def _layer_count(board: dict[str, Any], used: set[int]) -> int:
    declared = board.get("layers")
    try:
        declared_n = int(declared) if declared is not None else 0
    except (TypeError, ValueError):
        declared_n = 0
    stack = board.get("layer_stack") or []
    stack_n = len(stack) if isinstance(stack, list) and 2 <= len(stack) <= 32 else 0
    # 内层 ID 是物理层号（如 Inner1=15/Inner2=16），不能拿 max(id) 当层数；
    # 按 top/bottom + 实际用到的不同内层数统计，否则 4 层板会被算成 16 层。
    inner_used = {n for n in used if n > 2}
    used_n = (1 if 1 in used else 0) + (1 if 2 in used else 0) + len(inner_used)
    return max(2, declared_n, stack_n, used_n)


def _convert_point(pt: Any, unit: str) -> list[float] | None:
    try:
        return [_to_mm(pt[0], unit), _to_mm(pt[1], unit)]
    except (TypeError, IndexError, KeyError):
        return None


def _normalize_geometry(raw: dict[str, Any]) -> dict[str, Any]:
    unit = str(raw.get("unit", "mm"))
    board = raw.get("board")
    if not isinstance(board, dict):
        raise ValueError("missing_board_schema")

    if "thickness" in board and "thickness_mm" not in board:
        board["thickness_mm"] = _to_mm(board["thickness"], unit)
    if "thickness_mm" in board:
        try:
            board["thickness_mm"] = round(float(board["thickness_mm"]), 4)
        except (TypeError, ValueError):
            board.pop("thickness_mm", None)
    board["width"] = _to_mm(board.get("width", 0.0), unit)
    board["height"] = _to_mm(board.get("height", 0.0), unit)
    if board.get("outline"):
        board["outline"] = [
            p for p in (_convert_point(pt, unit) for pt in board["outline"]) if p
        ]

    pads = []
    for p in raw.get("pads") or []:
        if not isinstance(p, dict):
            continue
        q = dict(p)
        for k in ("x", "y", "w", "h", "rot", "hole_diameter", "hole_length"):
            if q.get(k) is not None:
                q[k] = _to_mm(q[k], unit)
        if q.get("points"):
            q["points"] = [
                pt for pt in (_convert_point(x, unit) for x in q["points"]) if pt
            ]
        q["layer"] = _canon_layer(q.get("layer"))
        pads.append(q)

    vias = []
    for v in raw.get("vias") or []:
        if not isinstance(v, dict):
            continue
        q = dict(v)
        for k in ("x", "y", "drill", "pad"):
            if q.get(k) is not None:
                q[k] = _to_mm(q[k], unit)
        vias.append(q)

    tracks = []
    for t in raw.get("tracks") or []:
        if not isinstance(t, dict):
            continue
        q = dict(t)
        if q.get("width") is not None:
            q["width"] = _to_mm(q["width"], unit)
        pts = q.get("pts") or q.get("points") or []
        q["pts"] = [pt for pt in (_convert_point(x, unit) for x in pts) if pt]
        q["layer"] = _canon_layer(q.get("layer"))
        tracks.append(q)

    zones = []
    for z in raw.get("zones") or []:
        if not isinstance(z, dict):
            continue
        q = dict(z)
        q["pts"] = [
            pt for pt in (_convert_point(x, unit) for x in (q.get("pts") or [])) if pt
        ]
        q["layer"] = _canon_layer(q.get("layer"))
        zones.append(q)

    silks = []
    for s in raw.get("silks") or []:
        if not isinstance(s, dict):
            continue
        q = dict(s)
        for k in ("x", "y", "w", "h", "stroke"):
            if q.get(k) is not None:
                q[k] = _to_mm(q[k], unit)
        if q.get("pts"):
            q["pts"] = [pt for pt in (_convert_point(x, unit) for x in q["pts"]) if pt]
        q["layer"] = _canon_layer(q.get("layer") or "top_silk")
        if "silk" not in q["layer"]:
            q["layer"] = "top_silk"
        silks.append(q)

    used: set[int] = set()
    for item in [*pads, *tracks, *zones]:
        n = _layer_num(str(item.get("layer", "")))
        if n:
            used.add(n)
    n_layers = _layer_count(board, used)
    board["layers"] = n_layers
    board["layer_stack"] = [f"L{i}" for i in range(1, n_layers + 1)]

    raw["source_unit"] = unit
    raw["unit"] = "mm"
    raw["board"] = board
    raw["pads"] = pads
    raw["vias"] = vias
    raw["tracks"] = tracks
    raw["zones"] = zones
    raw["silks"] = silks

    shift = _repair_origin(raw)
    if shift:
        board["_origin_shift_mm"] = shift
        board["_origin_normalized"] = True
    return raw


def _copper_bbox(geo: dict[str, Any]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for p in geo.get("pads") or []:
        try:
            x, y = float(p["x"]), float(p["y"])
            w, h = float(p.get("w", 0.0)), float(p.get("h", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        xs.extend((x - w / 2, x + w / 2))
        ys.extend((y - h / 2, y + h / 2))
    for v in geo.get("vias") or []:
        try:
            x, y, d = float(v["x"]), float(v["y"]), float(v.get("pad", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        xs.extend((x - d / 2, x + d / 2))
        ys.extend((y - d / 2, y + d / 2))
    for t in geo.get("tracks") or []:
        for pt in t.get("pts") or []:
            try:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
            except (TypeError, IndexError, ValueError):
                continue
    for z in geo.get("zones") or []:
        for pt in z.get("pts") or []:
            try:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
            except (TypeError, IndexError, ValueError):
                continue
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _axis_origin_shift(lo: float, hi: float, size: float) -> float:
    """把整体落在板外的坐标轴搬回 [0, size]；几何比板大时不动，避免掩盖真违例。"""
    eps = 1e-6
    if size <= 0 or hi - lo > size + eps:
        return 0.0
    if lo >= -eps and hi <= size + eps:
        return 0.0
    if hi <= eps and lo >= -size - eps:
        return size
    if lo < -eps and hi <= size + eps:
        return -lo
    if hi > size + eps and lo >= -eps:
        return size - hi
    return size / 2 - (lo + hi) / 2


def _repair_origin(geo: dict[str, Any]) -> list[float] | None:
    board = geo.get("board") or {}
    bbox = _copper_bbox(geo)
    if bbox is None:
        return None
    lo_x, lo_y, hi_x, hi_y = bbox
    dx = _axis_origin_shift(lo_x, hi_x, float(board.get("width", 0.0)))
    dy = _axis_origin_shift(lo_y, hi_y, float(board.get("height", 0.0)))
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return None

    def _move(pt: list[float]) -> list[float]:
        return [round(float(pt[0]) + dx, 4), round(float(pt[1]) + dy, 4)]

    for p in geo.get("pads") or []:
        p["x"] = round(float(p.get("x", 0.0)) + dx, 4)
        p["y"] = round(float(p.get("y", 0.0)) + dy, 4)
        if p.get("points"):
            p["points"] = [_move(pt) for pt in p["points"]]
    for v in geo.get("vias") or []:
        v["x"] = round(float(v.get("x", 0.0)) + dx, 4)
        v["y"] = round(float(v.get("y", 0.0)) + dy, 4)
    for t in geo.get("tracks") or []:
        t["pts"] = [_move(pt) for pt in t.get("pts") or []]
    for z in geo.get("zones") or []:
        z["pts"] = [_move(pt) for pt in z.get("pts") or []]
        if z.get("holes"):
            z["holes"] = [
                [_move(pt) for pt in hole] for hole in z["holes"]
            ]
    for s in geo.get("silks") or []:
        s["x"] = round(float(s.get("x", 0.0)) + dx, 4)
        s["y"] = round(float(s.get("y", 0.0)) + dy, 4)
        if s.get("pts"):
            s["pts"] = [_move(pt) for pt in s["pts"]]
    return [round(dx, 4), round(dy, 4)]


def _topology_fingerprint(geo: dict[str, Any]) -> str:
    """结合板框、各图元完整分布与关键几何摘要生成确定性指纹。

    之前只截取 tracks[:800]/zones[:200] 且完全忽略 silks，导致
    “只差一笔走线/一块铺铜填充/一处位号丝印”的缺陷变体被当成重复样本误删。
    现在 pads/vias/tracks/zones/silks 全量参与摘要，并显式记录数量。
    """
    board = geo.get("board", {})
    bw = round(float(board.get("width", 0.0)), 2)
    bh = round(float(board.get("height", 0.0)), 2)
    layers = int(board.get("layers", 2))
    thickness = round(float(board.get("thickness_mm", 1.6)), 2)
    outline_kind = "arc" if board.get("has_arc_outline") else "rect"
    pads = sorted(
        (
            round(float(p.get("x", 0)), 2),
            round(float(p.get("y", 0)), 2),
            round(float(p.get("w", 0)), 2),
            round(float(p.get("h", 0)), 2),
            str(p.get("layer", "top")),
            round(float(p.get("rot", 0)), 2),
            round(float(p.get("solder_expansion_mm") or 0), 4),
            round(float(p.get("paste_expansion_mm") or 0), 4),
        )
        for p in geo.get("pads", [])
    )
    vias = sorted(
        (round(float(v.get("x", 0)), 2), round(float(v.get("y", 0)), 2),
         round(float(v.get("drill", 0)), 2))
        for v in geo.get("vias", [])
    )
    tracks = sorted(
        (
            round(float(t.get("width", 0)), 2),
            str(t.get("layer", "top")),
            tuple((round(float(pt[0]), 2), round(float(pt[1]), 2)) for pt in t.get("pts", [])),
        )
        for t in geo.get("tracks", [])
    )
    zones = sorted(
        (
            str(z.get("layer", "top")),
            tuple((round(float(pt[0]), 2), round(float(pt[1]), 2)) for pt in z.get("pts", [])),
            tuple(
                tuple((round(float(pt[0]), 2), round(float(pt[1]), 2)) for pt in hole)
                for hole in (z.get("holes") or [])
            ),
        )
        for z in geo.get("zones", [])
    )
    silks = sorted(
        (
            round(float(s.get("x", 0)), 2),
            round(float(s.get("y", 0)), 2),
            round(float(s.get("w", 0)), 2),
            round(float(s.get("h", 0)), 2),
            str(s.get("layer", "top_silk")),
            bool(s.get("is_text", False)),
        )
        for s in geo.get("silks", [])
    )

    def _sig(items: Any) -> str:
        blob = json.dumps(items, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    track_len = round(sum(
        sum(
            math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))
            for a, b in zip(t.get("pts") or [], (t.get("pts") or [])[1:])
        )
        for t in geo.get("tracks", [])
    ), 3)
    zone_area = round(sum(
        abs(sum(
            float(p[0]) * float(q[1]) - float(q[0]) * float(p[1])
            for p, q in zip(z.get("pts") or [], (z.get("pts") or [])[1:] + (z.get("pts") or [])[:1])
        )) / 2.0
        for z in geo.get("zones", [])
    ), 3)
    payload = json.dumps(
        {
            "b": [bw, bh, layers, thickness, outline_kind],
            "n": {
                "pads": len(pads), "vias": len(vias), "tracks": len(tracks),
                "zones": len(zones), "silks": len(silks),
            },
            "d": {
                "pads": _sig(pads), "vias": _sig(vias), "tracks": _sig(tracks),
                "zones": _sig(zones), "silks": _sig(silks),
            },
            "g": {"track_len_mm": track_len, "zone_area_mm2": zone_area},
        },
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _tag_boundaries(geo: dict[str, Any]) -> list[str]:
    """标记高价值 DFM / 拼板边界样本，避免清洗误删。"""
    tags: list[str] = []
    board = geo.get("board", {})
    bw = float(board.get("width", 0.0))
    bh = float(board.get("height", 0.0))
    thick = float(board.get("thickness_mm", 1.6))

    if 98.0 <= max(bw, bh) <= 102.0:
        tags.append("boundary_100x100_special_box")
    if min(bw, bh) <= 15.0:
        tags.append("tiny_subboard_vcut_surcharge")
    if thick < 0.6:
        tags.append("thin_board_no_vcut")
    elif thick <= 0.8:
        tags.append("thin_board_5mm_rail")

    layers_used = {
        str(p.get("layer", "top"))
        for p in [*geo.get("pads", []), *geo.get("tracks", []), *geo.get("zones", [])]
    }
    if "top" in layers_used and "bottom" in layers_used:
        tags.append("double_sided_smt_yinyang_candidate")

    for p in geo.get("pads", []):
        try:
            rx, ry = float(p.get("w", 0.0)) * 0.5, float(p.get("h", 0.0)) * 0.5
            edge_d = min(
                float(p["x"]) - rx,
                bw - (float(p["x"]) + rx),
                float(p["y"]) - ry,
                bh - (float(p["y"]) + ry),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if edge_d < 0.40:
            tags.append("edge_copper_lt_0_40mm_force_stamp")
            break
    return sorted(set(tags))


def _finite_positive(value: Any) -> bool:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0


def clean_dataset(raw_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_dir = out_dir / "samples"
    clean_dir.mkdir(exist_ok=True)
    for stale in clean_dir.glob("*.json"):
        stale.unlink()

    def _is_curated_variant(p: Path, geo: dict[str, Any]) -> bool:
        source_rel = str(geo.get("_source_rel") or p.as_posix())
        return "variants" in {part.lower() for part in Path(source_rel).parts}

    seen_fp: dict[str, str] = {}
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    tag_counter: Counter[str] = Counter()
    layer_counter: Counter[int] = Counter()
    reject_counter: Counter[str] = Counter()
    unit_counter: Counter[str] = Counter()
    origin_repaired = 0
    curated_variants_kept = 0

    files = sorted(raw_dir.rglob("*.json"))
    for fp in files:
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as exc:
            reason = f"json_parse_error:{exc}"
            rejected.append({"file": str(fp), "reason": reason})
            reject_counter["json_parse_error"] += 1
            continue

        if not isinstance(raw, dict) or not isinstance(raw.get("board"), dict):
            rejected.append({"file": str(fp), "reason": "missing_board_schema"})
            reject_counter["missing_board_schema"] += 1
            continue

        try:
            raw = _normalize_geometry(raw)
        except Exception as exc:
            rejected.append({"file": str(fp), "reason": f"normalize_error:{exc}"})
            reject_counter["normalize_error"] += 1
            continue

        board = raw["board"]
        bw = float(board.get("width", 0.0))
        bh = float(board.get("height", 0.0))
        pads = raw.get("pads", [])
        vias = raw.get("vias", [])
        tracks = raw.get("tracks", [])
        zones = raw.get("zones", [])
        unit_counter[str(raw.get("source_unit", "mm"))] += 1

        if not (math.isfinite(bw) and math.isfinite(bh)) or bw <= 0 or bh <= 0:
            rejected.append({"file": str(fp), "reason": "empty_or_invalid_board"})
            reject_counter["empty_or_invalid_board"] += 1
            continue
        if len(pads) + len(vias) + len(tracks) + len(zones) == 0:
            rejected.append({"file": str(fp), "reason": "empty_or_invalid_board"})
            reject_counter["empty_or_invalid_board"] += 1
            continue

        if any(not _finite_positive(p.get("w")) or not _finite_positive(p.get("h")) for p in pads):
            rejected.append({"file": str(fp), "reason": "non_positive_physical_dimension"})
            reject_counter["non_positive_physical_dimension"] += 1
            continue
        if any(not _finite_positive(v.get("drill")) for v in vias):
            rejected.append({"file": str(fp), "reason": "non_positive_physical_dimension"})
            reject_counter["non_positive_physical_dimension"] += 1
            continue
        if any(not _finite_positive(t.get("width")) for t in tracks):
            rejected.append({"file": str(fp), "reason": "non_positive_physical_dimension"})
            reject_counter["non_positive_physical_dimension"] += 1
            continue

        sig = _topology_fingerprint(raw)
        curated_variant = _is_curated_variant(fp, raw)
        if sig in seen_fp and not curated_variant:
            rejected.append({"file": str(fp), "reason": f"duplicate_topology_of:{seen_fp[sig]}"})
            reject_counter["duplicate_topology"] += 1
            continue
        if not curated_variant:
            seen_fp[sig] = fp.name
        else:
            curated_variants_kept += 1

        if board.get("_origin_normalized"):
            origin_repaired += 1
        tags = _tag_boundaries(raw)
        layers = int(board.get("layers", 2))
        split = "adversarial_boundary" if tags else "standard_regression"

        for t in tags:
            tag_counter[t] += 1
        layer_counter[layers] += 1

        dest = clean_dir / f"{sig}_{fp.name}"
        dest.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        accepted.append(
            {
                "id": sig,
                "source": str(fp),
                "output": str(dest),
                "layers": layers,
                "thickness_mm": board.get("thickness_mm"),
                "source_unit": raw.get("source_unit"),
                "pads": len(pads),
                "vias": len(vias),
                "tracks": len(tracks),
                "zones": len(zones),
                "split": split,
                "tags": tags,
            }
        )

    audit = {
        "total_scanned": len(files),
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "retention_rate": round(len(accepted) / max(1, len(files)), 4),
        "layer_distribution": dict(sorted(layer_counter.items())),
        "boundary_tag_distribution": dict(tag_counter),
        "rejection_reason_distribution": dict(reject_counter),
        "source_unit_distribution": dict(unit_counter),
        "origin_repaired_count": origin_repaired,
        "curated_variants_kept": curated_variants_kept,
    }
    (out_dir / "manifest.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in accepted) + "\n",
        encoding="utf-8",
    )
    (out_dir / "rejected_rows.json").write_text(
        json.dumps(rejected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "audit_report.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return audit


def generate_adversarial_cases(out_dir: Path) -> list[str]:
    """生成 5 组高价值临界对抗样本（直接对齐 2026 嘉立创工艺红线）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    cases: dict[str, dict[str, Any]] = {
        "adv_01_edge_copper_039mm": {
            "board": {
                "width": 50.0, "height": 40.0, "layers": 2,
                "layer_stack": ["L1", "L2"], "thickness_mm": 1.6,
            },
            "pads": [{"id": "P_EDGE", "net": "GND", "x": 0.89, "y": 20.0,
                      "w": 1.0, "h": 1.0, "shape": "rect", "layer": "top"}],
            "vias": [], "tracks": [], "zones": [], "silks": [],
            "expected_tag": "edge_copper_lt_0_40mm_force_stamp",
        },
        "adv_02_box_100_1mm_over_special": {
            "board": {
                "width": 100.1, "height": 95.0, "layers": 2,
                "layer_stack": ["L1", "L2"], "thickness_mm": 1.6,
            },
            "pads": [{"id": "P1", "net": "VCC", "x": 10.0, "y": 10.0,
                      "w": 1.0, "h": 1.0, "shape": "rect", "layer": "top"}],
            "vias": [], "tracks": [], "zones": [], "silks": [],
            "expected_tag": "boundary_100x100_special_box",
        },
        "adv_03_thin_04mm_no_vcut": {
            "board": {
                "width": 38.0, "height": 24.0, "layers": 2,
                "layer_stack": ["L1", "L2"], "thickness_mm": 0.4,
            },
            "pads": [{"id": "P1", "net": "SIG", "x": 10.0, "y": 10.0,
                      "w": 0.8, "h": 0.8, "shape": "rect", "layer": "top"}],
            "vias": [], "tracks": [], "zones": [], "silks": [],
            "expected_tag": "thin_board_no_vcut",
        },
        "adv_04_tiny_14mm_vcut_surcharge": {
            "board": {
                "width": 14.0, "height": 25.0, "layers": 2,
                "layer_stack": ["L1", "L2"], "thickness_mm": 1.6,
            },
            "pads": [{"id": "P1", "net": "SDA", "x": 7.0, "y": 12.5,
                      "w": 0.8, "h": 0.8, "shape": "rect", "layer": "top"}],
            "vias": [], "tracks": [], "zones": [], "silks": [],
            "expected_tag": "tiny_subboard_vcut_surcharge",
        },
        "adv_05_qfn_040mm_fine_pitch_yinyang": {
            "board": {
                "width": 45.0, "height": 35.0, "layers": 4,
                "layer_stack": ["L1", "L2", "L3", "L4"], "thickness_mm": 1.6,
            },
            "pads": [
                {"id": f"Q{i}", "net": f"D{i}",
                 "x": round(20.0 + i * 0.40, 3), "y": 18.0,
                 "w": 0.22, "h": 0.80, "shape": "rect", "layer": "top"}
                for i in range(8)
            ] + [
                {"id": "B1", "net": "GND", "x": 22.0, "y": 18.0,
                 "w": 1.2, "h": 1.2, "shape": "rect", "layer": "bottom"},
            ],
            "vias": [], "tracks": [], "zones": [], "silks": [],
            "expected_tag": "double_sided_smt_yinyang_candidate",
        },
    }
    created: list[str] = []
    for name, payload in cases.items():
        case_dir = out_dir / name
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "extracted.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        created.append(str(case_dir / "extracted.json"))
    return created


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen-adversarial", action="store_true")
    ap.add_argument("--clean-dir", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    if args.gen_adversarial:
        files = generate_adversarial_cases(args.out)
        print(f"Generated {len(files)} adversarial cases in {args.out}")
    if args.clean_dir:
        audit = clean_dataset(args.clean_dir, args.out)
        print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
