# 竞品调研与方向决策报告

生成时间：2026-12-10
数据来源：GitHub API 实时查询 + 各仓库 README

---

## 一、市场规模

在 GitHub 搜「eprj3」得 **54 个仓库**，搜「嘉立创EDA AI生态热身赛」得 **71 个仓库**，
全部在 2026-12-09 ~ 12-10 有更新，说明**参赛者非常活跃，竞争激烈**。

我们（dfm-guard）当前：约 22 提交，代码量中等。

---

## 二、竞品全景（按方向分类）

### 2.1 生产包 / Gerber 等价核验（原计划方向 7）—— 已被占

| 仓库 | 规模 | 说明 |
|---|---|---|
| `zyx781/copperledger` 铜账 | 2764KB / 43提交 | 硬件工程可信判定与对账：板框↔Gerber 双向、焊盘+过孔↔Gerber flash、跨网连接、铜覆盖率 100% |
| `linxi27667/agent-eda-flow` | 7006KB / 37提交 / 6⭐ | 零依赖全栈引擎：17套叠层SI/PI、约束自动布局布线(100分DRC)、**Gerber/BOM/CPL 四源物理签核(24变异体100%召回)**、六重EMC门禁、50 CLI/53 MCP |

**结论：方向 7 不仅被占，而且被两家做得比我们的计划更深。**

### 2.2 回归检测 / 基线对比 —— 已被占

`zyx781/copperledger` 明确写「**证明修复没有引入回归**」——这与我们的 baseline 功能完全重叠。

### 2.3 DFM / ERC 检查 —— 拥挤

| 仓库 | 说明 |
|---|---|
| `naixi000777/eprj3-doctor` | 6 项体检（悬空网络、位号、封装、丝印、载流、BOM）|
| `682012/jlc-eprj3-doctor` | 离线 ERC/DFM/BOM linter + 语义 diff + MCP |
| `easyeda/eext-jlc-order-dfm-checker` | 官方 DFM 扩展 |
| `GeorgeZeng997/easyeda-pro-gemini` | PCB review + EMC 预合规 |

### 2.4 语义 diff —— 饱和

- `klein4861/boarddiff`（291KB / 39提交）
- `yakiooo/eda-diff-mcp`（25KB / **32⭐**，唯一高星）
- `7vLLL/eprj3diff`

### 2.5 引脚契约校验 —— 3 家在抢

- `tangyu2005/pinpact`
- `foxxo1001/PinContract`
- `155qqw/pin-contract-audit`

### 2.6 其他已覆盖方向

| 方向 | 代表仓库 |
|---|---|
| 叠层/阻抗 | `Sun-beining/lceda-hw-agent` |
| 物理场/EMC | `Absurdity233/PhysPCB-Agent` |
| 原理图 ECO/改版 | `1demon5/refit`、`shangww1/schematic-eco-revision` |
| 替代料/BOM | `Killuazyt/lceda-ldo-substitute-checker`、`downsslowly/SpecGuard-EDA` |
| 视觉检查 | `whycantiusemyname/eprj3-lens`（1907KB / 57提交）|
| SMT 省钱 | `aidileide/eprj3-eco-pilot`（32提交）|
| 全流程 Agent | `gjjjjjjjjy/easyboard`（**24⭐**）、`linxi27667/agent-eda-flow` |
| 艺术 PCB | `snsididjdjsjsj/lceda-art2pcb` |
| 布局精修 | `lemonsana/layout-polish-agent` |
| 评审 Agent | `WeiZhuoFeng/jlc-review-agent` |

---

## 三、仍然空白的 5 个方向

| # | 方向 | 比赛覆盖 | 全球覆盖 | 官方列 |
|---|---|---|---|---|
| ① | **拼板与 V-CUT 自动编排** | 0 | 6-7（无 .eprj3） | 否（自选） |
| ② | **DFT 测试点 + 针床治具生成** | 0 | 少 | ✅ 方向 8 |
| ③ | **DFM 告警聚类/误报治理** | 0 | 0 | 否 |
| ④ | **板厂工艺参数版本追踪** | 0 | 0 | 否 |
| ⑤ | **工程文档自动生成（设计意图提取）** | 0 | 少 | 否 |

---

## 四、推荐：① 拼板与 V-CUT 自动编排

### 4.1 为什么

- 比赛 71 仓库零覆盖
- 全球仅 6-7 个项目，且没有 .eprj3 原生的
- 工程师手工拼板 1-2 小时/块，是真实高频痛点
- 结果可量化（材料利用率、成本节省）
- 可验证（生成的拼板能被 CLI 打开、跑 DRC）

### 4.2 技术方案

```
输入：单板 .eprj3/几何 + 板厂拼板规格
计算：2D 装箱（MaxRects 优先，必要时遗传算法）
输出：
  ① 最优排布（2×4 / 3×3 / 旋转 90° 混排 / 阴阳拼）
  ② 材料利用率、成本节省（对接已实现的 cost.py）
  ③ V-CUT 线 + 连接筋宽度（对接已有 vcut 规则）
  ④ 可下单的 .eprj3 拼板工程
```

### 4.3 已具备的基础

- 静态解析 .epcb2 拿板框（已验证）
- config 已有 min_panel_spacing_mm / vcut_min_tab_mm / min_panel_rail_mm
- PANELIZE 记录结构已摸清（row/column/rowSpacing/columnSpacing/stampHole*）
- terminal_ui 可展示方案
- cost.py 可算节省

### 4.4 风险

- 生成 .eprj3 拼板工程是难点（可借 easyeda-eprj3-skill）
- 装箱算法要调优
- 工作量估计 7-10 天

---

## 五、备选：② DFT 测试点 + 针床治具（官方方向 8）

- 官方明确列出，比赛零覆盖
- 难度更高（测试覆盖率计算 + 治具几何生成）
- 适合赌官方方向

---

## 六、结论

1. 原计划的 **DFM 检查**、**基线回归**、**Gerber 等价** 三个方向都已被占，且对手规模更大
2. 唯一确认的空白是 **拼板与 V-CUT 自动编排**
3. 建议转向 ①，把已有能力（板框解析、成本估算、V-CUT 规则、终端 UI）全部复用

---

## 七、2026-12-12 二次全网复核（73 个参赛仓库）

通过 GitHub API 实时复核截至 `2026-12-12` 的全部 **73 个参赛仓库**：

1. **拼板编排（Panelization）依然为 0 竞品**：
   - `For-Zer/fr4-panel-agent`（190KB）做的是机箱前面板（Front Panel 外壳挡板开孔），不是 PCB 量产拼板；
   - `roshaninoida2233-cloud/jlc-pilot`（4.7MB）与 `aidileide/eprj3-eco-pilot`（4.1MB）均在 AI Agent 赛道做 SMT 扩展库换基础库省换料费，未涉及 PCB 拼板排布与 V-CUT 贯通求解；
2. **备选方向 ② 已被重兵占领**：`XinOrigin/pogoforge`（52MB）已覆盖 1:1 三层机电针床治具编译，验证了坚持方向 ①（拼板求解主角化）的正确性；
3. **同名区分**：场上存在同名 AI Agent 赛道仓库 `Z-zlt/dfm-guard`（25KB，纯 DFM Agent，无拼板），本项目已在 README 首屏标题强化「嘉立创拼板降本求解与产线 DFM 预检工具」及工具生态赛道标识，避免评审混淆。
