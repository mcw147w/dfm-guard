# 嘉立创 JLCDFM 规则覆盖矩阵与自定义规则扩展指南

> **定位声明**：官方 JLCDFM 覆盖数百项产线工艺与 CAM 细则，是下单前的权威终判；`dfm-guard` **不追求堆规则数量**，而是提供一个**可审计、确定性、可进 CI/MCP 的 15 条内置规则（13 条工艺几何 + 2 条物理查表）**（下单前离线第一道网），并通过 `--rules-dir` 自定义规则 SDK 与 `dfm-guard diff-jlcdfm` 三向对账机制与官方 JLCDFM 形成互补。
>
> **参考官方规范来源**（核对日期：2026-04）：
> - 嘉立创 PCB 工艺能力参数表：https://www.jlc.com/portal/vtechnology.html
> - 嘉立创拼板与 V-CUT 规范：https://m.jlc.com/portal/server_guide_50227.html / https://jlcpcb.com/help/article/pcb-panelization
> - 嘉立创焊盘与阻焊/丝印说明：https://m.jlc.com/portal/server_guide_10181.html
> - 嘉立创 SMT 贴片工艺说明：https://www.jlcsmt.com/

## 一、官方 JLCDFM 大类 vs dfm-guard 15 条内置规则（13 条工艺几何 + 2 条物理查表）覆盖矩阵

| JLCDFM 检查大类 | 覆盖状态 | 对应 dfm-guard 内置规则 | 说明与边界 |
|---|---|---|---|
| 1. 最小线宽（Trace Width） | `covered` | `trace_width` | 按 2L/4L/6L/HDI/2oz 预设动态生效（含 0.09/0.127/0.20 mm 等阶梯） |
| 2. 异网线距 / 铜距（Trace Spacing） | `covered` | `clearance_track` | 精确圆弧/多段线形状几何；含空网铜按异网兜底检查 |
| 3. 异网焊盘间距（Pad Spacing） | `covered` | `clearance_pad_pad` | 精确旋转矩形/椭圆/多边形焊盘距离 |
| 4. 过孔间距 / 孔到焊盘（Via Spacing） | `covered` | `clearance_via_via`、`via_to_pad` | 区分 2L/4L/6L/HDI 阈值；邮票孔自动豁免 |
| 5. 钻孔到铜距（Drill to Copper） | `covered` | `drill_to_copper` | 区分外层与 6L/HDI 内层（内层走线 0.17 / 内层焊盘 0.20 mm）；无铜 NPTH 豁免 |
| 6. 过孔孔径与焊环（Via Drill & Annular Ring） | `covered` | `via_annular_ring` | 支持 2L/4L/6L/HDI；缺 plated 标记的 3.2 mm 安装孔三态降级为 `delay` |
| 7. 阻焊桥（Soldermask Bridge） | `covered` | `soldermask_bridge` | 按绿油/黑油预设自动切换（黑油 0.25 mm vs 绿油 0.10 mm） |
| 8. 丝印盖焊盘（Silkscreen on Pad） | `covered` | `silk_on_pad` | 检测丝印文字/线条侵入 SMD/PTH 焊盘开窗区 |
| 9. 钢网开窗比例（Paste Aperture） | `partial` | `paste_aperture` | 检查贴片焊盘钢网开窗比例下限；不含复杂阶梯钢网/红胶工艺 |
| 10. 板边铜距 / 拼板间距 / V-CUT 边距 | `covered` | `board_edge_margin`、`panel_spacing`、`vcut_margin` | 支持半孔（Castellated）自动豁免，与 `panelize` 求解器联动 |
| 11. 孤岛铜 / 碎铜 / 锐角铜皮（Acid Traps & Islands） | `not_covered` | — | 需在官方 JLCDFM 复核，或通过 `--rules-dir` 编写自定义规则 |
| 12. 阻抗控制与叠层仿真（Impedance / Stackup） | `not_covered` | — | 超出离线纯几何规则范围，请使用嘉立创阻抗计算器与官方 JLCDFM |
| 13. BGA 盘中孔 / 盲埋孔 / 盘中孔塞孔工艺细节 | `partial` | `via_annular_ring`（HDI 预设含 `free_via_in_pad`） | 仅覆盖几何孔径/焊环与预设开关，不含树脂塞孔电镀工艺审单 |
| 14. 金手指斜边 / 沉金局部工艺 / 特殊槽孔公差 | `not_covered` | — | 需在嘉立创下单页与官方 JLCDFM 确认 |
| 15. SMT 器件干涉 / 3D 限高 / BOM 封装极性 | `partial` | `dfm-guard scan --smt-audit`（独立预审模块） | 提供夹持区避让与钢网厚度建议，不含 3D 封装库干涉仿真 |

## 二、如何与官方 JLCDFM 对账（三向差分）

将官方 JLCDFM 导出的 CSV 或 JSON 与 `dfm-guard` 结果做一键三向对账（`双方共同检出` / `仅官方检出` / `仅 dfm-guard 检出`）：

```bash
dfm-guard diff-jlcdfm \
  --geometry cases/case1_clearance/extracted.json \
  --jlcdfm data/sample_jlcdfm_report.json \
  --out out/jlcdfm_diff.html
```

## 三、30 行自定义规则扩展（`--rules-dir`，不修改内核代码）

在任意本地目录（例如 `my_rules/min_pad_count.py`）新建一个 `.py` 文件，继承 `dfm_agent.rules.base.Rule`：

```python
"""示例自定义规则：禁止过孔钻孔直径小于 0.30 mm（企业内部保守红线）。"""

from dfm_agent.models import Geometry, Severity, Violation
from dfm_agent.rules.base import Rule


class CompanyMinViaDrillRule(Rule):
    id = "company_min_via_drill"
    name = "厂内保守最小过孔孔径"
    default_severity = Severity.COST
    basis = "企业内部设计规范：常规板过孔钻孔建议 >= 0.30 mm"
    description = "检查过孔钻孔直径是否低于厂内 0.30 mm 建议值"

    def check(self, geo: Geometry, cfg: dict) -> list[Violation]:
        limit = float(cfg.get("company_min_via_drill_mm", 0.30))
        out: list[Violation] = []
        for v in geo.vias:
            if v.drill < limit - 1e-6:
                out.append(
                    self.violate(
                        f"过孔 {v.id} 钻孔 {v.drill:.3f} mm < 厂内下限 {limit:.3f} mm",
                        objects=[v.id],
                        cfg=cfg,
                        measured=v.drill,
                        limit=limit,
                        location=(v.x, v.y),
                    )
                )
        return out
```

运行方式（内置 15 条规则保持纯净不变，自定义规则仅对本次调用生效）：

```bash
dfm-guard rules --rules-dir my_rules/
dfm-guard scan --geometry cases/case1_clearance/extracted.json --rules-dir my_rules/
dfm-guard ci   --geometry cases/case1_clearance/extracted.json --rules-dir my_rules/
```

### 物理查表扩展（不做电气仿真，每条违例带出处）

| 规则 ID | 类别 | 检查依据与静默策略 |
|---|---|---|
| `trace_current` | 线宽载流查表 | IPC-2221 经验式（外层 `k=0.048` / 内层 `k=0.024`，双源对照见 `docs/IPC2221_CROSSCHECK.md`）；未在 `net_currents` 声明电流的网络静默 |
| `creepage_clearance` | 电压差间距查表 | 声明 `net_voltages` 后默认查 IPC-2221B Table 6-1，支持 B1、B2、B4 和自定义档位。`voltage_clearance_pairs` 可直接指定网络对间距。未声明时静默。 |
