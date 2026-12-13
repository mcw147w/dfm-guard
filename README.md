# dfm-guard · 嘉立创拼板降本求解与产线 DFM 预检工具

> 面向**工具生态赛道**的确定性 PCB 制造前端引擎：**单板/多板混拼 Guillotine 求解**（耦合 `≤100×100mm` 特价框、V-CUT 贯通刀路与 `<0.40mm` 板边 DFM 冲突联动）+ **13 条嘉立创产线工艺预检与防断网安全子集写回** + **离线 `.epcb2` 全展开 & 零依赖 stdio MCP Server**，所有 `.epcb2` 写入均由官方 `lceda-pro format validate` 校验零新增错误。

**参赛话题：** `#嘉立创EDA AI生态热身赛`
**赛道：** **工具生态赛道**（EDA 插件 / CLI·SDK·MCP / CI 脚本）
**对应官方方向：** 自选拼板编排求解 + 「AI 辅助 DFM 检查」
**当前版本：** v0.1.0

[![tests](https://img.shields.io/badge/tests-383%20passed%20%7C%207%20skipped-brightgreen)](#测试)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](#快速上手)
[![license](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)
[![rules](https://img.shields.io/badge/rules-13-orange)](#13-条工艺规则与-smt-预审)

---

## 30 秒看懂价值

- **开箱零客户端依赖**：`--project` 在无 `lceda-pro` 桌面端时**自动离线回退解析 `.epcb2`**（含内嵌封装库全展开、底层 Y 镜像旋转、6 层内电层隔离与 45° 旋转焊盘精确 OBB）；开启 GitHub Pages 即可浏览器直开 [交互式 SVG 拼板工作台 & 2.5D Playground](docs/demo/index.html)。
- **3 行命令跑通核心闭环**：
  ```bash
  pip install -e ".[dev]"
  dfm-guard scan --geometry cases/official/extracted.json --smt-audit --sarif out/dfm.sarif --out out/official
  dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/panel.html
  ```
- **高密度真板极限压测**：官方 4 层参考板（719 焊盘 / 380 过孔 / 2,475 走线）全量扫描 + SMT 预审 + SARIF 导出仅 **~130 ms**；官方 6 层 **36 MB Intel H610 主板**（6,485 焊盘 / 6,646 过孔 / 32,427 走线）全量离线解析 + 13 条规则扫描仅 **4.14 s**；**383 passed, 7 skipped**（共 **393 项**测试）。

![dfm-guard Playground 2.0 2.5D 立体拼板预览](docs/assets/playground_25d.png)

---

## 它解决什么问题（为什么不是「AI 画板」）

官方演示聚焦「让 AI 从需求画板」；**dfm-guard 专注画完板子、点下单前的硬校验与降本闭环**——在板厂退单、加价单、SMT 阻焊桥连锡之前，用嘉立创产线阈值给出客观、可复现、带精确参数的修复与拼板方案：

- **确定性承诺**：`--deterministic` 模式下同输入多次扫描产出逐字节一致的 `violations.json`，可直接进 GitHub Actions CI 当门禁，也可通过 `dfm-guard mcp` / `SKILL.md` 被任意 Agent 调用。
- **工程安全边界（绝不瞎改板子）**：
  - `copy-first` 只改副本、纯 LF 写回，通过官方 `lceda-pro format validate` 零新增错误；
  - 绝不越权篡改 `LIB_Footprint` 封装库内部焊盘；
  - **防断网保护**：已连接走线的过孔禁止自动平移，自动降级为 `MANUAL`；
  - **防毁阻抗/载流保护**：电源、差分、时钟、射频等敏感网络与 `≥0.50mm` 宽走线禁止自动收窄。

---

## 快速上手

### 安装（Python 3.10+，仅依赖 `PyYAML`）

```bash
git clone https://github.com/mcw147w/dfm-guard.git
cd dfm-guard
pip install -e ".[dev]"
dfm-guard version
```

### 核心命令（CLI 共 **16 个子命令**）

> 完整命令清单（`scan` / `run` / `ci` / `fix` / `diff` / `rules` / `explain` / `coverage` / `doctor` / `group` / `cost` / `baseline` / `panelize` / `mix-panel` / `mcp` / `version`）与参数细则见 [完整 CLI 与架构手册](docs/CLI_REFERENCE.md)。

```bash
# 1. 扫描 + SMT 贴片预审（含盘中孔/小孔径过孔检测）+ SARIF 输出
dfm-guard scan --geometry cases/official/extracted.json --smt-audit --sarif out/dfm.sarif --out out/official

# 2. 直读 .eprj3 工程（无桌面端时自动离线回退解析 .epcb2）
dfm-guard scan --project third_party/aidileide/case1-blink-baseline/blink.eprj3 --out out/blink

# 3. 修复 → 复验闭环（含防断网 / 防毁阻抗保护）
dfm-guard scan --geometry cases/case1_clearance/extracted.json --apply --out out/case1

# 4. 单板拼板求解（TOP-3 方案对比、100×100mm 特价框与 V-CUT 边沿冲突联动）
dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/panel.html

# 5. 国内站（CNY）/ 海外站（USD）多工艺全景比价矩阵
dfm-guard cost --geometry cases/official/extracted.json --matrix --region cn

# 6. 多板混拼（含国内站多款混拼工程费提示）与零依赖 stdio MCP Server
dfm-guard mix-panel --help
dfm-guard mcp
```

---

## 真实官方板离线实测

直接拉取嘉立创官方 `easyeda/easyeda-viewer/samples` 真板验证离线解析、内嵌封装展开与 OBB 精度（详见 [真板实测反馈](docs/REAL_BOARD_FEEDBACK.md) · [基准压测](docs/BENCHMARKS.md)）：

| 官方真实工程 | 离线展开焊盘 | 落入板框比例 | 解析 + 扫描耗时 | `clearance_track` 误报收敛 |
|---|---:|---:|---:|---:|
| **立创·地奇星 RA6E2（PCB1，含 45° LQFP-48）** | `175` | `100%` | **99.9 ms** | `123 → 2`（-98.4%） |
| **Intel H610 电脑主板（36.05 MB，6 层）** | `6,485` | `100%` | **4.14 s** | `19,304 → 940`（-95.1%） |
| **官方 4 层参考板（`cases/official`）** | `719` | `100%` | **~130 ms** | `0` 违例（SMT 预审通过） |

---

## 13 条工艺规则与 SMT 预审

内置 **13 条工艺规则**（支持 `jlc_default` / `jlc_4layer` / `jlc_2oz` / `jlc_black_mask` 四套工艺预设，详见 [规则说明](docs/RULES.md)）：

| 类别 | 规则 ID | 级别 | 嘉立创产线口径 |
|---|---|---|---|
| 间距 | `clearance_pad_pad` / `via_to_pad` / `clearance_via_via` / `clearance_track` | `fatal` | 1oz 外层异网铜间距 `≥0.10 mm`（多层 `0.09 mm`），孔边到孔边 `≥0.20 mm` |
| 钻孔 | `via_annular_ring` / `drill_to_copper` | `fatal` | 过孔单边环宽 `≥0.05 mm`（外径-内径 `≥0.10 mm`），孔壁到异网铜 `≥0.20 mm` |
| 阻焊与装配 | `soldermask_bridge` / `paste_aperture` / `silk_on_pad` | `fatal` / `cost` | LDI 1:1 开窗（`0.00 mm` 补偿），绿油阻焊桥 `≥0.10 mm`（黑白油 `0.13 mm`） |
| 线宽与拼板 | `trace_width` / `board_edge_margin` / `panel_spacing` / `vcut_margin` | `fatal` / `cost` | 线宽 `≥0.10 mm`；锣边 `≥0.20 mm`；V-CUT 距铜 `≥0.40 mm`；邮票孔间距 `≥1.60 mm` |

**SMT 贴片预审（`--smt-audit`）**：同步检查导轨夹持区（3mm 避让与 5mm 工艺边保护）、细间距激光钢网厚度（0.10 / 0.12 mm）、**盘中孔（Via-in-Pad，2/4 层提醒 vs 6 层免费）**、**`<0.30 mm` 高密小孔径过孔加价界限**、双面贴片阴阳拼省费（支持 `--region cn|intl` 双口径）以及基础库/扩展库换料费核对。

---

## 工艺阈值从哪来

全部集中在 `config/jlc_default.yaml`（换板厂只需复制修改 YAML 并传入 `--config`，无需改代码）：

```yaml
manufacturer: JLC
version: "2026.12-jlc-verified"
source_url: "https://www.jlc.com/portal/vtechnology.html"

min_pad_to_pad_mm: 0.10              # 官方 1oz 单双面板硬下限
min_via_to_pad_mm: 0.10              # 过孔焊盘到异网焊盘最小间距（1oz 单双面 0.10 / 多层 0.09）
min_via_to_via_mm: 0.10              # 异网过孔焊盘边到边最小间距
min_hole_to_hole_mm: 0.20            # 过孔孔边到孔边最小间隙
min_annular_ring_mm: 0.05            # 过孔单边最小环宽（官方外径比内径大 ≥0.10mm，最小 0.15/0.25 合规）
min_pth_annular_ring_mm: 0.18        # 有铜插件孔单边焊环极限（双面 0.18 / 多层 0.15）
min_pth_hole_to_hole_mm: 0.45        # 插件孔孔边到孔边最小间隙
min_drill_to_copper_mm: 0.20         # 孔壁到铜最小距离
min_soldermask_bridge_mm: 0.10       # 阻焊桥最小宽度（1oz 彩色油墨；黑白需 0.13）
soldermask_expansion_mm: 0.00        # 嘉立创 2025-06 起全面 LDI 1:1 开窗（单边补偿 0.00mm）
min_trace_width_mm: 0.10             # 最小线宽（单双面 0.10 / 多层 0.09）
min_board_edge_margin_mm: 0.20       # 官方锣边 0.20（V 割处另需 0.40）
paste_aperture_ratio_min: 0.90       # 钢网开窗面积比下限
paste_aperture_ratio_max: 1.10       # 上限
min_track_to_track_mm: 0.10          # 异网走线边到边最小间距
min_track_to_pad_mm: 0.10            # 走线到异网焊盘最小间距
min_auto_confidence: 0.80            # 低于该置信度的修复动作自动降级为 MANUAL 转人工
min_panel_spacing_mm: 1.60           # 拼板间距下限（邮票孔默认 1.6/2）
min_panel_rail_mm: 3.00              # 工艺边最小宽度
min_panel_rail_smt_mm: 5.00          # SMT 需要的工艺边宽度
vcut_min_tab_mm: 2.00                # V-CUT 连接筋最小宽度（官方极限 2mm）
vcut_clearance_mm: 0.40              # 器件/铜到 V-CUT 线最小距离（官方 0.4）
```

来源：<https://www.jlc.com/portal/vtechnology.html> · <https://www.jlcsmt.com/>（抓取核对日期：2026-12-08）。国内/海外站计价与工艺阶梯参数集中于 `data/jlc_spec_2026.json`。

---

## 测试

```bash
pytest tests/ -q
python scripts/self_audit.py
python scripts/doc_consistency_audit.py
```

当前实测：**383 passed, 7 skipped**（共 **393 项**，`7 skipped` 均为依赖本机 `lceda-pro` 桌面客户端的集成校验用例）。三个内置案例（`case1_clearance` / `case2_mask` / `case3_baseline`）及全套文档一致性、确定性哈希与无回归自检均通过。

---

## 延伸文档与许可证

- [完整 CLI 与架构手册](docs/CLI_REFERENCE.md) · [13 条规则细则](docs/RULES.md) · [设计文档](docs/DESIGN.md)
- [真实板实测反馈](docs/REAL_BOARD_FEEDBACK.md) · [基准压测](docs/BENCHMARKS.md) · [竞品对比](docs/COMPETITOR-REPORT.md) · [参赛提交说明](docs/SUBMIT.md)
- 许可证：[Apache-2.0](LICENSE)
