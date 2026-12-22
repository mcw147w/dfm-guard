"""多块真实开源 .eprj3 工程泛化验证脚本（全部跑官方 lceda-pro format validate）。

用法：
    python scripts/real_boards_verify.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dfm_agent.epcb2 import parse_epcb2
from dfm_agent.multi_panel_project import generate_multi_panel_project, load_source_board
from dfm_agent.panel_project import generate_panel_project
from dfm_agent.panelize import CutType, PanelSpec, solve_grid
from dfm_agent.validate import compare, validate_file


def main() -> int:
    candidates = [
        (
            "官方 4 层参考板 (`prompt-badge-4layer`)",
            ROOT / "third_party/aidileide/case4-4layer-294part-audit/board/prompt-badge-4layer.eprj3",
        ),
        (
            "555 呼吸灯板 (`breath555`)",
            ROOT / "third_party/aidileide/_fixtures/breath555-clean/breath555.eprj3",
        ),
        (
            "工业双 LDO 电源板 (`industrial_dualldo`)",
            ROOT / ".cowork-temp/real_boards/industrial_dualldo",
        ),
        (
            "双 MOSFET 负载开关板 (`mosfet_loadswitch`)",
            ROOT / ".cowork-temp/real_boards/mosfet_loadswitch",
        ),
        (
            "超小 LED 闪烁模块 (`blink_baseline`)",
            ROOT / ".cowork-temp/real_boards/blink_baseline",
        ),
    ]

    out_root = ROOT / "out" / "real_boards_verify"
    out_root.mkdir(parents=True, exist_ok=True)
    spec = PanelSpec(allow_rotate=False, max_w=250.0, max_h=250.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)

    print("| 真实开源 `.eprj3` 工程 | 单板尺寸 (mm) | 器件/走线/过孔 | 写回阵列（行×列） | 利用率 | 官方 `format validate` 原始→生成 | 增量 |")
    print("|---|---|---|---|---|---|---|")

    failed = 0
    for idx, (label, path) in enumerate(candidates, 1):
        if not path.exists():
            print(f"[跳过] 缺少 {label} 的工程文件", file=sys.stderr)
            continue
        root = path.parent if path.is_file() else path
        epcb, = root.rglob("*.epcb2")
        parsed = parse_epcb2(epcb)
        res = solve_grid(parsed.width_mm, parsed.height_mm, spec)
        out_dir = out_root / f"panel_{idx}"
        generate_panel_project(path, out_dir, res, spec, overwrite=True)
        gen_epcb = out_dir / epcb.relative_to(root)
        cmp_res = compare(epcb, gen_epcb)
        if cmp_res.available and not cmp_res.clean:
            failed += 1
        delta_txt = (
            f"**{cmp_res.delta_total:+d}** ({'✅ PASS' if cmp_res.clean else '⛔ FAIL'})"
            if cmp_res.available else "跳过(无 CLI)"
        )
        before_after = (
            f"{cmp_res.before.total} (err {cmp_res.before.errors}) → {cmp_res.after.total} (err {cmp_res.after.errors})"
            if cmp_res.available else "—"
        )
        print(
            f"| {label} | {parsed.width_mm:.2f}×{parsed.height_mm:.2f} | "
            f"{len(parsed.components)}/{len(parsed.tracks)}/{len(parsed.vias)} | "
            f"{res.row_count}×{res.max_cols} ({res.total}片/板) | {res.utilization*100:.1f}% | "
            f"{before_after} | {delta_txt} |"
        )

    # 额外验证：3 块真实 .eprj3 实体混拼进 100×100mm 特价框
    mix_paths = [
        ("Breath555", candidates[1][1]),
        ("DualLDO", ROOT / ".cowork-temp/real_boards/industrial_dualldo"),
        ("Blink", ROOT / ".cowork-temp/real_boards/blink_baseline"),
    ]
    if all(p.exists() for _, p in mix_paths):
        sources = [load_source_board(p, name=n) for n, p in mix_paths]
        mix_out = out_root / "mix_3boards_100x100"
        mres = generate_multi_panel_project(
            sources, mix_out, max_w=100.0, max_h=100.0,
            rail=5.0, spacing=1.6, cut=CutType.STAMP, overwrite=True,
        )
        v_host = validate_file(sources[0].epcb2_path)
        v_mix = validate_file(mres.epcb2_path)
        new_codes = sorted(set(v_mix.codes) - set(v_host.codes))
        ok_mix = (not v_mix.available) or (v_mix.ok and v_mix.errors == 0 and not new_codes)
        if not ok_mix:
            failed += 1
        print()
        print(
            f"3 块真实 `.eprj3` 实体混拼 -> {mres.packing.panel_w:.1f}×{mres.packing.panel_h:.1f}mm "
            f"(≤100×100={mres.packing.within_100x100}, 内嵌库去重={mres.embedded_docs_count}) | "
            f"官方校验: ok={v_mix.ok} errors={v_mix.errors} 新增错误码={new_codes}"
        )

    else:
        print("[跳过] 三板混拼所需的外部工程不全", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
