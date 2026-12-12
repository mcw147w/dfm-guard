"""锁定 2026 规范表接线：拼板板厚上限、超大板附加费、SMT 阴阳拼与最低贴片费。"""

from __future__ import annotations

import json
from pathlib import Path

from dfm_agent.cost import compare_fab_matrix
from dfm_agent.models import Board, Geometry, Pad
from dfm_agent.smt_audit import audit_smt_readiness

ROOT = Path(__file__).resolve().parents[1]


def test_fab_matrix_uses_2026_spec_for_special_tier_finishes_and_oversize():
    spec = json.loads((ROOT / "data" / "jlc_spec_2026.json").read_text(encoding="utf-8"))
    fab = spec["pcb_fabrication"]

    small = compare_fab_matrix(80.0, 60.0, layers=2, copper_oz=1.0, soldermask="green")
    assert small["spec"]["within_100x100"] is True
    assert small["spec"]["special_tier_box_mm"] == fab["special_tier_box_mm"]
    by_id = {f["id"]: f for f in small["finishes"]}
    for fid, loaded in fab["finishes_cny_surcharge"].items():
        assert by_id[fid]["surcharge_cny"] == loaded["surcharge_cny"]
    for fid in ("hasl_leaded", "hasl_leadfree"):
        assert by_id[fid]["tiers"][0]["total_cny"] == (
            fab["finishes_cny_surcharge"][fid]["tier_5pcs_2l_100x100_cny"]
        )

    oversize = compare_fab_matrix(300.0, 220.0, layers=2, copper_oz=1.0, soldermask="green")
    threshold = fab["oversize_surcharge"]["area_threshold_cm2"]
    fee = fab["oversize_surcharge"]["fee_usd"]
    assert oversize["board"]["area_cm2"] == 660.0
    assert oversize["spec"]["oversize_surcharge_usd"] == fee
    assert any(
        f"{threshold:.0f} cm²" in w and f"${fee:.2f}" in w
        for w in oversize["warnings"]
    )


def test_smt_audit_quantifies_yinyang_and_tiny_board_min_fee():
    spec = json.loads((ROOT / "data" / "jlc_spec_2026.json").read_text(encoding="utf-8"))
    smt = spec["smt_pcba"]
    geo = Geometry(
        board=Board(width=50.0, height=40.0),
        pads=[
            Pad(id="TOP1", net="N", x=20.0, y=20.0, w=1.0, h=1.0, layer="F.Cu"),
            Pad(id="BOT1", net="N", x=30.0, y=20.0, w=1.0, h=1.0, layer="B.Cu"),
        ],
    )
    res = audit_smt_readiness(geo)
    saving = smt["yinyang_saving_usd"]
    assert any("双面 SMT" in w and f"${saving:.2f}" in w for w in res.warnings)
    assert any("阴阳拼" in c and f"${saving:.2f}" in c for c in res.checklist)

    tiny = Geometry(
        board=Board(width=14.0, height=30.0),
        pads=[Pad(id="T1", net="N", x=7.0, y=15.0, w=1.0, h=1.0, layer="F.Cu")],
    )
    tiny_res = audit_smt_readiness(tiny)
    fee = smt["min_assembly_fee_per_board_usd"]
    assert any("小批量超小板" in w and f"${fee:.2f}/片" in w for w in tiny_res.warnings)
    assert any(f"${fee:.2f}/片" in c and "拼板" in c for c in tiny_res.checklist)
