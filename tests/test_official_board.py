"""真实板回归测试：官方参考板 prompt-badge-4layer。

这块板是嘉立创官方 CLI 教程里那块可直接下单的 4 层板，
719 焊盘 / 380 过孔 / 2475 走线，已通过官方流程测试。

期望：只报 1 条 soldermask_bridge 临界违例（0.0981 vs 0.100，差 2µm）。
如果这里数字变了，说明阈值或几何计算被改动了，必须解释清楚再改。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = ROOT / "cases" / "official" / "extracted.json"


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def result(cfg):
    if not OFFICIAL.exists():
        pytest.skip("官方参考板数据缺失（cases/official/extracted.json）")
    return scan(from_json_file(OFFICIAL), cfg=cfg)


class TestOfficialBoardGeometry:
    def test_pad_count(self, result):
        assert result.geometry_stats["pads"] == 719

    def test_via_count(self, result):
        assert result.geometry_stats["vias"] == 380

    def test_track_count(self, result):
        assert result.geometry_stats["tracks"] == 2475

    def test_net_count(self, result):
        assert result.geometry_stats["nets"] == 74


class TestOfficialBoardResult:
    def test_exactly_one_violation(self, result):
        """官方板是已通过测试的，应几乎干净。多报说明几何/阈值有问题。"""
        assert len(result.violations) == 1, [
            f"{v.rule_id}: {v.message}" for v in result.violations
        ]

    def test_violation_is_soldermask_bridge(self, result):
        assert result.violations[0].rule_id == "soldermask_bridge"

    def test_violation_measured_value(self, result):
        """0.0981 mm —— 阻焊桥临界值，与历史记录一致。"""
        assert result.violations[0].measured == pytest.approx(0.0981, abs=5e-4)

    def test_no_false_pad_overlap(self, result):
        """不应有焊盘间距违例：官方板焊盘都合规。"""
        assert "clearance_pad_pad" not in result.by_rule()

    def test_no_false_track_clearance(self, result):
        """不应有走线间距违例。"""
        assert "clearance_track" not in result.by_rule()


class TestOfficialBoardDataIntegrity:
    def test_no_skipped_pads(self):
        data = json.loads(OFFICIAL.read_text(encoding="utf-8"))
        assert len(data["pads"]) == 719
        # 所有焊盘都应有非零尺寸
        assert all(p["w"] > 0 and p["h"] > 0 for p in data["pads"])

    def test_rotation_present(self):
        """旋转角必须存在，否则旋转焊盘会被算错。"""
        data = json.loads(OFFICIAL.read_text(encoding="utf-8"))
        rots = {p["rot"] for p in data["pads"]}
        assert 0.0 in rots
        # 这块板确实有 90 度旋转的焊盘
        assert any(abs(r) == 90.0 for r in rots), "旋转角丢失"

    def test_coordinates_in_board(self):
        """所有对象应在板框范围内。"""
        data = json.loads(OFFICIAL.read_text(encoding="utf-8"))
        w, h = data["board"]["width"], data["board"]["height"]
        for p in data["pads"]:
            assert -1 <= p["x"] <= w + 1, f"{p['id']} x={p['x']} 越界"
            assert -1 <= p["y"] <= h + 1, f"{p['id']} y={p['y']} 越界"
