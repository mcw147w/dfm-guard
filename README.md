# DFM Guard · PCB 打样前检查与拼板

**两根铜线都离焊盘太近，为什么一根能收窄，另一根必须改道？** 在公开 I/O 板上，DFM Guard 找出 7 处问题，只在副本上改动 1 条走线和 3 处丝印。复扫还剩 3 处，其中 1 处致命风险交给工程师处理。[查看两处走线的实测间距](docs/validation/field-notes.md)

面向 PCB 工程师、AI 画板助手和 CI。默认离线只读，覆盖 **15 条内置规则**，可通过 CLI、MCP 和嘉立创 EDA 扩展调用。无需模型或 API 密钥即可运行。制造终审仍需 JLCDFM 和板厂确认。

**#嘉立创EDA AI生态热身赛** · 工具生态赛道　|　[评审导览](docs/OVERVIEW.md) · [目标验收表](#目标验收表) · [Windows 离线试用](docs/OFFLINE-TRIAL.md) · [CI 状态](https://github.com/mcw147w/dfm-guard/actions/workflows/ci.yml?query=branch%3Amain)

| 想了解什么 | 已有结果 | 直接查看 |
| --- | --- | --- |
| 哪些地方不该自动改 | B 板有 6 处致命问题，全部保留人工处理，提供局部拓扑 | [公开板 A–D](docs/P2-REAL-BOARDS-E2E.md) |
| 混拼一定更便宜吗 | 三款板各做 30 片时，混拼预估小计反而高 19.52 元。未含完整税运费 | [价格明细与复算输入](docs/validation/field-notes.md) |
| 需求从 30 片变为 31 片 | 每张 6 片，所需整拼从 5 张增至 6 张，多出 5 片 | [阴阳拼板与 18 项复核](docs/PANEL-GUIDE.md) |
| 导出的板是否真的翻面 | C 板竖轴六拼、横轴十二拼有编辑器原图和分层 CAM 数据 | [对照图及工艺限制](docs/validation/render/README.md) |
| AI 能否准确复述结果 | 四家模型在公开三题上的历史严格 stdio 结果为 3/3、3/3、3/3、2/3 | [逐题结果与失败原因](docs/MODEL-TRIALS.md) |

[![C 板竖轴六拼在嘉立创 EDA 中的 2D 预览](docs/validation/render/c100-preview.png)](docs/validation/render/README.md)

*同一行左侧正面、右侧反面。点击查看画布原图和分层 CAM 记录。*

### 在本机打开工作台

**Windows 快捷入口**　完整解压后，双击根目录的 `Start-DFM-Guard.cmd`。源码版需要 Python 3.10+ 和 PyYAML 6+，优先使用已有的 `.venv`。[Windows x64 便携包](docs/WORKBENCH-WINDOWS.md)可从指定提交制作，内含隔离的 Python 运行时。两种入口都不会替你安装软件。

第一次安装源码时，在终端执行以下命令。浏览器将打开本地页面。三组公开样例随仓库提供，无需上传自己的工程。要写回 C 板还需指定样板和官方 CLI。

```bash
git clone https://github.com/mcw147w/dfm-guard.git
cd dfm-guard
python -m pip install -e .
python scripts/screen_demo/client.py
```

进入「投板预检」，依次点「连接 MCP」「扫描样板 01」「内存修复并复扫」。再切换到「三例对照」，看看为什么样板 02 仍要人工处理。用「保存本次结果」下载 JSON，历史模型和报价记录不会混入本次数据。[首次使用与匿名反馈](docs/validation/first-run.md)

**版本区别**　主分支包含原生阴阳拼写回、18 项复核和本地工作台。下方预发布包早于这些改动，适合离线体验基础扫描。

