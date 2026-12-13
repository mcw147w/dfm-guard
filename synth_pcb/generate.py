"""参数化合成 PCB 测试板生成器 CLI（支持多维 ±ε 扫描与 Zone Guard 防重叠自检）。"""

from __future__ import annotations

import argparse
import copy
import itertools
import json
from pathlib import Path
import sys

from shapely.geometry import box
import yaml

# 允许直接从仓库根目录或 synth_pcb 目录运行
THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from core.builders import BUILDER_REGISTRY
from core.exporters import (
    export_dfm_guard_geometry,
    export_gerber_and_drill,
    export_ground_truth,
    export_lceda_epcb2,
    export_native_ir_json,
    export_preview_svg,
)
from core.ir import BoardIR, zone_primitives_envelope


def set_by_path(cfg: dict, path: str, value) -> None:
    keys = path.split(".")
    cur = cfg
    for k in keys[:-1]:
        cur = cur[int(k)] if isinstance(cur, list) else cur[k]
    last = keys[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value


def expand_sweeps(cfg: dict) -> list[dict]:
    sweeps = cfg.get("sweeps", [])
    if not sweeps:
        return [cfg]
    value_lists = [sw["values"] for sw in sweeps]
    variants = []
    for idx, combo in enumerate(itertools.product(*value_lists)):
        c = copy.deepcopy(cfg)
        suffix_parts = []
        for sw, val in zip(sweeps, combo):
            set_by_path(c, sw["param_path"], val)
            suffix_parts.append(str(val))
        c["case_id"] = f"{cfg['case_id']}_sw{idx}_{'_'.join(suffix_parts)}"
        variants.append(c)
    return variants


def build_from_config(cfg: dict, out_root: Path, min_zone_gap_mm: float = 2.0) -> dict:
    b = cfg["board"]
    ox, oy = b.get("origin_offset_mm", [0.0, 0.0])
    outline = box(ox, oy, ox + b["width_mm"], oy + b["height_mm"])

    board = BoardIR(
        case_id=cfg["case_id"],
        profile=cfg["profile"],
        width_mm=float(b["width_mm"]),
        height_mm=float(b["height_mm"]),
        layers=int(b["layers"]),
        outline=outline,
        is_panel=bool(b.get("is_panel", False)),
        vcut_enabled=bool(b.get("vcut_enabled", False)),
        vcut_lines=list(b.get("vcut_lines", [])),
    )

    placed_zones: list[tuple[str, object]] = []
    for z in cfg["zones"]:
        zname = z["name"]
        builder_fn = BUILDER_REGISTRY[z["builder"]]
        p0, v0, pr0, t0 = len(board.pads), len(board.vias), len(board.pours), len(board.tracks)
        builder_fn(board, tuple(z["origin_mm"]), z["params"])

        env = zone_primitives_envelope(board, p0, v0, pr0, t0)
        if env is not None:
            for prev_name, prev_env in placed_zones:
                dist = env.distance(prev_env)
                if dist < min_zone_gap_mm:
                    raise ValueError(
                        f"[Zone Guard] 区域 '{zname}' 与 '{prev_name}' 间距仅 {dist:.3f} mm "
                        f"< {min_zone_gap_mm:.2f} mm，可能引发跨区域串扰！"
                    )
            placed_zones.append((zname, env))

    case_dir = out_root / board.case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    export_native_ir_json(board, case_dir)
    extracted_path = export_dfm_guard_geometry(board, case_dir)
    eprj3_path = export_lceda_epcb2(board, case_dir)
    export_gerber_and_drill(board, case_dir)
    svg_path = export_preview_svg(board, case_dir)
    export_ground_truth(board, case_dir)

    return {
        "case_id": board.case_id,
        "profile": board.profile,
        "ground_truth": str(case_dir / "ground_truth.json"),
        "extracted_json": str(extracted_path),
        "eprj3": str(eprj3_path),
        "preview_svg": str(svg_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="synth_pcb 参数化合成测试板生成器")
    parser.add_argument("--config", type=Path, default=THIS_DIR / "configs" / "bm_mixed_suite.yaml")
    parser.add_argument("--out", type=Path, default=THIS_DIR / "benchmarks" / "generated")
    parser.add_argument("--min-zone-gap", type=float, default=2.0)
    args = parser.parse_args()

    raw_cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    manifest = []
    for variant in expand_sweeps(raw_cfg):
        entry = build_from_config(variant, args.out, min_zone_gap_mm=args.min_zone_gap)
        manifest.append(entry)

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"已生成 {len(manifest)} 组基准测试板 -> {args.out}")


if __name__ == "__main__":
    main()
