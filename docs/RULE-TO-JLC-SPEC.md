# 规则判据与嘉立创官方工艺规范对账表（RULE-TO-JLC-SPEC）

> **定位声明**：`dfm-guard` 是面向 **AI / CI 设计端流水线的确定性 pre-flight 护栏（提交前的第一道网）**，用于拦截高频退单与加价风险；**不替代**嘉立创官方 JLCDFM 或产线 CAM 终判（数百项产线级规则）。下单前仍应通过嘉立创官方 DFM 复核。

本文档将 `dfm-guard` 的 **13 条核心规则、SMT 贴片预审与拼板硬约束** 逐条对齐至嘉立创公开工艺页面原文、出处链接、口径定义与生效日期，便于审计与按季度跟进官方工艺变更。

> **补充说明**：本文档对账的是 **13 条嘉立创工艺几何规则**；另 2 条物理查表规则（`trace_current` / `creepage_clearance`）对账 IPC-2221 / IPC-2221B，详见 [IPC2221_CROSSCHECK.md](IPC2221_CROSSCHECK.md) 与 [IPC2221B_CLEARANCE_CROSSCHECK.md](IPC2221B_CLEARANCE_CROSSCHECK.md)。

---

## 一、13 条核心 DFM 规则对账表

| # | 规则 ID | 默认级别 | 默认阈值（`jlc_default.yaml` 2L 1oz） | 4L / 6L / 2oz / 黑油差异 | 官方工艺口径与测量定义 | 依据来源与核对日期 |
|---|---|---|---|---|---|---|
| 1 | `clearance_pad_pad` | `fatal` | `min_pad_to_pad_mm: 0.10` | 4L/6L/HDI `0.10`；2oz `0.15` | 异网焊盘铜边到铜边最小间距（1oz 全层统一 `0.10mm`；`0.09mm` 仅适用于多层线宽/线距及 BGA 局部线到焊盘，当前引擎暂不放开 BGA 局部例外）；空网焊盘对命名网铜按异网检查 | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 2 | `via_to_pad` | `fatal` | `min_via_to_pad_mm: 0.10` | 4L/6L/HDI `0.10`；2oz `0.15` | 异网过孔焊盘外缘到焊盘铜边最小间距（4L/6L 统一 `0.10mm`）；空网过孔/焊盘对命名网铜按异网检查 | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 3 | `clearance_via_via` | `fatal` | `min_via_to_via_mm: 0.10`；`min_hole_to_hole_mm: 0.20`；`min_pth_hole_to_hole_mm: 0.45` | 4L/6L/HDI `0.10`；2oz 焊盘距 `0.15` | 异网过孔焊盘边到边 `≥0.10mm`；过孔**孔边到孔边** `≥0.20mm`；仅金属化 PTH-PTH 套 `≥0.45mm`（NPTH-NPTH 仅按 `0.20mm` 机械孔壁检查；邮票孔由特征识别豁免） | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 4 | `clearance_track` | `fatal` | `min_track_to_track_mm: 0.10`；`min_track_to_pad_mm: 0.10` | 4L/6L `0.09`；2oz `0.15` | 异网走线边到边、走线到异网焊盘（45° 旋转焊盘按精确 OBB 求解） | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 5 | `via_annular_ring` | `fatal` | `min_annular_ring_mm: 0.05`；`min_via_drill_mm: 0.15`；`min_via_pad_mm: 0.25`；`min_pth_annular_ring_mm: 0.18`；`min_npth_annular_ring_mm: 0.45` | 多层 PTH `0.15`；HDI 激光微孔 `0.075/0.20mm` | **关键口径**：官方过孔「外径比内径大 ≥0.10mm」为**直径差**，折合**单边环宽 `≥0.05mm`**；有铜插件孔单边环宽双面 `0.18mm`/多层 `0.15mm`；**镀层三态（plating unknown）**：当 EDA 未返回镀层字段且孔环宽为 `0` 时，降级为 `delay` 人工确认（「镀层未知，已按无铜孔放行，请确认」），不误判 `fatal` | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 6 | `drill_to_copper` | `fatal` | `min_drill_to_copper_mm: 0.20` | 6L/HDI 内层走线 `min_drill_to_copper_inner_track_mm: 0.17`、内层焊盘/铺铜 `min_drill_to_copper_inner_pad_mm: 0.20`（保守取值） | 钻孔孔壁到异网铜（走线/焊盘/铺铜）最小距离；6 层内层 `0.17mm` 严格按官方「内层线距过孔内径」仅作用于内层走线，内层焊盘与铺铜维持 `0.20mm` | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 7 | `soldermask_bridge` | `fatal` | `min_soldermask_bridge_mm: 0.10`；`soldermask_expansion_mm: 0.00` | 黑/白油 `0.13` | **关键口径（2025-06 生效）**：嘉立创全面切换 LDI 1:1 阻焊开窗，**单边阻焊扩张补偿为 `0.00mm`**；阻焊桥宽度按相邻焊盘边间距扣除 `2 × expansion` 后判定（绿油 1oz `≥0.10mm`，黑白油 `≥0.13mm`） | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2025-06 起生效，2026-12 复核） |
| 8 | `paste_aperture` | `cost` | `paste_aperture_ratio_min: 0.90`；`max: 1.10` | 通用 | 钢网开窗面积与焊盘面积比值检查，预警少锡/连锡良率风险 | [嘉立创 SMT 工艺规范](https://www.jlcsmt.com/)（2026-12） |
| 9 | `silk_on_pad` | `cost` | `min_silk_text_height_mm: 1.00`（6L `0.86`） | 6L `0.86`（可配置） | 丝印压焊盘检查 + 字符高度良率提示（均归 `cost` 级，不误阻断 `fatal` 门禁） | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 10 | `trace_width` | `fatal` | `min_trace_width_mm: 0.10` | 4L/6L `0.09`；2oz `0.15` | 最小线宽下限（单双面 1oz 4mil≈0.10mm；多层 3.5mil≈0.09mm） | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 11 | `board_edge_margin` | `fatal` | `min_board_edge_margin_mm: 0.20`；半孔单板 `≥10×10mm` / 孔径 `≥0.50mm` / 非半孔铜距 `≥1.00mm` | 通用 | 常规 CNC 锣边铜距板边 `≥0.20mm`；已识别的半孔阵列豁免常规板边告警，改为执行半孔专项尺寸/孔径/邻铜约束 | [嘉立创工艺能力](https://www.jlc.com/portal/vtechnology.html)（2026-12） |
| 12 | `panel_spacing` | `cost` | `min_panel_spacing_mm: 1.60` | 通用 | 邮票孔拼板子板间距 `≥1.60mm`（标准 1.6/2.0mm）。此扫描规则仅查间距。工艺边由拼板层检查，普通下限 `min_panel_rail_mm`（默认 3 mm），SMT 下限 `min_panel_rail_smt_mm`（默认 5 mm） | [嘉立创邮票孔拼板规范](https://m.jlc.com/portal/server_guide_10181.html)（2026-12） |
| 13 | `vcut_margin` | `cost`（硬红线升级 `fatal`） | `vcut_clearance_mm: 0.40`；`vcut_min_tab_mm: 2.00`；`PanelSpec.vcut_min_panel = 70.0`（拼板规格，非 YAML 键）；上限 `PanelSpec.vcut_max_panel = 475.0` | 通用 | 铜/线距 V-CUT 中心线 `≥0.40mm`；连接筋 `≥2.00mm`；V-CUT 拼板长宽均须 `≥70×70mm`；**含半孔的边严禁 V-CUT** | [嘉立创 V 割拼板规范](https://m.jlc.com/portal/server_guide_50227.html) · [JLCPCB Panelization](https://jlcpcb.com/help/article/pcb-panelization)（2026-11） |

---

## 二、SMT 预审与拼板求解联动口径

| 检查项 | 所在模块 | 当前阈值 | 嘉立创产线依据 |
|---|---|---|---|
| Mark 点数量与布局 | `smt_audit.py` | 整板/拼板 `≥3` 个、L 形不对称、中心距板边 `≥3.85mm`、周围 `3.0mm` 禁布 | [嘉立创 SMT 工艺规范](https://www.jlcsmt.com/)（避开 3mm 贴片轨道夹持区） |
| 6 层免费盘中孔（POFV） | `config/jlc_6layer.yaml` + `smt_audit.py` | `free_via_in_pad: true`；盘中孔距插件孔（PTH）`> 1.00mm` | 嘉立创 6 层及以上免费盘中孔政策（2026-12 复核） |
| 0.4mm 超薄板禁 V-CUT | `panelize.py` + `playground.html` | `thickness < 0.6mm` 强制禁 V-CUT，自动切换 `STAMP` | [JLCPCB Panelization](https://jlcpcb.com/help/article/pcb-panelization)（2026-11） |
| 自动修复动作分级 | `fixer.py` + `project_writer.py` | **仅白名单安全动作**（如走线加宽、过孔外径微调）允许落盘写回；改拓扑/动贴片焊盘/复杂丝印强制降级 `MANUAL` 转人工 | 工程安全红线：宁可转人工，绝不改坏可用板 |

---

## 三、预设版本与季度复核机制

每个 `config/jlc_*.yaml` 均带有 `version` 与 `source_url` 字段（默认预设为 `2026.12-jlc-verified`，季度锁定预设为 `2026Q1-jlc-verified`，专项预设按各自层数/工艺标识）。当嘉立创调整工艺边界（例如阻焊补偿、免费盘中孔层数或 V-CUT 尺寸下限）时，通过对比 YAML diff 与重跑回归测试即可同步更新。

---

## 四、已知待官方二次确认项（透明披露）

以下 4 项细节在不同时期官方页面或客服口径中存在细微差异，目前均通过 `cfg` 暴露为可配置项，待取得最新官方文档逐字核对后锁定默认值：

1. **4 角落对称 Mark 点**：当前将完全 180° 旋转对称的 Mark 布局标记为防反风险提示，后续可按用户实单反馈决定是否对 4 角对称降级为提示。
2. **POFV 距 PTH `1.0 mm` 测量基准**：当前按**钻孔孔壁到孔壁**（`hypot - r1 - r2`）保守判定；若官方明确按孔中心距判定，可在配置中切换。
3. **器件本体距 V-CUT `≥5.0 mm`**：当前对焊盘/铜执行 `≥0.40 mm` 硬校验；完整器件封装本体（Courtyard）距 V-CUT 5 mm 规则将在离线封装外框解析补齐后上线。
4. **BGA 局部 `0.09 mm` 线到焊盘例外**：当前 4L/6L 预设已将焊盘/过孔间距统一锁定在 `0.10 mm`（仅线宽/线距保留 `0.09 mm`），暂未对 BGA 封装区单独放开 `0.09 mm` 局部例外。

## 物理查表规则双源对账（不做电气仿真）

| 规则 ID | 对照标准 | 双源核验文档 | 静默策略与覆盖优先级 |
|---|---|---|---|
| `trace_current` | IPC-2221 经验拟合式（外层 `k=0.048` / 内层 `k=0.024`，1 oz = `1.37 mil`） | `docs/IPC2221_CROSSCHECK.md`（11 组工况误差 ≤0.015 mm） | 仅当 `net_currents` 显式声明电流时启用，未声明静默 |
| `creepage_clearance` | IPC-2221B Table 6-1（`B1`/`B2`/`B4` + >500V 斜率）及用户显式配置 | `docs/IPC2221B_CLEARANCE_CROSSCHECK.md`（11 行双源 100% 一致） | 仅当 `net_voltages` 或 `voltage_clearance_pairs` 显式声明时启用；用户 `pairs` > 用户 `tiers` > IPC-2221B |
