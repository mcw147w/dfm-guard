"""验证 .epcb2 静态解析与 panel_spacing / vcut_margin 规则闭环。"""

from __future__ import annotations

import json

from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.scanner import scan


def _make_epcb2(panelize_body: dict, extra_pad: dict | None = None) -> str:
    # 50x40mm 板框（1968.5 x 1574.8 mil）
    lines = [
        '{"type":"LAYER","id":"L1"}||{"layerId":1,"layerType":"TOP"}|',
        '{"type":"LAYER","id":"L2"}||{"layerId":2,"layerType":"BOTTOM"}|',
        '{"type":"LAYER","id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}|',
        '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,1968.504,1574.803]}|',
        '{"type":"PANELIZE","id":"PN1"}||' + json.dumps(panelize_body, separators=(",", ":")) + "|",
    ]
    if extra_pad is not None:
        lines.append(
            '{"type":"PAD","id":"PAD_EDGE"}||' + json.dumps(extra_pad, separators=(",", ":")) + "|"
        )
    return "\n".join(lines) + "\n"


def test_epcb2_stamp_panel_triggers_panel_spacing(tmp_path):
    """邮票孔拼板间距 1.0mm (<1.6mm) 应被静态解析提取并触发 panel_spacing。"""
    ep = tmp_path / "stamp_panel.epcb2"
    ep.write_text(
        _make_epcb2({
            "on": True,
            "row": 2,
            "column": 2,
            "rowSpacing": 39.3701,      # 1.0 mm
            "columnSpacing": 39.3701,   # 1.0 mm
            "horizontalStamp": {"on": True},
            "verticalStamp": {"on": True},
        }),
        encoding="utf-8",
        newline="\n",
    )
    st = parse_epcb2(ep)
    gd = to_geometry_dict(st)
    assert gd["board"]["is_panel"] is True
    assert gd["board"]["vcut_enabled"] is False
    assert abs(gd["board"]["unit_spacing"] - 1.0) < 0.01

    res = scan(from_dict(gd), only=["panel_spacing"])
    assert len(res.violations) == 1
    assert res.violations[0].rule_id == "panel_spacing"


def test_epcb2_vcut_panel_triggers_vcut_margin(tmp_path):
    """零间距无邮票孔的多行多列拼板应自动推导 V-CUT 线并检出距边 <0.4mm 焊盘。"""
    ep = tmp_path / "vcut_panel.epcb2"
    # 焊盘中心在 x=15.748 mil (0.40mm)，宽 23.622 mil (0.60mm) -> 距左边 0.10mm < 0.40mm
    ep.write_text(
        _make_epcb2(
            {
                "on": True,
                "row": 2,
                "column": 2,
                "rowSpacing": 0.0,
                "columnSpacing": 0.0,
                "horizontalStamp": {"on": False},
                "verticalStamp": {"on": False},
            },
            extra_pad={
                "layerId": 1,
                "netName": "NET1",
                "centerX": 15.748,
                "centerY": 400.0,
                "defaultPad": {"width": 23.622, "height": 23.622},
            },
        ),
        encoding="utf-8",
        newline="\n",
    )
    st = parse_epcb2(ep)
    gd = to_geometry_dict(st)
    assert gd["board"]["is_panel"] is True
    assert gd["board"]["vcut_enabled"] is True
    assert len(gd["board"]["vcut_lines"]) == 4

    res = scan(from_dict(gd), only=["vcut_margin"])
    assert len(res.violations) >= 1
    assert res.violations[0].rule_id == "vcut_margin"
