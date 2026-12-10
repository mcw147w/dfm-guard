"""把任意提取结果转成 dfm_guard 能吃的 extracted.json。

输入：extract_v2.js 的返回值（pads/vias/lines，单位 mil）
输出：cases/<name>/extracted.json（mm，左下原点）
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
MIL = 0.0254


def parse_pad_shape(ps):
    if not isinstance(ps, (list, tuple)) or len(ps) < 2:
        return "rect", None, None
    tag = str(ps[0]).upper()
    w = float(ps[1]) * MIL if ps[1] is not None else None
    h = float(ps[2]) * MIL if len(ps) > 2 and ps[2] is not None else w
    if "CIRCLE" in tag or "ROUND" in tag:
        return "circle", w, w
    if any(t in tag for t in ("OVAL", "OBROUND", "CAPSULE")):
        return "obround", w, h
    if "POLYGON" in tag:
        return "polygon", w, h
    return "rect", w, h


def convert(raw_path: str, out_path: str, layer_count: int = 2):
    raw = json.loads(Path(raw_path).read_text(encoding="utf-8"))

    pads = []
    for i, p in enumerate(raw["pads"]):
        x, y = p.get("x"), p.get("y")
        shape, w, h = parse_pad_shape(p.get("padShape"))
        if x is None or y is None or w is None:
            continue
        hd = p.get("hole")
        is_tht = isinstance(hd, (list, tuple)) and len(hd) >= 2
        pads.append({
            "id": p.get("id") or f"PAD_{i}",
            "net": p.get("net") or "",
            "x": round(x * MIL, 4), "y": round(y * MIL, 4),
            "w": round(w, 4), "h": round(h, 4),
            "shape": shape,
            "rot": float(p.get("rotation") or 0),
            "layer": "top" if p.get("layer") == 1 else "bottom",
            "is_smd": not is_tht, "paste": not is_tht,
        })

    vias = []
    for i, v in enumerate(raw["vias"]):
        x, y = v.get("x"), v.get("y")
        hd, dia = v.get("holeDiameter"), v.get("diameter")
        if None in (x, y, hd, dia):
            continue
        vias.append({
            "id": v.get("id") or f"VIA_{i}", "net": v.get("net") or "",
            "x": round(x * MIL, 4), "y": round(y * MIL, 4),
            "drill": round(hd * MIL, 4), "pad": round(dia * MIL, 4),
        })

    tracks = []
    for i, l in enumerate(raw["lines"]):
        vals = [l.get(k) for k in ("x1", "y1", "x2", "y2", "width")]
        if any(z is None for z in vals):
            continue
        tracks.append({
            "id": l.get("id") or f"TRK_{i}", "net": l.get("net") or "",
            "width": round(l["width"] * MIL, 4),
            "pts": [[round(l["x1"] * MIL, 4), round(l["y1"] * MIL, 4)],
                    [round(l["x2"] * MIL, 4), round(l["y2"] * MIL, 4)]],
            "layer": "top" if l.get("layer") == 1 else "bottom",
        })

    # 平移到底部原点
    xs, ys = [], []
    for o in pads + vias:
        xs.append(o["x"]); ys.append(o["y"])
    for t in tracks:
        for pt in t["pts"]:
            xs.append(pt[0]); ys.append(pt[1])
    if not xs:
        print("无几何对象，跳过")
        return False
    minx, miny = min(xs), min(ys)
    for o in pads + vias:
        o["x"] = round(o["x"] - minx + 2, 4)
        o["y"] = round(o["y"] - miny + 2, 4)
    for t in tracks:
        t["pts"] = [[round(pt[0] - minx + 2, 4), round(pt[1] - miny + 2, 4)]
                    for pt in t["pts"]]

    bw = round(max(xs) - min(xs) + 4, 2)
    bh = round(max(ys) - min(ys) + 4, 2)

    nets = {}
    for o in pads + vias + tracks:
        if o["net"]:
            nets[o["net"]] = nets.get(o["net"], 0) + 1

    out = {
        "_comment": f"第三方工程真实提取，来源 {Path(raw_path).name}",
        "board": {"width": bw, "height": bh,
                  "layer_stack": [f"L{i+1}" for i in range(layer_count)],
                  "is_panel": False, "vcut_enabled": False},
        "pads": pads, "vias": vias, "tracks": tracks,
        "silks": [], "nets": nets,
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    print(f"pads={len(pads)} vias={len(vias)} tracks={len(tracks)} "
          f"nets={len(nets)} board={bw}x{bh}")
    return True


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2],
            int(sys.argv[3]) if len(sys.argv) > 3 else 2)