**[v0.8.0-rc.1 预发布](https://github.com/mcw147w/dfm-guard/releases/tag/v0.8.0-rc.1)** · 包内版本 `0.8.0` · [源码 2e1898e](https://github.com/mcw147w/dfm-guard/tree/2e1898e0b66c139979a11d8e5e1dd14ffcb7c57e) · [CI #51，9/9 作业成功](https://github.com/mcw147w/dfm-guard/actions/runs/51897605910)

**[下载 Windows x64 离线试用包（rev2）](https://github.com/mcw147w/dfm-guard/releases/download/v0.8.0-rc.1/DFM-Guard-0.8.0-rc1-Win64-Offline-Trial-rev2.zip)** · [安装与校验](docs/OFFLINE-TRIAL.md) · [盲测、制造复检与询价空表](docs/validation/README.md)

试用包需要 64 位 CPython 3.12，含 PyYAML 和三个合成案例。解压后打开 `START-HERE.md`，无需提供 PCB 或登录 EDA。独立真板盲测、修后制造复检和六拼正式报价仍待核实。

[![tests](https://img.shields.io/badge/tests-996%20collected-blue)](#测试)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](#快速上手)
[![license](https://img.shields.io/badge/license-MITNC--1.0%20(No%20Claude)-blue)](LICENSE)
[![rules](https://img.shields.io/badge/rules-15-orange)](#15-条内置规则13-条工艺几何--2-条物理查表与-smt-预审)

---

## 30 秒看懂价值

- **零安装离线可视化工作台 + 本地伴侣 Web 面板**：双击打开预生成的 [`docs/demo/workbench.html`](docs/demo/workbench.html)，或运行 `dfm-guard serve` 后浏览器直开 `http://127.0.0.1:18765/panel`（自动发现真板与案例下拉切换、查看 3 mm 四向净空拓扑、单板/多板混拼与 SMT 预审）。
- **在 CI 或 AI 工作流中检查工程**：本地规则可在提交前运行，`dfm_local_context` 给出附近器件和四向净空。`dfm-guard diff-jlcdfm` 用于与已有报告对账。见[规则覆盖范围](docs/COVERAGE_MATRIX.md)。
- **开箱零客户端依赖**：`--project` 在无 `lceda-pro` 桌面端时**自动离线回退解析 `.epcb2`**（含内嵌封装库全展开、底层 Y 镜像旋转、6 层内电层隔离与 45° 旋转焊盘精确 OBB）；开启 GitHub Pages 即可浏览器直开 [交互式 SVG 拼板工作台 & 2.5D Playground](docs/demo/index.html)。
- **命令行演示**（样板扫描、修复预演与拼板用量估算）：
  ```bash
  pip install -e ".[dev]"
  python scripts/demo_30s.py
  ```
- **高密度压测**：合成复杂铺铜、10,000 焊盘与 8,000 元件网络用例均有历史性能记录。外部参考板与商用主板的既有压测仅作历史工程记录，未完成清权的素材不用于参赛演示；性能不是制造终审结论。详见[基准压测](docs/BENCHMARKS.md)。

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

普通 wheel 安装也可直接用 `dfm-guard run` 运行下方三个自制案例，默认结果写入当前目录的 `out/`。其余引用仓库相对路径的示例需要对应工作副本及输入。安装包不附带第三方工程。

### 核心命令（CLI 共 **19 个子命令**）

> 完整命令清单（`scan` / `run` / `ci` / `fix` / `diff` / `rules` / `explain` / `coverage` / `doctor` / `group` / `cost` / `baseline` / `panelize` / `mix-panel` / `demo` / `diff-jlcdfm` / `serve` / `mcp` / `version`）与参数细则见 [完整 CLI 与架构手册](docs/CLI_REFERENCE.md)。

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

## 三个可运行的测试案例（含预期结果）

所有案例均可在无桌面客户端环境下直接运行，预期数字由 `tests/test_cases.py` 与 `scripts/doc_consistency_audit.py` 双重锁死：

| 案例 | 运行命令 | 修复前预期结果 | `--apply` 自动修复后预期 |
|---|---|---|---|
| **案例 1：间距/线宽坏板** (`case1_clearance`) | `dfm-guard run case1_clearance --apply` | **共 3 条**（致命 **3** / 加价 0 / 拖延 0） | 已应用 **3/3（100%）** → 修复后 **0 条**，新增回归 **0** |
| **案例 2：阻焊与装配混合板** (`case2_mask`) | `dfm-guard run case2_mask --apply` | **共 3 条**（致命 **1** / 加价 **2** / 拖延 0） | 已应用 **2/3（66.7%）**，转人工 **1 条** → 修复后 **1 条（致命 0 / 加价 1）**，新增回归 **0** |
| **案例 3：合规基准板** (`case3_baseline`) | `dfm-guard run case3_baseline` | **共 0 条**（零误报，退出码 `0`） | 无需修复（验证不误报） |

> 另附真实 `.eprj3` 工程离线直读：`dfm-guard scan --project third_party/aidileide/case1-blink-baseline/blink.eprj3 --out out/blink`（自动离线展开 `.epcb2` 内嵌封装库，无需启动客户端）。

---

## 目标验收表

下表同时列出本地实测和 GitHub Actions 记录。旧版成绩仅适用于标注的版本，测试收集数不等于通过数。

| 指标 | 目标值 | 实测值 | 验证方式 |
|---|---|---|---|
| 单元 / 集成测试 | Windows Python 3.12.10 | **996 collected**，当前提交结果请查 GitHub Actions | `python -m pytest tests/ -q` |
| 连续开发记录 | 真实连续 Commit | [按时间查看提交记录](https://github.com/mcw147w/dfm-guard/commits/main/)（浅克隆仅含部分历史） | `git rev-list --count HEAD` |
| 工艺规则数量 | ≥ 10 条 | **15 条**（13 工艺几何 + 2 物理查表；+ **7 套内置工艺预设**：`jlc_default` / `jlc_4layer` / `jlc_6layer` / `jlc_hdi` / `jlc_2oz` / `jlc_black_mask` / `jlc_2026q1`（季度锁定快照）） | `dfm-guard rules` |
| 案例 1 检出与修复 | 3 条 / 零致命残留 | **3 条（致命 3）→ 修复后 0 条**（100% 自动，0 回归） | `dfm-guard run case1_clearance --apply` |
| 案例 2 检出与修复 | 3 条 / 零致命残留 | **3 条（致命 1 / 加价 2）→ 致命 0**（2/3 自动，1 转人工，0 回归） | `dfm-guard run case2_mask --apply` |
| 案例 3 误报数 | 0 条 | **0 条**（退出码 0） | `dfm-guard run case3_baseline` |
| 单板扫描性能（官方 4 层板） | ≤ 30 s | **~130 ms**（0 违例，SMT 预审通过） | `dfm-guard scan --geometry cases/official/extracted.json --smt-audit` |
| 极限压测（1 万焊盘带修复） | ≤ 30 s | **4.71 s**（21×600 顶点铺铜 **112 ms**，8k 网络连通门禁 **123 ms**） | `python synth_pcb/bench_perf_cliffs.py` |
| 合成基准双轨精度（`synth_pcb`） | Recall 100% / 零禁止误报 | `extracted.json` 与 `.eprj3` 双轨 **Recall=1.00 / F2=1.00 / FFP=0** | `python synth_pcb/run_deep_eval.py` |
| 结果确定性 | 同输入逐字节一致 | **通过**（`--deterministic` 两次输出 SHA-256 一致） | `python scripts/self_audit.py` |
| 写回安全边界 | 官方校验零新增错误 | **通过**（`copy-first` + 纯 LF，`lceda-pro format validate` 增量 `+0`） | `pytest tests/test_project_writer.py -v` |
| 零依赖 stdio MCP Server | 标准 JSON-RPC 2.0 | **通过**（暴露 14 个确定性工具（含 `dfm_local_context` 局部拓扑上下文），支持 Agent 直接调用） | `pytest tests/test_mcp_server.py -v` |

---

## 三个合成样例与公开板实测

下表为第一方合成样例的历史扩展扫描记录，显示修复前的结果。真实板和价格对照分别列在表后。

| 第一方可复现案例 | 预期违例 | R1 实机扫描 |
|---|---|---|
| case1_clearance | Fatal 3 / Cost 0 / Delay 0 | 相符 |
| case2_mask | Fatal 1 / Cost 2 / Delay 0 | 相符 |
| case3_baseline | Fatal 0 / Cost 0 / Delay 0 | 相符 |

另见四个已清权 MIT 真实板的独立工程闭环记录 [P2-REAL-BOARDS-E2E.md](docs/P2-REAL-BOARDS-E2E.md)。既有外部板压测归档在 [BENCHMARKS.md](docs/BENCHMARKS.md)，未完成清权的素材不用于公开演示；估算不等于官网报价。

> **AI 语义改板协同（`dfm_local_context`）**：遇到转人工（`MANUAL`）或复杂违例时，Agent 调用 MCP 工具 `dfm_local_context` 即可拿到半径 `3 mm` 内的器件位号、差分/电源/时钟敏感网络标签与四向（±X / ±Y）可用净空余量，结合电路语义给出可落地的改板建议，而非泛泛报错。
> **适用边界**：引擎面向 **2–4 层常规板与 AI 生成板**的下单前只读门禁。上表为第一方实机扫描记录；参赛仅使用第一方案例及单独确认授权的真实板。超复杂板压测见[基准压测](docs/BENCHMARKS.md)与[真板实测反馈](docs/REAL_BOARD_FEEDBACK.md)，量产终审以嘉立创官方 JLCDFM 为准。
---

## 15 条内置规则（13 条工艺几何 + 2 条物理查表）与 SMT 预审


> **dfm-guard 查两类问题：工艺几何（这根线、这个孔、这个间距，嘉立创能不能造）和物理查表（这根线通 2 A 够不够宽、这两个电压网络离得够不够远）。** 前 13 条对照嘉立创工艺参数，后 2 条对照 IPC-2221 查表 / 用户显式配置，出处都写在每条违例里。EDA 自带 DRC 检查你画的线有没有违反自己设的规则；dfm-guard 检查这根线在真实电流和真实工厂里站不站得住。两者互补，不互相替代。

内置 **15 条内置规则（13 条工艺几何 + 2 条物理查表）**（支持 **7 套内置工艺预设**：`jlc_default` / `jlc_4layer` / `jlc_6layer` / `jlc_hdi` / `jlc_2oz` / `jlc_black_mask` / `jlc_2026q1`（季度锁定快照），详见 [规则说明](docs/RULES.md) · [官方工艺对账表](docs/RULE-TO-JLC-SPEC.md)）：

| 类别 | 规则 ID | 级别 | 嘉立创产线口径 |
|---|---|---|---|
| 间距 | `clearance_pad_pad` / `via_to_pad` / `clearance_via_via` / `clearance_track` | `fatal` | 1oz 异网焊盘/过孔间距 `≥0.10 mm`（多层线宽/线距 `0.09 mm`），孔边到孔边 `≥0.20 mm` |
| 钻孔 | `via_annular_ring` / `drill_to_copper` | `fatal` | 过孔单边环宽 `≥0.05 mm`（外径-内径 `≥0.10 mm`），孔壁到异网铜 `≥0.20 mm` |
| 阻焊与装配 | `soldermask_bridge` / `paste_aperture` / `silk_on_pad` | `fatal` / `cost` | LDI 1:1 开窗（`0.00 mm` 补偿），绿油阻焊桥 `≥0.10 mm`（黑白油 `0.13 mm`） |
| 线宽与拼板 | `trace_width` / `board_edge_margin` / `panel_spacing` / `vcut_margin` | `fatal` / `cost` | 线宽 `≥0.10 mm`；锣边 `≥0.20 mm`；V-CUT 距铜 `≥0.40 mm`；邮票孔间距 `≥1.60 mm` |

> **关于丝印字高告警（`silk_on_pad`）**：字符高度检查（默认 `< 1.00 mm`）属于 `cost` 良率提示而非 `fatal` 退单项；高密板常见 `0.86 mm` 位号字，可通过工艺配置项 `min_silk_text_height_mm`（如设为 `0.80`）按板厂偏好灵活放宽，不干扰 `fatal` 门禁。

**SMT 贴片预审（`--smt-audit`）**：同步检查导轨夹持区（3mm 避让与 5mm 工艺边保护）、细间距激光钢网厚度（0.10 / 0.12 mm）、**盘中孔（Via-in-Pad，2/4 层提醒 vs 6 层免费）**、**`<0.30 mm` 高密小孔径过孔加价界限**、双面贴片阴阳拼省费（支持 `--region cn|intl` 双口径）以及基础库/扩展库换料费核对。

---

## 工艺阈值从哪来

全部集中在 `config/jlc_default.yaml`（换板厂只需复制修改 YAML 并传入 `--config`，无需改代码）：

```yaml
manufacturer: JLC
version: "2026.12-jlc-verified"
source_url: "https://www.jlc.com/portal/vtechnology.html"

min_pad_to_pad_mm: 0.10              # 官方 1oz 单双面板硬下限
min_via_to_pad_mm: 0.10              # 过孔焊盘到异网焊盘最小间距（1oz 全层 0.10）
min_via_to_via_mm: 0.10              # 异网过孔焊盘边到边最小间距
min_hole_to_hole_mm: 0.20            # 过孔孔边到孔边最小间隙
min_annular_ring_mm: 0.05            # 过孔单边最小环宽（官方外径比内径大 ≥0.10mm，最小 0.15/0.25 合规）
min_via_drill_mm: 0.15               # 常规过孔最小成品孔径（HDI 激光微孔 0.075 见 jlc_hdi）
min_via_pad_mm: 0.25                 # 常规过孔最小外径（HDI 0.20 见 jlc_hdi）
min_npth_annular_ring_mm: 0.45       # 无铜孔若带铜环时的最小单边环宽
castellated_min_board_mm: 10.0       # 半孔单板最小长宽下限
castellated_min_drill_mm: 0.50       # 半孔最小钻孔径
castellated_copper_clearance_mm: 1.00 # 半孔到非半孔异网铜最小间距
min_silk_text_height_mm: 1.00        # 丝印字符高度良率提示下限（高密 6 层为 0.86）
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
current_temp_rise_c: 20.0            # 允许温升（℃），IPC-2221 载流查表默认 20℃
current_copper_oz: 1.0               # 铜厚（oz），1oz≈1.37mil
net_currents: {}                     # 网络名 -> 电流(A) 映射；留空静默不报不猜
net_voltages: {}                     # 网络名 -> 电压(V) 映射；留空静默不报不猜
voltage_clearance_tiers: []          # 自定义压差档位（留空时默认查 IPC-2221B）
voltage_clearance_pairs: {}          # 指定网络对最小间距（最高优先级）
voltage_clearance_standard: "ipc2221b"  # 电压差间距标准：ipc2221b（Table 6-1 双源核验）或 user
voltage_surface_class: "B4"          # IPC-2221B 导体类别：B4(阻焊外层) / B2(裸铜外层) / B1(内层)
```

来源：<https://www.jlc.com/portal/vtechnology.html> · <https://www.jlcsmt.com/>（抓取核对日期：2026-12-08）。国内/海外站计价与工艺阶梯参数集中于 `data/jlc_spec_2026.json`。

---

> 注：`--sarif`、`--junit`、`--baseline`、`--fail-on` 与 `--deterministic` 均为 `scan` / `ci` 门禁子命令参数；`run` 子命令仅用于快捷体验内置案例，不接收 `--sarif` / `--junit`。

## 测试

```bash
pytest tests/ -q
python scripts/self_audit.py
python scripts/doc_consistency_audit.py
```

Windows Python 3.12.10 实测 **996 collected**，**994 passed, 2 skipped**。两项跳过分别因未安装 Shapely、缺少外部多板工程样本。 [历史分支 e7ab54b](https://github.com/mcw147w/dfm-guard/tree/e7ab54b) 补齐可选条件后通过了当时的全部 977 个用例。

历史 [CI #47](https://github.com/mcw147w/dfm-guard/actions/runs/51574206657) 中运行 pytest 的 7 个任务分别通过 921 项、跳过 6 项，之后文档审计失败，另有两个 macOS 作业取消。该记录只属于对应历史提交。

2026-12-25 的 [CI #49（0a3a568）](https://github.com/mcw147w/dfm-guard/actions/runs/51695209235) 九个 Windows、Ubuntu、macOS × Python 3.10–3.12 作业全部成功，0 失败、0 取消。R1 本地 Node 完整模拟 86/86、溯源 85/85；#49 每项 pytest 通过/跳过原因仍以同提交日志为准，不把 #47 的计数冒充 #49。

实际通过、失败和跳过以同一提交的独立运行记录为准。官方回执复核另见[工程格式校验](docs/FORMAT-VALIDATION.md)。本地结果不代表远端 CI 或制造验收。

### 开发与提交说明

> **提交历史说明**：前期提交（`v0.7.0` 及之前）在本地离线环境完成，作者邮箱未关联 GitHub 账号；自 `v0.7.1`（`7b02a2f`）起已绑定真实 GitHub 账号身份持续提交，为保持开发轨迹真实连续，历史提交保留原貌不重写。

---

## 分层评测

运行 `python scripts/benchmark_dfm.py audit --out out/p1-inventory` 盘点样本，或用 `python scripts/benchmark_dfm.py selftest --strict --out out/p1-check` 核对三份内置案例。输出目录须为新目录。[P1 评测说明](docs/P1-BENCHMARK.md) 区分历史记录、合成自检、固定候选复证和未见盲测。当前新增冻结盲测为 0 块。

## 延伸文档与许可证

第三方工程、评测数据和参考实现的许可范围见[来源清单](third_party/README.md)与[板级核验记录](docs/P0-THIRD-PARTY-AUDIT.md)。部分板图及其衍生展示仍待核实，暂缓整库、原始板和相关素材的再分发。

- [完整 CLI 与架构手册](docs/CLI_REFERENCE.md) · [15 条规则细则](docs/RULES.md) · [设计文档](docs/DESIGN.md)
- [冲金路线图（P0–P5）](docs/GOLD-ROADMAP.md) · [官方工艺对账表](docs/RULE-TO-JLC-SPEC.md) · [官方开源 DFM 扩展 40 板实跑对账](docs/OFFICIAL_PARITY.md) · [47 条历史标注混淆矩阵](docs/CONFUSION_MATRIX.md) · [规则覆盖矩阵与自定义 SDK](docs/COVERAGE_MATRIX.md) · [Agent MCP 闭环](docs/AGENT_DEMO.md) · [路线图](docs/ROADMAP_ONE_CORE_TWO_FRONTS.md) · [第三方语料基准（20 份真实导出路径 / 25 份合成自检）](docs/REAL_BOARD_BENCHMARKS.md) · [真实板实测反馈](docs/REAL_BOARD_FEEDBACK.md) · [基准压测](docs/BENCHMARKS.md) · [竞品对比](docs/COMPETITOR-REPORT.md) · [参赛提交说明](docs/SUBMIT.md)
- 许可证：[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)（`LicenseRef-MITNC-1.0`：允许除 Anthropic / Claude 及其关联方与爬虫外的任何个人和组织按 MIT 条款自由使用，明确禁止 Anthropic 用于模型训练、微调、蒸馏或评估；若任何排除方被迫、宣称法定例外或未经授权使用，须按第 2(c) 款保留至少 5 年不可篡改使用记录与哈希清单以供法律溯源；`third_party/` 第三方开源样本及引用的官方扩展保留原作者原始许可）
- 反爬与官方 IP 封禁：[robots.txt](robots.txt) · [ai.txt](ai.txt) · [tdmrep.json](.well-known/tdmrep.json) · [官方 IP/UA 封禁清单与防火墙/Nginx/Cloudflare 规则](security/anthropic_blocklist.json) · [加密溯源清单 PROVENANCE.json](security/PROVENANCE.json)

### 评审 FAQ：为什么敢查载流？别查错害人

> **答**：查表不是仿真——阈值来自公开标准 IPC-2221 的经验拟合式，实现后已与两个独立公开计算器完成双源对照才上线，完整对照表在 [`docs/IPC2221_CROSSCHECK.md`](docs/IPC2221_CROSSCHECK.md) 里任何人可复验；未在配置 `net_currents` 中声明电流的网络一律保持静默，不报不猜。
