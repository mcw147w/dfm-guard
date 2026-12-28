# P2 四块已清权 MIT 真实开源板端到端闭环实证

> 验收日期：2026-12-24（UTC+8）｜工具版本：`dfm_agent v0.7.3`｜官方 CLI：`JLCEDA Pro 4.1.128.eafc08c8`（`OFFLINE` 模式）
> 本文仅收录固定 Git Commit、具备明确 `MIT` 开源许可的公开真实板脱敏实证；**不包含** `RA6E2`、`breath555`、`Prompt Badge`、`Doctor` 旧夹具等暂缓清权样本，也不包含本机绝对路径。

> **后续资料**　[局部几何与参数预估](validation/field-notes.md) · [原生阴阳拼编辑器和 CAM 记录](validation/render/README.md)。本页末尾为早期询价方案。正式对照改为同量 30 片和 150 片，详见[四笔询价表](validation/README.md)。

## 1. 选定真板与权利链

全部 4 组实验均在隔离副本上运行；3 个源板家族共 15 个工程文件与 2 份上游 `MIT LICENSE` 前后 SHA-256 100% 一致，未修改原件。

| 案例 | 工程标识 | 上游仓库与固定 Commit | 许可 | 尺寸 / 实际铜层 | 源 PCB SHA-256（前 16 位） |
|---|---|---|---|---|---|
| **A 自动安全修复** | `candidate_agent_rev_a` (`open_io_module_rev_a.eprj3`) | [`linxi27667/agent-eda-flow`](https://github.com/linxi27667/agent-eda-flow/tree/fb441236815e7c0d1c26ed79307064250c25a8cc/examples/case3-industrial-io-spice-handoff/rev_a) @ `fb44123` | MIT | `40.64×22.86 mm` / top | `d8e497429ced8c2f` |
| **B 致命拒改 + 局部拓扑** | `candidate_agent_signoff_before` (`open_4layer_iot_signoff_before.eprj3`) | [`linxi27667/agent-eda-flow`](https://github.com/linxi27667/agent-eda-flow/tree/fb441236815e7c0d1c26ed79307064250c25a8cc/examples/case4-4layer-industrial-signoff/before_signoff) @ `fb44123` | MIT | `60.96×38.10 mm` / top, bottom | `e01a2543cd429718` |
| **C 规则拼板写回** | `candidate_specguard_dualldo` (`Case1_Industrial_DualLDO_Board.eprj3`) | [`downsslowly/SpecGuard-EDA`](https://github.com/downsslowly/SpecGuard-EDA/tree/29d50728555ffae131528e47f31fc060efbf5d3a/cases/Case1_Industrial_DualLDO_Board) @ `29d5072` | MIT | `37.08×28.45 mm` / 2L | `7e287a5a0f6f3699` |
| **D 三板混拼工程合并** | `DualLDO` + `MOSFET` + `DomesticLDO` | [`downsslowly/SpecGuard-EDA`](https://github.com/downsslowly/SpecGuard-EDA/tree/29d50728555ffae131528e47f31fc060efbf5d3a) @ `29d5072` | MIT | `37.08×28.45` + `37.08×28.45` + `37.08×16.51 mm` / 2L | `7e287a5a…` / `05613da7…` / `74387286…` |

### 从固定版本的外部副本复现

将环境变量指向上表两个固定版本的解压根目录，保留原始换行和根 LICENSE。也支持按案例标识命名的隔离工程目录。输出须为仓库与输入目录外的新目录。

```sh
python scripts/p2_real_boards_e2e.py --agenteda-dir "$AGENTEDA" --specguard-dir "$SPECGUARD" --out "$NEW_DIR"
```

脚本核对两份 MIT 许可和五个源 PCB 的原始字节摘要。所有写回都基于快照，前后比对五个工程中的每个文件。A/C 做增量比较与复扫，B 仅提取 3 mm 拓扑，B/D 对单文件做格式检查。D 复现的是零间距 V-CUT 排布，分板分析另行建议邮票孔。默认要求真实官方 CLI 成功。加 `--skip-official-cli` 只运行静态流程，结果显示 `static_only` 和 `not_checked`。输出包括 summary.json、report.md、局部拓扑及工程副本，仅留在已授权的外部目录。脚本不执行编辑器开板、下单或 JLCDFM 桌面终判。

## 2. 端到端实测结果

| 案例 | 扫描/求解与写回结果 | 真实 `lceda-pro 4.1.128` 格式校验 | 离线 headless 会话打开/关闭 |
|---|---|---|---|
| **A 自动安全修复** | `jlc_default`：`7 → 3`（`fatal 2 → 1`，`cost 5 → 2`）；写入 4 项（1 项 `narrow_trace` 目标 `e1a61baea7670457` + 3 项顶层 `ATTR` `shift_silk`），`deferred=0`；纯 LF 逐行 diff 仅改 **4 条记录**；磁盘复扫与内存完全一致（0 回归）。剩余 1 项 `fatal` 因无法安全自动收窄而保留人工确认 | **`passed` / `clean=true`**（`312 / 0 err → 312 / 0 err`，增量 `+0`） | **`open_ok=true`**（`974 ms`）→ `closed`（PCB 与 `.eprj3` 字节零变动） |
| **B 致命拒改 + 拓扑** | `jlc_default`：`13` 项（**`fatal=6`**：`clearance_pad_pad:1` / `clearance_track:4` / `drill_to_copper:1`；`jlc_4layer` 只读对照同为独立记录）；**6 项致命违例自动修改 0 项**，未生成危险改板副本；全部 6 项已提取 `3.0 mm` 局部拓扑与人工整改方案 | **`passed`**（`6 / 0 err / 5 warn / 1 info`） | —（未写出危险修复副本） |
| **C 规则拼板写回** | 原板朝向 `allow_rotate=False` 求解为 **`3×2 = 6 片/拼`**，整拼 **`84.17×95.34 mm`**（`≤100×100` 特价框，四边 5 mm 工艺边，利用率 **`78.9%`**）；板边 DFM `min_edge_margin=0.9322 mm`、`vcut_safe=true`、`recommended_cut=vcut`；纯 LF 逐行 diff 仅改 **1 条 `PANELIZE` 记录**，复扫 0 新增违例 | **`passed` / `clean=true`**（`1 / 0 err → 1 / 0 err`，增量 `+0`） | **`open_ok=true`**（`481 ms`）→ `closed`（PCB 与 `.eprj3` 字节零变动） |
| **D 三板混拼工程合并** | `100×100` 特价框内一次性合并 3 块真实工业板为 **`47.08×83.41 mm`**（四边 5 mm 工艺边，放置 3 块，利用率 **`69.3%`**）；自动识别 `full_vcut_feasible=false → recommended_cut=stamp`；合并 `.epcb2` 为 `566,844 B` 纯 LF 无 CRLF；静态重解析：走线 `132=132`、过孔 `8=8`、焊盘 `103`（96 原板焊盘 + 7 定位/Mark 孔）、丝印 `70` | **`passed`**（`49 / 0 err / 48 SCHEMA_REQUIRED warn / 1 REF_UNVERIFIABLE info`） | **`open_ok=true`**（`535 ms`）→ `closed`（`7 ms`，PCB 与 `.eprj3` 字节零变动） |

## 3. 嘉立创官网实盘查价参数单（待作者实查截屏，不下单）

> **严格边界**：仓库内置面积公式（单/双面板 `410 元/㎡`）仅作初筛估算（例如真板 C 在 30 片时单板净面积估算 ¥12.98 vs 加工艺边后 6 拼 ¥16.45），**未计特价券、工程费、钢网费、税费与运费，严禁对外宣称为真实节省**。请按下列参数在嘉立创官网计价器查实盘价并留存带日期截图后，使用 `scripts/compare_quotes.py` 做整数分对账。

### 3.1 真板 C：单板 vs 6 拼 V-CUT vs 邮票孔（FR-4 / 2L / 1.6 mm / 1 oz / 绿油 / 同表面工艺与税运）

| 组别 | 需求片数 | 单板出货 | 6 拼 V-CUT（四边 5 mm 工艺边） | 邮票孔对比（2 mm 间距，四边 5 mm） | 实盘报价（待填） |
|---|---:|---|---|---|---|
| Q30 | 30 片 | `37.08×28.45 mm` × 30 | `84.17×95.34 mm` × 5 拼 | `86.17×99.34 mm` × 5 拼 | 待填 |
| Q60 | 60 片 | `37.08×28.45 mm` × 60 | `84.17×95.34 mm` × 10 拼 | `86.17×99.34 mm` × 10 拼 | 待填 |
| Q100 | 100 片 | `37.08×28.45 mm` × 100 | `84.17×95.34 mm` × 17 拼 | `86.17×99.34 mm` × 17 拼 | 待填 |

### 3.2 真板 D：3 笔单独打样 vs 1 张三板混拼（最易产生真实净降本，待官网核实）

| 组别 | 套数 | 单独下单（3 笔板费 + 3 套工程/钢网费） | 合并三板混拼（1 笔板费 + 1 套钢网） | 实盘单独总价（待填） | 实盘混拼总价（待填） |
|---|---:|---|---|---|---|
| M5 | 5 套 | DualLDO×5 + MOSFET×5 + DomesticLDO×5 | `47.08×83.41 mm` × 5 拼 | 待填 | 待填 |
| M10 | 10 套 | DualLDO×10 + MOSFET×10 + DomesticLDO×10 | `47.08×83.41 mm` × 10 拼 | 待填 | 待填 |
| M30 | 30 套 | DualLDO×30 + MOSFET×30 + DomesticLDO×30 | `47.08×83.41 mm` × 30 拼 | 待填 | 待填 |

## 4. 2026-12-24 干净导出全量门禁基准（`d92a25d`）

在 `d92a25d` 干净导出树（`core.autocrlf=false`，外置 `--basetemp`，本机真实离线 `lceda-pro 4.1.128`）实测：
- `PROVENANCE.json` 验签：**85/85 通过**（`root_sha256=c078814d7107fdca...`）；
- 全量 `pytest`：**`871 collected`，`869 passed`，`2 skipped`，`0 failed`（`103.50s`）**；
  - 唯一 2 项跳过：`shapely` 未安装（1 项）、多块真实开源 `.eprj3` 样本未落盘（1 项）；
- 最新扩展候选包（`1d51a483...`，24,643 B）5/5 成员与 `d92a25d` 干净重建内容完全一致（`LICENSE`、`dist/index.js`、`extension.json`、`images/logo.png` 逐字节相等，`iframe/panel.html` LF 规范化后相等）。

## 5. 官方 Gerber / 钻孔试点导出（供 JLCDFM 桌面客户端终判）

已通过真实 `JLCEDA Pro 4.1.128 OFFLINE` 的 `pcb_ManufactureData.getGerberFile`（`mm`、`4:5`、含 PTH/NPTH 钻孔与钻孔表）零弹窗导出两块已清权 MIT 试点板（源板前后 SHA-256 100% 不变）：

| 试点板 | 文件名 | 大小 | SHA-256 | 包含层与钻孔文件 |
|---|---|---:|---|---|
| **真板 A** | `case_A_open_io_module_rev_a_Gerber.zip` | 10,311 B | `d113ee910e476a66724ccfc0f6e586133d25430b833976ae4b0928eaddd69360` | 10 个文件：`GKO/GBL/GBO/GBS/GDD/GTL/GTP/GTO/GTS` + `PCB下单必读.txt`（该板无钻孔） |
| **真板 C** | `case_C_Industrial_DualLDO_Gerber.zip` | 34,851 B | `a3152b0d96e492e2cf0d767f75068d6b4602219ea605f5900bb91fa898db88a1` | 14 个文件：上述全套 Gerber/文档层 + `GDL` + `Drill_NPTH_Through.DRL`、`Drill_PTH_Through.DRL`、`Drill_PTH_Through_Via.DRL` |

> 上述 ZIP 为 JLCDFM 桌面端离线终判输入包；**导出成功不等于制造终判通过**。

## 6. 证据边界声明

- **已验证**：4 块已清权 MIT 真板的离线解析、安全修复写回、致命拒改与局部拓扑、规则拼板与三板混拼工程合并、真实 `lceda-pro 4.1.128` 离线 `format validate` 校验与 headless 会话打开/关闭。
- **尚未验证（绝不混称）**：官方 JLCDFM 桌面客户端 Gerber/CAM 制造终判、嘉立创官网实盘报价截图、外部多模型同题盲测、真实硬件开发者试用、可见 GUI 手动打开拼板副本截图、远端三系统 CI 复跑。
