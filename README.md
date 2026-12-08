# dfm-guard

> 嘉立创产线工艺边界的板级 DFM 预检 Agent：几何引擎 + 规则引擎 + CLI + 修复/复验闭环。

**赛道：** 嘉立创EDA AI 生态热身赛 · AI Agent 赛道  
**话题：** `#嘉立创EDA AI生态热身赛`

当前版本（v0.1）已经能跑：精确几何引擎、11 条工艺规则、CLI、修复前后对比、3 个内置案例、86 个测试。  
`.eprj3` 直读已按 `lceda-pro invoke` + `eda.*` API 实现（beta，需在真实客户端上验证）；离线 `extracted.json` 路径已经完整可用。

---

## 1. 现在能跑什么

> Windows 终端如果中文乱码：先 `chcp 65001`，或设置 `$env:PYTHONUTF8="1"`。

```bash
# 安装（开发模式）
py -3.12 -m pip install -e ".[dev]"

# 跑测试
py -3.12 -m pytest tests/ -q
# 86 passed

# 500 焊盘性能基准
py -3.12 scripts/benchmark.py
# pads=500 violations=26 elapsed=40.0 ms

# 跑案例：扫描 -> 自动修复 -> 复验
dfm-guard run case1_clearance --apply
# 修复前 4 条（致命 3 / 加价 1）-> 修复后 0 条

# 只看不修
dfm-guard run case1_clearance

# CI 门禁：有 fatal 返回 1
dfm-guard ci --geometry cases/case1_clearance/extracted.json

# 列出/解释规则
dfm-guard rules
dfm-guard explain clearance_pad_pad
```

输出目录默认 `out/<case>/`：

```text
out/case1_clearance/
├── violations.json   # 修复前违例
├── after.json        # 修复后复验
├── fix_plan.json     # 已应用/转人工的修复动作
└── report.html       # 修复前后对比报告
```

---

## 2. CLI

| 命令 | 作用 |
|---|---|
| `dfm-guard scan --geometry X.json --out out/` | 扫描离线几何快照 |
| `dfm-guard scan --project X.eprj3 --out out/` | 扫描 `.eprj3`（需接桌面 CLI） |
| `dfm-guard scan ... --apply` | 应用可自动修复项，再扫一遍，出 before/after |
| `dfm-guard run <case> [--apply]` | 跑内置案例 |
| `dfm-guard ci --geometry X.json` | CI 门禁；有 fatal 时退出码 1 |
| `dfm-guard rules` | 列出 11 条规则 |
| `dfm-guard explain <rule>` | 看规则的检查内容与工艺依据 |
| `dfm-guard doctor` | 检查 `lceda-pro` 是否可用 |
| `dfm-guard version` | 版本 |

通用参数：

- `--config config/jlc_default.yaml`：工艺阈值。
- `--only rule_a,rule_b` / `--skip rule_a`：只跑/跳过某些规则。
- `--json`：把机器可读结果打到 stdout。
- `--quiet`：不打印摘要。

---

## 3. 几何引擎

`src/dfm_agent/geometry_engine.py` 提供精确形状距离，不再用 AABB 近似：

| 形状 | 用途 |
|---|---|
| `Rect(cx, cy, w, h, rot)` | 可旋转矩形焊盘、丝印框 |
| `Circle(cx, cy, r)` | 圆形焊盘、过孔外径/钻孔 |
| `Capsule(p1, p2, r)` | obround 焊盘、走线（折线拆段） |
| `Polygon(pts)` | 异形焊盘、板框预留 |

支持的距离组合：

- 矩形 ↔ 矩形（SAT 判交 + 4×4 边距离）
- 圆 ↔ 矩形 / 圆 / 胶囊 / 多边形
- 胶囊 ↔ 胶囊 / 矩形 / 多边形
- 多边形 ↔ 多边形
- 形状 ↔ 板框边线（用于板边距）

候选对用网格哈希 + AABB 膨胀剪枝，避免 5000 焊盘时的 O(n²) 全量精确计算。

---

## 4. 规则引擎

规则在 `src/dfm_agent/rules/`，统一接口：

```python
class Rule:
    id: str
    name: str
    default_severity: Severity
    basis: str
    def check(self, geo: Geometry, cfg: dict) -> list[Violation]: ...
```

| ID | 默认严重级 | 检查 | 自动修 |
|---|---|---|---|
| `clearance_pad_pad` | fatal | 同层异网焊盘间距 | 移动焊盘（可能回归，需复验） |
| `via_to_pad` | fatal | 过孔到异网焊盘 | 移动过孔 |
| `drill_to_copper` | fatal | 钻孔到异网铜（焊盘/走线） | 移动过孔 |
| `via_annular_ring` | fatal | 过孔环宽 | 扩大过孔外径 |
| `soldermask_bridge` | fatal | 阻焊桥宽度 | 移动焊盘/调整开窗 |
| `board_edge_margin` | fatal | 铜/孔到板边 | 向最近板边内移 |
| `paste_aperture` | cost | 钢网开窗比 | 人工（需 SMT 模型） |
| `silk_on_pad` | cost | 丝印压焊盘 | 最小位移移开丝印 |
| `trace_width` | cost | 最小线宽 | 加宽走线 |
| `panel_spacing` | cost | 拼板间距 | 调整拼板间距 |
| `vcut_margin` | cost | V-CUT 余量 | 人工 |

