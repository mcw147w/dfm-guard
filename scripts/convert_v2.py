"""raw_v2 -> extracted.json（正确版）。

焊盘外形格式: [类型, 宽, 高, 旋转]  单位 mil
  类型: RECT / CIRCLE / OVAL / OBROUND / POLYGON ...
孔格式: [类型, 主尺寸, 副尺寸] 单位 mil
  SLOT 表示槽孔（需要额外处理，先按长径近似）
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]

MIL = 0.0254
BOARD_W, BOARD_H = 96.52, 49.53  # 官方文档值


def layer_name(n):
    if n == 1:
        return "top"
    if n == 2:
        return "bottom"
    return f"inner_{n}"


def parse_pad_shape(ps):
    """-> (shape, w_mm, h_mm, rot_deg)"""
    if not isinstance(ps, (list, tuple)) or len(ps) < 2:
        return "rect", None, None, 0.0
    tag = str(ps[0]).upper()
    w = float(ps[1]) * MIL if ps[1] is not None else None
    h = float(ps[2]) * MIL if len(ps) > 2 and ps[2] is not None else w
    rot = float(ps[3]) if len(ps) > 3 and ps[3] is not None else 0.0
    if "CIRCLE" in tag or "ROUND" in tag:
        return "circle", w, w, rot
    if "OVAL" in tag or "OBROUND" in tag or "CAPSULE" in tag:
        return "obround", w, h, rot
    if "POLYGON" in tag:
        return "polygon", w, h, rot
    return "rect", w, h, rot


def parse_hole(hl):
    """-> (is_tht, drill_mm)"""
    if not isinstance(hl, (list, tuple)) or len(hl) < 2:
        return False, None
    tag = str(hl[0]).upper()
    # SLOT 用第一尺寸近似为槽长，换算直径时取短边
    if "SLOT" in tag:
        dims = [float(x) * MIL for x in hl[1:] if x is not None]
        return True, (min(dims) if dims else None)
    d = float(hl[1]) * MIL if hl[1] is not None else None
    return True, d


def main():
    raw = json.loads((ROOT / "cases/official/raw_v2.json").read_text(encoding="utf-8"))

    pads, skipped, shape_stats = [], 0, {}
    for i, p in enumerate(raw["pads"]):
        x, y = p.get("x"), p.get("y")
        shape, w, h, _rot_from_shape = parse_pad_shape(p.get("padShape"))
        if x is None or y is None or w is None:
            skipped += 1
            continue
        is_tht, drill = parse_hole(p.get("hole"))
        shape_stats[shape] = shape_stats.get(shape, 0) + 1
        pads.append({
            "id": p.get("id") or f"PAD_{i}",
            "net": p.get("net") or "",
            "x": round(float(x) * MIL, 4),
            "y": round(float(y) * MIL + BOARD_H, 4),
            "w": round(w, 4),
            "h": round(h, 4),
            "shape": shape,
            "rot": float(p.get("rotation") or 0),
            "layer": layer_name(p.get("layer") if isinstance(p.get("layer"), int) else 1),
            "is_smd": not is_tht,
            "paste": not is_tht,
        })

    vias, vskip = [], 0
    for i, v in enumerate(raw["vias"]):
        x, y = v.get("x"), v.get("y")
        hd = v.get("holeDiameter")
        drill = float(hd) * MIL if hd is not None else None
        dia = v.get("diameter")
        if None in (x, y, drill, dia):
            vskip += 1
            continue
        vias.append({
            "id": v.get("id") or f"VIA_{i}",
            "net": v.get("net") or "",
            "x": round(float(x) * MIL, 4),
            "y": round(float(y) * MIL + BOARD_H, 4),
            "drill": round(drill, 4),
            "pad": round(float(dia) * MIL, 4),
        })

    tracks, tskip = [], 0
    for i, l in enumerate(raw["lines"]):
        vals = [l.get(k) for k in ("x1", "y1", "x2", "y2", "width")]
        if any(x is None for x in vals):
            tskip += 1
            continue
        tracks.append({
            "id": l.get("id") or f"TRK_{i}",
            "net": l.get("net") or "",
            "width": round(float(l["width"]) * MIL, 4),
            "pts": [[round(float(l["x1"]) * MIL, 4), round(float(l["y1"]) * MIL + BOARD_H, 4)],
                    [round(float(l["x2"]) * MIL, 4), round(float(l["y2"]) * MIL + BOARD_H, 4)]],
            "layer": layer_name(l.get("layer") if isinstance(l.get("layer"), int) else 1),
        })

    nets = {}
    for o in pads + vias + tracks:
        if o["net"]:
            nets[o["net"]] = nets.get(o["net"], 0) + 1

    out = {
        "_comment": "官方参考板 prompt-badge-4layer，经 lceda-pro invoke + eda.pcb_Primitive* "
                    "真实提取。焊盘外形来自 getState_Pad()，孔来自 getState_Hole()。"
                    "原始单位 mil，已换算 mm；y 轴已翻转为左下原点。",
        "board": {
            "width": BOARD_W, "height": BOARD_H,
            "layer_stack": ["L1", "In1_GND", "In2_5V", "L4"],
            "is_panel": False, "vcut_enabled": False,
        },
        "pads": pads, "vias": vias, "tracks": tracks,
        "silks": [], "nets": nets,
    }

    dst = ROOT / "cases/official/extracted.json"
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"焊盘 {len(pads)}（跳过 {skipped}）")
    print(f"过孔 {len(vias)}（跳过 {vskip}）")
    print(f"走线 {len(tracks)}（跳过 {tskip}）")
    print(f"网络 {len(nets)}  空网焊盘 {sum(1 for p in pads if not p['net'])}")
    print(f"形状分布 {shape_stats}")
    ws = sorted(p["w"] for p in pads)
    print(f"焊盘宽度 min/med/max: {ws[0]:.3f} / {ws[len(ws)//2]:.3f} / {ws[-1]:.3f} mm")


if __name__ == "__main__":
    main()
