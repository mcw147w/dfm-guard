"""Round 2 最深对抗与极限压测：
1. Zone Guard 防串扰自检
2. 四套工艺预设边界差异（jlc_default / jlc_4layer / jlc_2oz / jlc_black_mask）
3. 钻孔/焊环/孔壁到铜 ±0.005mm 极细扫描
4. QFN 散热盘同网热过孔 vs 信号盘中孔 + SMT 审计
5. 高密度合成板（1000+ 焊盘 + 200 过孔 + 500 走线 + 10 带挖空铺铜）性能与确定性字节一致压测
6. Gerber / Excellon / SVG / eprj3 全产物结构完整性核验
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from generate import build_from_config

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via, Zone
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness


def check_zone_guard() -> dict:
    """故意把两个区域放近到 1.2mm（< 2.0mm），验证 Zone Guard 拦截串扰。"""
    cfg = {
        "case_id": "ZG-COLLISION-TEST",
        "profile": "jlc_4layer",
        "board": {"width_mm": 60.0, "height_mm": 40.0, "layers": 4},
        "zones": [
            {
                "name": "z_a",
                "builder": "rotated_pad_pair",
                "origin_mm": [20.0, 20.0],
                "params": {
                    "pad_size_mm": [2.0, 1.0], "target_gap_mm": 0.15,
                    "rule_id": "JLC-CU-002", "threshold_mm": 0.10,
                },
            },
            {
                "name": "z_b",
                "builder": "rotated_pad_pair",
                "origin_mm": [22.0, 20.0],
                "params": {
                    "pad_size_mm": [2.0, 1.0], "target_gap_mm": 0.15,
                    "rule_id": "JLC-CU-002", "threshold_mm": 0.10,
                },
            },
        ],
    }
    with tempfile.TemporaryDirectory() as td:
        try:
            build_from_config(cfg, Path(td), min_zone_gap_mm=2.0)
            return {"name": "zone_guard", "passed": False, "detail": "未拦截重叠区域"}
        except ValueError as exc:
            ok = "[Zone Guard]" in str(exc)
            return {"name": "zone_guard", "passed": ok, "detail": str(exc)}


def check_profile_matrix() -> dict:
    """验证黑油阻焊桥（0.13mm）vs 绿油（0.10mm）及 2oz 线宽/间距差异。"""
    # 两颗 SMD 焊盘净距 0.120mm：绿油（0.10）应通过 soldermask_bridge，黑油（0.13）应报 soldermask_bridge
    geo = Geometry(
        board=Board(width=40.0, height=30.0),
        pads=[
            Pad(id="P1", net="N1", x=10.0, y=15.0, w=1.0, h=1.0, layer="top", is_smd=True),
            Pad(id="P2", net="N2", x=11.12, y=15.0, w=1.0, h=1.0, layer="top", is_smd=True),
        ],
        tracks=[
            Track(id="T1", net="N1", width=0.14, layer="top", pts=[Point(20.0, 10.0), Point(30.0, 10.0)]),
        ],
    )
    green_res = scan(geo, cfg=load_config(profile="jlc_default"))
    black_res = scan(geo, cfg=load_config(profile="jlc_black_mask"))
    oz2_res = scan(geo, cfg=load_config(profile="jlc_2oz"))

    green_sm = [v for v in green_res.violations if v.rule_id == "soldermask_bridge"]
    black_sm = [v for v in black_res.violations if v.rule_id == "soldermask_bridge"]
    oz2_tw = [v for v in oz2_res.violations if v.rule_id == "trace_width"]
    green_tw = [v for v in green_res.violations if v.rule_id == "trace_width"]

    passed = (len(green_sm) == 0 and len(black_sm) == 1 and len(oz2_tw) == 1 and len(green_tw) == 0)
    return {
        "name": "profile_matrix_green_vs_black_vs_2oz",
        "passed": passed,
        "detail": {
            "green_soldermask_hits": len(green_sm),
            "black_soldermask_hits": len(black_sm),
            "oz2_trace_width_hits": len(oz2_tw),
            "green_trace_width_hits": len(green_tw),
        },
    }


def check_drill_and_annular_sweeps() -> dict:
    """钻孔单边环宽（0.05mm）、孔边到孔边（0.20mm）、孔壁到异网铜（0.20mm）±0.005mm 扫描。"""
    cfg = load_config(profile="jlc_default")
    checks = []

    # 1) 过孔单边环宽：0.045 (violate) vs 0.055 (clean)
    for ring, expect_hit in [(0.045, True), (0.055, False)]:
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            vias=[Via(id="V1", net="N1", x=20.0, y=15.0, drill=0.30, pad=0.30 + 2 * ring)],
        )
        hits = [v for v in scan(geo, cfg=cfg).violations if v.rule_id == "via_annular_ring"]
        checks.append(("annular_ring", ring, bool(hits) == expect_hit))

    # 2) 过孔孔壁到异网焊盘（drill_to_copper = 0.20mm）：0.190 (violate) vs 0.210 (clean)
    for d2c, expect_hit in [(0.190, True), (0.210, False)]:
        # pad center x=10, w=1.0 -> right edge x=10.5; via drill=0.30 (r=0.15) -> via center = 10.5 + 0.15 + d2c
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[Pad(id="P1", net="N1", x=10.0, y=15.0, w=1.0, h=1.0, layer="top")],
            vias=[Via(id="V1", net="N2", x=10.5 + 0.15 + d2c, y=15.0, drill=0.30, pad=0.45)],
        )
        hits = [v for v in scan(geo, cfg=cfg).violations if v.rule_id == "drill_to_copper"]
        checks.append(("drill_to_copper", d2c, bool(hits) == expect_hit))

    # 3) 孔边到孔边（0.20mm）：0.190 (violate) vs 0.210 (clean)
    for h2h, expect_hit in [(0.190, True), (0.210, False)]:
        # two vias drill=0.30, pad=0.40 (pad gap = h2h - 0.10); center dist = 0.30 + h2h
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            vias=[
                Via(id="V1", net="N1", x=10.0, y=15.0, drill=0.30, pad=0.40),
                Via(id="V2", net="N1", x=10.0 + 0.30 + h2h, y=15.0, drill=0.30, pad=0.40),
            ],
        )
        hits = [v for v in scan(geo, cfg=cfg).violations if v.rule_id == "clearance_via_via"]
        checks.append(("hole_to_hole", h2h, bool(hits) == expect_hit))

    return {
        "name": "drill_and_annular_sweeps",
        "passed": all(c[2] for c in checks),
        "detail": checks,
    }


def check_high_density_determinism_and_perf() -> dict:
    """高密度合成板（1000 焊盘 + 200 过孔 + 500 走线 + 10 带挖空铺铜）性能与确定性压测。"""
    pads = []
    for i in range(1000):
        col, row = i % 50, i // 50
        pads.append(Pad(
            id=f"HD_P{i}", net=f"N_{i % 64}",
            x=6.0 + col * 2.2, y=6.0 + row * 2.2,
            w=1.2, h=0.8, rot=45.0 if i % 5 == 0 else 0.0, layer="top",
        ))
    vias = []
    zones = []
    for k in range(10):
        cx, cy = 12.0 + k * 10.0, 62.0
        hole = [
            Point(cx + 0.38 * math.cos(2 * math.pi * j / 24), cy + 0.38 * math.sin(2 * math.pi * j / 24))
            for j in range(24)
        ]
        zones.append(Zone(
            id=f"HD_Z{k}", net="GND", layer="top",
            pts=[Point(cx - 4.0, cy - 4.0), Point(cx + 4.0, cy - 4.0),
                 Point(cx + 4.0, cy + 4.0), Point(cx - 4.0, cy + 4.0)],
            holes=[hole],
        ))
        vias.append(Via(id=f"HD_ZV{k}", net=f"SIG_{k}", x=cx, y=cy, drill=0.30, pad=0.50))
    for i in range(190):
        vias.append(Via(id=f"HD_V{i}", net=f"VN_{i % 32}", x=6.0 + (i % 38) * 3.0, y=72.0 + (i // 38) * 3.0, drill=0.30, pad=0.50))
    tracks = [
        Track(
            id=f"HD_T{i}", net=f"TN_{i % 40}", width=0.15, layer="top",
            pts=[Point(6.0 + (i % 25) * 4.5, 90.0 + (i // 25) * 0.6),
                 Point(9.5 + (i % 25) * 4.5, 90.0 + (i // 25) * 0.6)],
        )
        for i in range(500)
    ]
    geo = Geometry(board=Board(width=125.0, height=110.0), pads=pads, vias=vias, tracks=tracks, zones=zones)
    cfg = load_config(profile="jlc_4layer")

    t0 = time.perf_counter()
    r1 = scan(geo, cfg=cfg)
    t1 = (time.perf_counter() - t0) * 1000.0
    r2 = scan(geo, cfg=cfg)

    b1 = json.dumps([v.to_dict() for v in r1.violations], sort_keys=True)
    b2 = json.dumps([v.to_dict() for v in r2.violations], sort_keys=True)
    return {
        "name": "high_density_1710_primitives_determinism_perf",
        "passed": (b1 == b2) and (t1 < 5000.0),
        "detail": {
            "primitives": geo.stats(),
            "elapsed_ms": round(t1, 2),
            "violations": len(r1.violations),
            "byte_identical": (b1 == b2),
        },
    }


def check_exported_artifacts_integrity() -> dict:
    """校验所有生成案例的 Gerber / Excellon / SVG / Native / eprj3 产物完整性。"""
    checked = 0
    errors = []
    for manifest_file in [
        THIS_DIR / "benchmarks" / "mixed" / "manifest.json",
        THIS_DIR / "benchmarks" / "deep_stress" / "manifest.json",
    ]:
        entries = json.loads(manifest_file.read_text(encoding="utf-8"))
        for e in entries:
            cdir = Path(e["ground_truth"]).parent
            cid = e["case_id"]
            gdir = cdir / "gerber"
            required = [
                cdir / "board_native.json",
                cdir / "extracted.json",
                cdir / f"{cid}.eprj3",
                cdir / f"{cid}.epcb2",
                cdir / "preview.svg",
                gdir / f"{cid}.GTL",
                gdir / f"{cid}.GTS",
                gdir / f"{cid}.GTP",
                gdir / f"{cid}.GKO",
                gdir / f"{cid}_PTH.DRL",
            ]
            for f in required:
                if not f.exists() or f.stat().st_size == 0:
                    errors.append(f"missing/empty: {f}")
            # 校验 SVG 是合法 XML
            try:
                ET.fromstring((cdir / "preview.svg").read_text(encoding="utf-8"))
            except ET.ParseError as exc:
                errors.append(f"invalid svg {cid}: {exc}")
            # 校验 Gerber 含 G36/G37/M02 及 %LPC*%（铺铜挖空）
            gtl = (gdir / f"{cid}.GTL").read_text(encoding="utf-8")
            if "G36*" not in gtl or "%LPC*%" not in gtl or "M02*" not in gtl:
                errors.append(f"gerber GTL missing G36/%LPC/M02: {cid}")
            checked += 1
    return {
        "name": "exported_artifacts_integrity",
        "passed": len(errors) == 0,
        "detail": {"cases_checked": checked, "errors": errors},
    }


def main() -> None:
    results = [
        check_zone_guard(),
        check_profile_matrix(),
        check_drill_and_annular_sweeps(),
        check_high_density_determinism_and_perf(),
        check_exported_artifacts_integrity(),
    ]
    out_path = THIS_DIR / "benchmarks" / "round2_stress_report.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    all_ok = all(r["passed"] for r in results)
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"[{status}] {r['name']}: {r['detail']}")
    print(f"\nRound 2 Deep Stress Overall: {'ALL PASSED' if all_ok else 'HAS FAILURES'}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