严重级可在 `config/jlc_default.yaml` 的 `severity:` 里覆盖。

---

## 5. 修复 / 复验闭环

`src/dfm_agent/pipeline.py`：

```text
scan(geo) -> violations + fixes
        -> apply_fixes(geo, fixes)  # 在副本上改，不动原工程
        -> scan(new_geo)            # 复验
        -> FixRun(before, after, applied, skipped)
```

`FixRun` 会给出：

- `resolved`：修复前有、修复后没有的违例
- `remaining`：修复后仍存在的违例
- `regressions`：修复后新增的违例
- `clean`：修复后 fatal 是否为 0

接 `.eprj3` 时，`apply_fixes` 换成官方 API 写回，`scan` 换成官方 JLC DFM + `PCB_Drc`，对比逻辑不变。

---

## 6. 三个内置案例

| 案例 | 板子 | 埋点 | 当前结果 |
|---|---|---|---|
| `case1_clearance` | 双层小板 | 焊盘间距 0.13 / 阻焊桥 0.03 / 环宽 0.08 / 线宽 0.08 | 4 条 -> 自动修 4 -> 0 |
| `case2_mask` | 四层板 | 阻焊桥 0.08 / 钢网开窗比 1.35 / 丝印压焊盘 | 3 条 -> 自动修 2 + 人工 1 -> 1 条 cost |
| `case3_baseline` | 合规板 | 无 | 0 -> 0（不误报） |

```bash
dfm-guard run case1_clearance --apply
dfm-guard run case2_mask --apply
dfm-guard run case3_baseline --apply
```

---

## 7. 工艺配置

`config/jlc_default.yaml` 全部外置，换板厂只改配置：

```yaml
min_pad_to_pad_mm: 0.15
min_via_to_pad_mm: 0.20
min_annular_ring_mm: 0.13
min_drill_to_copper_mm: 0.20
min_soldermask_bridge_mm: 0.10
min_trace_width_mm: 0.10
min_board_edge_margin_mm: 0.30
paste_aperture_ratio_min: 0.90
paste_aperture_ratio_max: 1.10
min_panel_spacing_mm: 1.60
vcut_min_tab_mm: 3.00
vcut_clearance_mm: 0.50
```

`config.py` 会校验必需键、数值合法性和严重级拼写，缺键/负数/拼错直接报错，不会静默跳过。

---

## 8. 目录

```text
src/dfm_agent/
├── __main__.py        # CLI
├── config.py          # YAML 加载/校验
├── extractor.py       # JSON 快照 / CLI 封装
├── geometry_engine.py # 精确几何
├── models.py          # 数据模型
├── scanner.py         # 规则编排
├── fixer.py           # 修复动作 + apply_fixes
├── pipeline.py        # 修复 -> 复验
├── reporter.py        # JSON + HTML
└── rules/
    ├── base.py        # Rule / Registry
    ├── clearance.py   # 间距/孔铜
    ├── annular.py     # 环宽
    ├── soldermask.py  # 阻焊桥/钢网/丝印
    └── geometry.py    # 线宽/板边/拼板/V-CUT
```

---

## 9. 当前限制（诚实写）

1. **`.eprj3` 直读是 beta。** 已按 `lceda-pro invoke` + `eda.pcb_PrimitivePad.getAll()` / `eda.pcb_PrimitiveVia.getAll()` / `eda.pcb_PrimitiveLine.getAll()` 实现；单位按 mil -> mm 转换。还需在真实客户端 + 官方参考板上验证字段/形状差异，尤其是 `getState_Pad()` 的返回格式。
2. **修复是离线 JSON 副本上的。** 还没有写回 `.eprj3`；接官方 API 后，`FixAction` 一一映射到 `modify()`。
3. **`paste_aperture` 仍转人工。** 钢网开窗需要 SMT 工艺模型，不硬修。
4. **多边形阻焊外扩用 AABB 保守近似。** 会在报告里保留说明，不静默 PASS。
5. **成本/工期量化未接。** 下一步接 `eext-pcb-price-calculator` / JLC 公开报价，把“加价/延期”写进报告。

---

## 10. 下一步

1. 在真实客户端上用 `--project` 读官方参考板 `board/rev3-4layer`，核对 pad/via/line 数量与字段；把差异写进 `extracted.json` 的兼容层。
2. 把 `apply_fixes` 映射到官方 `PCB_PrimitivePad.modify()` / `PCB_PrimitiveVia.modify()` / `PCB_PrimitiveString.modify()`。
3. 接官方 `eext-jlc-order-dfm-checker` 作为 oracle：修复前后各跑一次。
4. 接 `eext-pcb-price-calculator`，出“修复前 ¥X / 修复后 ¥Y”的成本对比。
5. 3 家 Agent 宿主横跑：Claude Code / Codex / DSH。

---

## 11. 测试

```bash
py -3.12 -m pytest tests/ -q
# 86 passed
```

覆盖：

- `tests/test_geometry.py`：旋转矩形/圆/胶囊/多边形/板边/候选对
- `tests/test_rules.py`：11 条规则边界值
- `tests/test_cases.py`：3 个案例端到端
- `tests/test_pipeline.py`：修复 -> 复验
- `tests/test_cli.py`：scan/run/ci/rules/explain

---

## 12. 许可

Apache-2.0（待补 LICENSE 文件）。第三方依赖：PyYAML（MIT）、pytest（MIT，仅开发）。

`#嘉立创EDA AI生态热身赛`
