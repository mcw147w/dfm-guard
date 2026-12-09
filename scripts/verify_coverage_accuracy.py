"""验证 coverage 是否会高估覆盖能力。

GPT 指出的三种情况：
  1. 拼板有 is_panel=True 但缺 unit_spacing  → 规则会因拿不到间距而静默返回空
  2. V-CUT 有 vcut_enabled=True 但缺 vcut_lines → 同样静默返回空
  3. 焊盘有 paste_ratio 字段但值是 None → 被视为有数据

如果 coverage 只看「标志位存在」，这三种都会被误判为「可覆盖」。
"""

import sys

sys.stdout.reconfigure(encoding="utf-8")

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.scanner import scan

cfg = load_config()


def build(is_panel, unit_spacing, vcut_enabled, vcut_lines, paste_ratio):
    board = Board(width=50.0, height=40.0,
                  is_panel=is_panel, vcut_enabled=vcut_enabled)
    if unit_spacing is not None:
        board.unit_spacing = unit_spacing
    if vcut_lines is not None:
        board.vcut_lines = vcut_lines

    pad = Pad("P1", "SIG", 20.0, 20.0, 1.0, 1.0)
    if paste_ratio is not None:
        pad.paste_ratio = paste_ratio

    return Geometry(
        board=board,
        pads=[pad],
        vias=[Via("V1", "VCC", 10.0, 10.0, 0.3, 0.7)],
        tracks=[Track("T1", "VCC", 0.25, [Point(5, 5), Point(30, 5)])],
    )


print("场景 A: is_panel=True 但没有 unit_spacing")
g = build(True, None, False, None, None)
r = scan(g, cfg=cfg)
print(f"  panel_spacing 触发: {'是' if 'panel_spacing' in r.by_rule() else '否 ← 但 coverage 会认为可覆盖'}")

print("\n场景 B: vcut_enabled=True 但没有 vcut_lines")
g = build(False, None, True, None, None)
r = scan(g, cfg=cfg)
print(f"  vcut_margin 触发: {'是' if 'vcut_margin' in r.by_rule() else '否 ← 但 coverage 会认为可覆盖'}")

print("\n场景 C: pad 有 paste_ratio 但值为 None")
g = build(False, None, False, None, None)
r = scan(g, cfg=cfg)
print(f"  paste_aperture 触发: {'是' if 'paste_aperture' in r.by_rule() else '否'}")

print("\n=== 结论")
print("  coverage 若只看 is_panel/vcut_enabled 这类标志位，")
print("  会在缺 unit_spacing / vcut_lines 时误报「可覆盖」。")
