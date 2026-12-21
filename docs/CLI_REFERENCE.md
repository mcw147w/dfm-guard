# dfm-guard · 嘉立创拼板降本求解与产线 DFM 预检工具

> 面向**工具生态赛道**的确定性 PCB 制造前端引擎：**单板/多板混拼 Guillotine 求解**（耦合 `≤100×100mm` 特价框、V-CUT 贯通刀路判定与板边 DFM 冲突联动）+ **15 条嘉立创产线规则（13 条工艺几何 + 2 条物理查表）与安全子集写回** + **离线交互式 SVG 工作台 & 零依赖 stdio MCP Server**，所有 `.epcb2` 写入均由官方 `lceda-pro format validate` 校验零新增错误。

**参赛话题：** `#嘉立创EDA AI生态热身赛`
**赛道：** **工具生态赛道**（EDA 插件 / CLI·SDK·MCP / CI 脚本）
**对应官方方向：** 自选拼板编排求解 + 「AI 辅助 DFM 检查」
**当前版本：** v0.7.2

[![tests](https://img.shields.io/badge/tests-565%20collected%20%7C%200%20failed-brightgreen)](#测试)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](#安装)
[![license](https://img.shields.io/badge/license-MITNC--1.0%20(No%20Claude)-blue)](../LICENSE)
[![rules](https://img.shields.io/badge/rules-15-orange)](#15-条内置规则13-条工艺几何--2-条物理查表)
[![cases](https://img.shields.io/badge/cases-3%20runnable-blue)](#三个可运行的测试案例)

> **30 秒看懂价值**：**单板/多板混拼 Guillotine 求解**（耦合 `≤100×100mm` 特价框、V-CUT 贯通刀路判定与 `<0.40mm` 边沿铜皮标红） + **15 条嘉立创工艺预检（13 工艺几何 + 2 物理查表）& 成本交期量化** + **安全子集写回 `.epcb2`**（5 块真实开源 `.eprj3` 工程与 3 块混拼合并均过官方 `lceda-pro format validate` **增量 +0**）。
>
> - **零安装在线体验**：开启 GitHub Pages（`demo/`）即可浏览器直开 [交互式 SVG 拼板工作台 & 2.5D Playground](demo/index.html)
> - **3 行命令跑通**：`pip install -e ".[dev]"` → `dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/panel.html` → `pytest tests/ -q`（**557 passed, 8 skipped**，共 565 项）
> - **高密度真板极限压测**：官方 4 层参考板（719 焊盘 / 380 过孔 / 2475 走线）`scan --smt-audit --sarif` 全量耗时仅 **119 ms**，并一键导出 `dfm.sarif` 与 `panel_fab.zip` 生产包。
> - **工业级离线真板全展开**：零客户端依赖离线解析内嵌封装库与 6 层铜层隔离——实测官方 6 层 **36 MB Intel H610 主板**（`6,485` 焊盘 / `6,646` 过孔 / `32,427` 走线）全量解析 + 15 规则扫描仅 **4.14 s**；官方 **地奇星 RA6E2**（`175` 焊盘，含 45° 旋转 LQFP-48 精确 OBB 求解）仅 **99.9 ms**（详见 [真板实测反馈](REAL_BOARD_FEEDBACK.md) · [基准压测](BENCHMARKS.md) · [全功能演练数据](SHOWCASE_DATA.md)）。

![dfm-guard Playground 2.0 2.5D 立体拼板预览](assets/playground_25d.png)

<details>
<summary>点击展开：为什么报工具生态赛道而不是 AI Agent 赛道（设计取舍与确定性承诺）</summary>

官方对两个赛道的界定很清楚：

- **AI Agent 赛道**：「须接入模型」「使用模型的作品须提供可复现的运行记录，至少验证一家厂商」
- **工具生态赛道**：「EDA 插件 / CLI·SDK·MCP / CI 脚本 / 转换器」「不强制接入模型，重在精确度、性能边界与行业复用价值」

dfm-guard 的核心价值是**判据的确定性与可复现性**：在 `--deterministic` 模式下，同一个输入扫两遍产出**逐字节相同**的 `violations.json`（实测两次 SHA256 一致），这样才能进 CI 当门禁、做回归比对、在评审现场被逐项核验。

> `--deterministic` 会省略 `elapsed_ms` 等运行态字段，只保留判据与结果——**确定性只对可比较字段承诺，不对耗时承诺**。

本项目定位为**确定性工具 + 零依赖 MCP Server**：可被任何 Agent（Antigravity / Claude Code / Codex / DSH / Trae）通过 `SKILL.md` 或 `dfm-guard mcp` 调用，但**它自身的正确性不依赖任何模型**。

</details>

---

## 目录

- [它解决什么问题](#它解决什么问题)
- [和「AI 帮你画板」不是一回事](#和ai-帮你画板不是一回事)
- [安装](#安装)
- [运行命令](#运行命令)
- [拼板与 V-CUT 编排](#拼板与-v-cut-编排)
- [三个可运行的测试案例](#三个可运行的测试案例)
- [目标验收表](#目标验收表)
- [15 条内置规则（13 条工艺几何 + 2 条物理查表）](#15-条内置规则13-条工艺几何--2-条物理查表)
- [架构](#架构)
- [目录结构](#目录结构)
- [与官方方向的对应关系](#与官方方向的对应关系)
- [工艺阈值从哪来](#工艺阈值从哪来)
- [已知限制](#已知限制)
- [测试](#测试)
- [许可证与致谢](#许可证与致谢)

---

## 它解决什么问题

画完板子、点下单之前，真实场景是这样的三种：

1. **板厂退单**，说「焊盘间距不够」，但没说哪个盘、差多少、往哪边移。
2. **加价单**下来，说「线宽太细要补钱」，但不知道是设计问题还是板厂下限。
3. **SMT 打样回来**，阻焊桥连了，整批返修，交期顺延两周。

这些都不是「设计错了」，而是**设计踩到了产线的工艺边界**。DFM（Design for Manufacturing）检查本该在点下单之前做，但现实是：

- 板厂的在线 DRC 只在**已经上传 Gerber 之后**才告诉你；
- 报错是板厂口径（`Min. Solder Mask Sliver`），不是「哪两个焊盘、实测 0.030 mm、下限 0.100 mm、往哪边移多少」；
- 最要命的是**不告诉你代价**：这是「做不出来」还是「能做但加钱」。

dfm-guard 就干这一件事：**在点下单之前，用板厂口径的阈值扫板，输出三档违例 + 每条违例的实测值/限值/工艺依据/修复参数；改完再扫一遍，确认真的改好了。**

```text
$ dfm-guard scan --geometry cases/case1_clearance/extracted.json --out out/case1
几何  : {'pads': 6, 'vias': 3, 'tracks': 4, 'silks': 2, 'nets': 4}
违例  : 共 3 条 (致命 3 / 加价 0 / 拖延 0)
修复  : 3 条方案
耗时  : 1 ms
输出  : out\case1\violations.json
        out\case1\report.html

⚠ 存在 3 条致命违例，不建议直接下单。
```

加 `--apply` 就把「修复 → 复验」跑完一遍：

```text
$ dfm-guard scan --geometry cases/case1_clearance/extracted.json --apply --out out/case1
修复前: 共 3 条 (致命 3 / 加价 0 / 拖延 0)
已应用: 3 条；转人工: 0 条
已解决: 3 条；新增回归: 0 条
修复后: 共 0 条 (致命 0 / 加价 0 / 拖延 0)

✅ 修复后无致命违例，可进入下单前人工复核。
```

三档严重级：

| 严重级 | 含义 | 典型后果 | 影响退出码 |
|---|---|---|---|
| `fatal` | 板厂做不出来，或做出来就是坏板 | 退单、报废、整批连锡 | 是（返回 1） |
| `cost` | 做得出来，但要加价或良率下降 | 补差价、返修率上升 | 否 |
| `delay` | 需要工程确认，不能自动判定 | 卡在评审、交期顺延 | 否 |

---

## 和「AI 帮你画板」不是一回事

官方演示案例是「**让 AI 从需求生成一块板子**」。我们刻意避开这个方向——重复官方演示不予立项，而且生成式画板的验收标准主观（「这板子画得好不好」），难以复现。

dfm-guard 做的是**生成之后、下单之前**那一段：审查、修复、复验。这一段有硬的对错标准（工艺阈值是数值），有可量化的产出（违例条数、修复率），也有直接的商业价值（少退一次单就省一次打样）。

| 维度 | 官方演示：AI 画板 | 本项目：dfm-guard |
|---|---|---|
| 输入 | 自然语言需求 | 已完成的 PCB 几何（`.eprj3` 或几何快照） |
| 输出 | 一份新的工程文件 | 违例清单 + 修复参数 + 修复前后对比 |
| 判断标准 | 主观（画得好不好） | 客观（超了阈值就是超了） |
| 失败模式 | 画歪、封装错、打不开 | 漏报 / 误报，两个都能用测试盯住 |
| 可复现性 | 同一句话生成不同结果 | 同输入两次扫描结果完全一致（有测试守住） |
| 用户收益 | 省下画板时间 | 省下一次退单 / 一次返修 / 一笔加价 |
| 与板厂关系 | 不涉及 | 直接用板厂工艺参数当阈值 |
| 交付形态 | 一段生成流程 | CLI + JSON + HTML 报告，能塞进 CI |

一句话：**官方让 AI 画板，我们让 AI 在板子交出去之前挑刺，并且把刺拔掉。**

---

## 安装

### 环境要求

- **Python 3.10+**（本机实测 Python 3.12.10）
- Windows / macOS / Linux 均可（本机实测 Windows + PowerShell 7）
- 可选：嘉立创EDA专业版桌面客户端 **v4.1.118+**（仅 `.eprj3` 直读模式需要）

### 标准安装

```powershell
git clone <你的仓库地址> jlc-dfm-agent
cd jlc-dfm-agent

# 建虚拟环境（推荐，非必须）
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate          # macOS / Linux

# 开发模式安装（含 pytest）
pip install -e ".[dev]"
```

macOS / Linux 把 `python` 换成 `python3`、`pip` 换成 `pip3`。

安装完成后应能直接调用：

```powershell
dfm-guard version
# dfm-guard 0.7.2
```

若提示 `dfm-guard` 不是内部或外部命令，说明 Scripts 目录不在 PATH。三个替代方案：

```powershell
# 方案 1：模块方式（最稳，不依赖 PATH）
python -m dfm_agent version

# 方案 2：给 Scripts 里的绝对路径
& "$env:USERPROFILE\AppData\Local\Programs\Python\Python312\Scripts\dfm-guard.exe" version

# 方案 3：未安装时临时加 PYTHONPATH
$env:PYTHONPATH = "$PWD\src"
python -m dfm_agent version
```

> Windows 终端中文乱码：先 `chcp 65001`，或设 `$env:PYTHONUTF8="1"`。

### 可选：接入嘉立创EDA专业版（`.eprj3` 直读）

**只跑离线案例不需要装这个。** 需要直接读 `.eprj3` 时才装：

1. 下载安装嘉立创EDA专业版 **v4.1.118 或更高**：<https://lceda.cn/page/download>
   > 浏览器版没有 CLI，必须是桌面客户端。
2. 把安装目录加进 PATH，确保命令行能找到 `lceda-pro`：

   ```powershell
   # 换成你自己的安装目录
   $env:PATH = "<安装目录>;$env:PATH"
   lceda-pro doctor
   ```

3. 用 `dfm-guard doctor` 自检：

   ```powershell
   dfm-guard doctor
   # CLI 可执行: <安装目录>\lceda-pro.EXE
   # doctor   : {"endpoint": "JLCEDAProa54905e7", "connected": false, ...}
   # [未就绪] CLI 找到了，但编辑器端点未连上（connected=false）。
   #   请先打开嘉立创EDA专业版客户端，或运行 `lceda-pro open` 后再试。
   #   当前可用替代：--geometry 离线快照模式（不需要编辑器）。
   # exit=5
   ```

   `connected: true` 才能走 `--project`。`connected: false` 表示只找到了可执行文件但编辑器没开——跑离线案例不受影响。

### 可选：`easyeda-api` skill（给 AI Agent 用）

想让 Agent（Claude Code / Codex / DSH 等）自己调 `eda.*` API，可装官方 skill：

- Skill 目录（本机实测路径）：`~/.dsh/skills/easyeda-api/`
- 触发词：`嘉立创EDA，启动！` / `立创EDA，启动！` / `EDA，启动！`
- 官方 CLI 文档：<https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md>

本项目**不依赖**这个 skill——`src/dfm_agent/extractor.py` 里的 `_EXTRACT_JS` 是直接走 `lceda-pro invoke` 执行 JS 的独立实现。装 skill 只是给 Agent 宿主多一层能力。

### 依赖

| 包 | 版本 | 用途 | 许可证 |
|---|---|---|---|
| `PyYAML` | >= 6.0 | 读工艺配置文件 | MIT |
| `pytest` | >= 7.0 | 测试（仅开发依赖） | MIT |

除此之外无第三方运行时依赖；报告是单文件 HTML（无外部 JS/CSS/CDN），断网也能打开。

---

## 运行命令

CLI 共 14 个子命令：`scan` / `run` / `ci` / `rules` / `explain` / `coverage` / `group` / `cost` / `baseline` / `panelize` / `mix-panel` / `mcp` / `doctor` / `version`。

### 1. `scan` — 扫描（主力命令）

两种几何来源，互斥：

```powershell
# A. 离线几何快照（推荐入门、CI、无客户端环境）
dfm-guard scan --geometry cases/case1_clearance/extracted.json --out out/case1

# B. .eprj3 工程直读（需桌面客户端且编辑器在跑）
dfm-guard scan --project path/to/board.eprj3 --out out/myboard
```

| 参数 | 说明 |
|---|---|
| `--geometry JSON` | 离线几何快照路径 |
| `--project EPRJ3` | `.eprj3` 工程路径（与 `--geometry` 二选一） |
| `--config YAML` | 工艺配置，默认 `config/jlc_default.yaml` |
| `--out DIR` | 输出目录，默认 `out/` |
| `--only r1,r2` | 只跑指定规则 |
| `--skip r1,r2` | 跳过指定规则 |
| `--no-fix` | 不生成修复方案 |
| `--apply` | 应用自动修复项，再扫一遍出 before/after |
| `--json` | 机器可读结果打到 stdout |
| `--quiet` | 不打印摘要 |
| `--exe PATH` | 指定 `lceda-pro` 路径 |

**退出码约定**（可直接用于 CI）：

| 退出码 | 含义 |
|---|---|
| `0` | 无致命违例 |
| `1` | 存在致命（`fatal`）违例 |
| `2` | 配置错误（缺键 / 负数 / 严重级拼错） |
| `3` | 几何提取失败（文件不存在 / CLI 未连接） |

`--apply` 输出 4 个文件：

```text
out/case1/
├── violations.json   # 修复前违例清单
├── after.json        # 修复后复验清单
├── fix_plan.json     # 已应用 / 转人工的修复动作
└── report.html       # 修复前后对比报告（单文件，双击可看）
```

不加 `--apply` 时只出 `violations.json` + `report.html`。

### 2. `run` — 跑内置案例

```powershell
dfm-guard run case1_clearance            # 只看不修
dfm-guard run case1_clearance --apply    # 修复 + 复验
dfm-guard run case2_mask --apply
dfm-guard run case3_baseline --apply
```

`run` 等价于 `scan --geometry cases/<case>/extracted.json --out out/<case>`，输出目录默认 `out/<case>/`。

### 3. `ci` — CI 门禁

```powershell
dfm-guard ci --geometry cases/case1_clearance/extracted.json --out out/ci
# CI: total=4 fatal=3 cost=1 delay=0
# 退出码 1（有 fatal）
```

串进 GitHub Actions：

```yaml
- name: DFM 门禁
  run: |
    pip install -e ".[dev]"
    dfm-guard ci --geometry cases/case3_baseline/extracted.json
```

### 4. `rules` / `explain` — 查规则

```powershell
dfm-guard rules
# 已注册规则 15 条
#   clearance_pad_pad      [fatal] 焊盘间距
#     依据: 嘉立创官网：最小线宽/线距（1oz）单双面板 0.10/0.10mm（多层 0.09）
#   ...

dfm-guard explain clearance_pad_pad
# clearance_pad_pad · 焊盘间距
# 默认严重级: fatal
# 检查内容  : 同层不同网络焊盘之间的最小间距不足时判违例。
# 工艺依据  : 嘉立创官网：最小线宽/线距（1oz）单双面板 0.10/0.10mm（多层 0.09）
```

### 5. `doctor` — 环境自检

```powershell
dfm-guard doctor
```

| 退出码 | 含义 | 处置 |
|---|---|---|
| `0` | CLI 在且编辑器已连接 | 可用 `--project` |
| `5` | CLI 在，但编辑器未连（`connected: false`） | 打开编辑器，或改用 `--geometry` |
| `3` | 未找到 `lceda-pro` / `easyeda-pro` | 装客户端，或改用 `--geometry` |
| `4` | doctor 命令本身执行失败 | 检查客户端安装是否完整 |

这条退出码设计是为 CI 判错用的：`5` 和 `3` 的区别在于「装了但没开」vs「根本没装」，告警路由不同。**三者都不影响离线模式。**

### 6. `version`

```powershell
dfm-guard version
# dfm-guard 0.7.2
```

### 常用组合

```powershell
# 只看板边和间距两类
dfm-guard scan --geometry x.json --only board_edge_margin,clearance_pad_pad

# 跳过需要工程额外字段的拼板/V-CUT规则
dfm-guard scan --geometry x.json --skip panel_spacing,vcut_margin

# 换一家板厂：自己改一份 YAML 传进来
dfm-guard scan --geometry x.json --config config/other_fab.yaml

# 只要机器可读输出，给上层 Agent 消费
dfm-guard scan --geometry x.json --json --quiet | ConvertFrom-Json

# 确定性输出：同一输入两次扫描产出逐字节相同的 violations.json（CI 回归 diff 用）
dfm-guard scan --geometry x.json --out out/a --quiet --deterministic
dfm-guard scan --geometry x.json --out out/b --quiet --deterministic
# Get-FileHash out/a/violations.json, out/b/violations.json  → 两个 SHA256 相同

# 先看这次输入到底能查几条，再决定信不信报告
dfm-guard coverage --geometry x.json
```

### `--deterministic` 的作用

默认 `violations.json` 里带 `summary.elapsed_ms`（本次扫描耗时）。它每次都不同，会让 CI 的 `git diff` 永远显示「有变化」。

`--deterministic` 会省略这类运行态字段，只保留判据与结果：

| 字段 | 默认 | `--deterministic` |
|---|---|---|
| `summary.total` / `fatal` / `cost` / `delay` / `by_rule` | ✅ | ✅ |
| `violations[]` / `fixes[]` / `config` | ✅ | ✅ |
| `summary.elapsed_ms` | ✅ | ❌ 省略 |

**承诺范围**：确定性只对**判据与结果**承诺，不对耗时承诺。想让 CI 门禁稳定，就用 `--deterministic`。

---

## 拼板与 V-CUT 编排

> 竞品都在卷「检查/对比/生成」，**没有人管拼板**。而拼板是量产前最脏最累的活：
> 工程师手工摆阵列、画 V-CUT、算工艺边，一块板 1–2 小时，而且摆得好不好直接决定材料利用率（=钱）。

`dfm-guard panelize` 把这件事变成一条命令。

### 它算什么

```
单板尺寸 + 拼板规格  →  最优行列排布 → 材料利用率 → 料费与浪费 → 可选的拼板工程
```

**求解方式是精确枚举，不是启发式**：行式网格的搜索空间是二维整数（旋转行数 × 非旋转行数），
枚举所有可行组合取最大值，结果可证明最优。

### 实测数字

| 单板 | 拼板规格 | 每拼板 | 利用率 | 说明 |
|---|---|---|---|---|
| 96.52 × 49.53 mm（官方参考板） | 250×250，工艺边 5，V-CUT | **8 块**（2×4） | **90.5%** | 可用区利用率 100% |
| 40 × 30 mm | 同上 | **48 块**（6×8） | **92.2%** | — |
| 50 × 50 mm | 同上 | **16 块**（4×4） | **90.7%** | — |
| 60 × 20 mm | 同上 | **48 块**（4×12） | **92.2%** | 长条板取旋转 |

### 关键能力：按订单量反推最省料方案

**「最大化利用率」不等于「最省钱」。** 因为最大利用率方案常常多产出、剩一堆。

实测反例（40×30 板，订单 100 片）：

```
最大化利用率：6行×8列 = 48/板 × 3块 = 144 片（剩 44 片）  料费 ¥76.88
按订单量最优：5行×5列 = 25/板 × 4块 = 100 片（剩 0 片）   料费 ¥55.10
                                                  💰 省 28.33%
```

所以 `--qty` 会给两个方案并算出差额：

```bash
dfm-guard panelize --project board.eprj3 --qty 100
```

### DFM × 拼板联动预检 & TOP-3 多方案推荐

单纯求矩形装箱不管边缘铜皮，很容易拼出板厂拒收的废案。传入 `--geometry` 时，`panelize` 会与几何引擎联动做三项产线校验，并自动输出 **TOP-3 候选方案对比（含 `≤100×100mm` 特价打样框评估）**：

1. **V-CUT 板边冲突自动切换邮票孔**：若单板边缘 `[0.20, 0.40) mm` 区间存在焊盘/过孔/走线（满足锣边 `≥0.20 mm` 但低于 V-CUT `≥0.40 mm` 余量），自动检出冲突对象与所在边，并在 TOP-1 推荐切换为 **STAMP（邮票孔，1.6 mm 间距）**；若 `<0.20 mm`，则提示先修正单板露铜风险。
2. **V-CUT 机台最小夹持尺寸校验**：当实际拼板外框 `<70 mm` 时，自动提示 V-CUT 无法走刀并推荐邮票孔或加大阵列。
3. **TOP-3 方案同屏算账**：同时评估「`100×100mm` 特价尺寸框方案」「按订单量最省料方案」「满幅高利用率 / 邮票孔安全分板方案」（加 `--auto-safe` 可直接采用 TOP-1 安全推荐方案参与后续工程生成；料费均按公开平米板材单价折算，不虚构动态报价）。

```bash
dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --auto-safe --html out/panel_report.html
```

加 `--html` 会产出一份**零外部依赖的单文件 HTML 拼板报告**：包含等比例内联 SVG 工程图（区分 0° 与 `↻90°` 旋转极性、四周工艺边与定位孔/Mark 点、红色虚线 V-CUT 走刀线或邮票孔排孔、板边冲突高亮）以及 TOP-3 方案的并排 SVG 缩略图对比。

#### 多板型拼板与板边联动实测矩阵

运行 `python scripts/panel_matrix_bench.py` 可一键复现以下 5 类板型的联动评估结果：

| 板型 | 单板尺寸 (mm) | 层数/目标量 | DFM 违例 | 板边最小距 | TOP-1 推荐方案 | 外形 (mm) | 利用率 | 预计料费 |
|---|---|---|---|---|---|---|---|---|
| 官方 4 层参考板 (`prompt-badge-4layer`) | 96.52×49.53 | 4层 / 100片 | 0 条 (fatal 0) | 0.965 mm | VCUT 3×2 (6片/板×17板) | 203.0×158.6 | 89.1% | ¥251.80 |
| 双层贴边接口小板（传感器模块） | 28.00×18.00 | 2层 / 30片 | 0 条 (fatal 0) | 0.250 mm | STAMP 6×5 (30片/板×1板) | 156.4×126.0 | 76.7% | ¥8.08 |
| 双层常规控制板 (`case1_clearance`) | 40.00×30.00 | 2层 / 30片 | 3 条 (fatal 3) | 4.020 mm | VCUT 6×5 (30片/板×1板) | 210.0×190.0 | 90.2% | ¥16.36 |
| 双层合规基准板 (`case3_baseline`) | 50.00×40.00 | 2层 / 50片 | 0 条 (fatal 0) | 4.875 mm | VCUT 5×2 (10片/板×5板) | 110.0×210.0 | 86.6% | ¥47.36 |
| 四层主控板 (`case2_mask`) | 60.00×45.00 | 4层 / 50片 | 3 条 (fatal 1) | 9.750 mm | VCUT 5×2 (10片/板×5板) | 130.0×235.0 | 88.4% | ¥70.27 |

> 注：第二行传感器模块最小板边距 `0.250 mm` 满足锣边 `≥0.20 mm`（故单板 DFM 0 违例），但低于 V-CUT `≥0.40 mm` 余量，联动求解器因此自动将 TOP-1 切换为 `STAMP`（邮票孔 1.6 mm 间距）。

#### 多板混拼 Guillotine 求解器（`mix-panel`）与零依赖 MCP Server（`mcp`）

嘉立创免费代拼仅支持「同款同向顺拼」，多款小板混拼进一张 `100×100mm` 特价板需自行排布，且 V-CUT 必须直线从头贯通到尾。`dfm-guard mix-panel` 内置确定性 Guillotine 2D 装箱 + 逐条刀路贯通判定（并按嘉立创官网规范校验 `≤5 款`、`≤200×200mm` 混拼建议上限与板厚尺寸限制）：

```bash
# 把 3 款 4 块不同尺寸小板混拼进 100×100mm 特价框，并输出 SVG 混拼图纸
dfm-guard mix-panel --board MCU:50x40:1 --board KeyPad:35x20:2 --board Sensor:30x20:1 --panel-w 100 --panel-h 100 --html out/demo_mix_panel.html

# 启动零第三方依赖 stdio MCP Server（暴露 14 个确定性工具，适配 Claude Code / Antigravity / Cursor / DSH）
dfm-guard mcp

# 切换嘉立创官方工艺预设（4层 0.09mm / 黑白油墨 0.13mm 阻焊桥 / 2oz 厚铜）
dfm-guard scan --geometry cases/case1_clearance/extracted.json --profile jlc_black_mask
```

#### 5 块真实开源 `.eprj3` 工程泛化实测（全部通过官方 `format validate`）

运行 `python scripts/real_boards_verify.py` 可复现以下 5 块不同尺寸/层数的真实开源 `.eprj3` 工程（涵盖 3 器件超小板到 301 器件 4 层板）的拼板生成与官方校验器验收结果：

| 真实开源 `.eprj3` 工程 | 单板尺寸 (mm) | 器件/走线/过孔 | 最优拼板 | 利用率 | 官方 `format validate` 原始→生成 | 增量 |
|---|---|---|---|---|---|---|
| 官方 4 层参考板 (`prompt-badge-4layer`) | 96.52×49.53 | 301/2475/380 | 2×4 (8片/板) | 90.5% | 20 (err 0) → 20 (err 0) | **+0** (✅ PASS) |
| 555 呼吸灯板 (`breath555`) | 68.00×32.00 | 40/299/16 | 4×7 (24片/板) | 90.7% | 6 (err 0) → 6 (err 0) | **+0** (✅ PASS) |
| 工业双 LDO 电源板 (`industrial_dualldo`) | 37.08×28.45 | 16/63/4 | 7×8 (50片/板) | 91.1% | 1 (err 0) → 1 (err 0) | **+0** (✅ PASS) |
| 双 MOSFET 负载开关板 (`mosfet_loadswitch`) | 37.08×28.45 | 12/45/2 | 7×8 (50片/板) | 91.1% | 1 (err 0) → 1 (err 0) | **+0** (✅ PASS) |
| 超小 LED 闪烁模块 (`blink_baseline`) | 11.18×7.62 | 3/9/2 | 24×31 (664片/板) | 92.0% | 1 (err 0) → 1 (err 0) | **+0** (✅ PASS) |

**3 块真实 `.eprj3` 实体混拼合并导出实测**（`mix-panel --project-board ... --generate`）：将 `breath555` + `industrial_dualldo` + `blink_baseline` 实体合并为一个全新的 `78.0×93.5mm`（`≤100×100mm` 特价框）`.eprj3` 工程（81 个内嵌符号/封装/器件子文档自动去重、ID 与网络命名空间隔离、`PAD_NET` 键式数组与 `ATTR` 伴随记录完整重映射，并自动在工艺边写入 **4 个 `Ø2.0mm` NPTH 定位孔 + 3 个 L 形不对称 Mark 点 + `Ø0.55mm` 邮票孔组**），官方 `lceda-pro format validate` 校验结果：**`ok=True` / `errors=0` / 新增错误码 `[]`**。

### 生成可打开的拼板工程

```bash
dfm-guard panelize --project board.eprj3 --qty 100 --generate out/panel
```

生成方式是 **copy-first**：复制整份工程到 `out/panel`，在副本的 `.epcb2` 里写入
`PANELIZE` 记录，**原工程字节不动**。

写入内容按官方格式文档（`format/pcb/panel.md`）：

| 字段 | 含义 |
|---|---|
| `on` / `row` / `column` | 是否拼板、行数、列数 |
| `rowSpacing` / `columnSpacing` | 行列间距（mil） |
| `horizontalStamp` / `verticalStamp` | 邮票孔参数（V-CUT 时为 off） |
| `horizontalSize` / `verticalSize` | 工艺边高度、定位孔、Mark 点 |

实测：写入后工程可被 `lceda-pro` 正常打开，PCB 可读，2 条 `PANELIZE` 记录均正确更新。

#### 用官方校验器证明「零新增问题」

`lceda-pro` 自带一个专门校验 eprj3 源文件的命令：

```bash
lceda-pro format validate --file out/panel/pcb/PCB1.epcb2 --lenient true
```

它检查结构、JSON、文档头、必填字段、跨记录引用与分组，逐条报 `文件行号 + 字段 + 修复提示`。
本项目把它做成了**回归门禁**（`tests/test_official_validation.py`），判定标准是
「生成文件的问题数 **不多于** 原始文件」：

| 文件 | 问题数 | error(lenient) | 错误码 |
|---|---|---|---|
| 原始 `PCB1.epcb2` | 20 | 0 | `SCHEMA_REQUIRED` / `REF_DANGLING` / `REF_UNVERIFIABLE` |
| 我生成的拼板工程 | **20** | **0** | **完全相同** |
| 增量 | **+0** | **+0** | **无新增** |

> **这个校验器帮我抓到一个真 bug**：`Path.write_text` 在 Windows 上会把 `\n` 转成 `\r\n`，
> 官方报 `CRLF_DETECTED`。改成 `newline="\n"` 写回后消失——现在有断言守着，不会再犯。

> **诚实说明**：拼板是**制造层面的指令**，编辑器在预览/导出时按行列阵列排布，
> 不会复制图元（所以焊盘数仍是 719 而非 719×8）。
> `lceda-pro 4.1.128` **没有任何拼板 API**——用 MCP 的 `discover` 穷举确认过：
> 搜 `panel` / `panelize` 只命中 `format.validate` 和 `doc.api`，无设置拼板的命令；
> `DMT_Panel` 也只有 create/delete/rename。所以**文件格式写入是唯一路径**，
> `format validate` 是唯一的官方验收手段。渲染结果仍需在编辑器人工确认一次。

### 官方约束校验

`panelize` 会按嘉立创官网原文校验规格，不合规直接提示：

- 工艺边 ≥ 3 mm（SMT 需 5 mm）
- 邮票孔间距 ≥ 1.6 mm
- V-CUT 拼板尺寸 70–475 mm
- 板厚与拼板上限：0.6 mm ≤ 100×100 mm，0.8–1.2 mm ≤ 200×200 mm，1.6 mm ≤ 300×300 mm

> `PanelSpec` / CLI `--panel-w`、`--panel-h` 默认仍为 **250×250 mm** 保守求解，避免破坏既有拼板基准；1.6 mm 板可显式指定 `--panel-w 300 --panel-h 300`，该尺寸按 2026 规范表判定为合规，不触发超限预警。

---

## 三个可运行的测试案例

三个案例在 `cases/<name>/` 下，几何数据 `extracted.json`，预期值 `expect.json`。**每条预期数值都由 `tests/test_expectations.py` 自动核对**，改错测试会红。

| # | 案例 | 板子来源 | 埋了什么缺陷 | 运行命令 | 预期结果 |
|---|---|---|---|---|---|
| 1 | `case1_clearance` | 双层小板 40×30 mm（L1/L2），6 焊盘 / 3 过孔 / 4 走线 / 2 丝印，4 网络 | ① 焊盘间距 **0.080 mm** < 0.100（LDI 1:1 合并阻焊桥去重）<br>② 过孔环宽 **0.030 mm** < 0.050<br>③ 线宽 **0.080 mm** < 0.100 | `dfm-guard run case1_clearance` | **共 3 条**（致命 **3** / 加价 0 / 拖延 0），命中 3 条规则，退出码 `1` |
| 2 | `case2_mask` | 四层板 60×45 mm（L1/In1_GND/In2_VCC/L4），6 焊盘 / 2 过孔 / 2 走线 / 2 丝印，4 网络 | ① 阻焊桥 **0.080 mm** < 0.100<br>② 钢网开窗比 **1.35** > 1.10<br>③ 丝印压焊盘（几何相交，无标量） | `dfm-guard run case2_mask` | **共 3 条**（致命 **1** / 加价 2 / 拖延 0），命中 3 条规则，退出码 `1` |
| 3 | `case3_baseline` | 合规板 50×40 mm（L1/L4），5 焊盘 / 3 过孔 / 4 走线 / 2 丝印，4 网络 | 无（所有间距均满足下限，专门测**不误报**） | `dfm-guard run case3_baseline` | **共 0 条**（致命 0 / 加价 0 / 拖延 0），退出码 `0` |

### 案例 1：间距类缺陷

```powershell
dfm-guard run case1_clearance --apply
```

实测输出：

```text
案例: case1_clearance
修复前: 共 3 条 (致命 3 / 加价 0 / 拖延 0)
已应用: 3 条；转人工: 0 条
已解决: 3 条；新增回归: 0 条
修复后: 共 0 条 (致命 0 / 加价 0 / 拖延 0)

✅ 修复后无致命违例，可进入下单前人工复核。
```

四条违例的实测值：

| 规则 | 涉事对象 | 网络 | 实测 | 下限 | 严重级 |
|---|---|---|---|---|---|
| `clearance_pad_pad` | `PAD_R1_1` / `PAD_R1_2` | VCC / LED_A | 0.130 mm | 0.150 mm | fatal |
| `soldermask_bridge` | `PAD_R1_1` / `PAD_R1_2` | VCC / LED_A | 0.030 mm | 0.100 mm | fatal |
| `via_annular_ring` | `VIA_1` | VCC | 0.080 mm | 0.100 mm | fatal |
| `trace_width` | `TRK_4` | LED_A | 0.080 mm | 0.100 mm | cost |

自动修复（`fix_plan.json`）：`PAD_R1_2` 下移两次（-0.030 / -0.080）、`VIA_1` 外径 0.460→0.560、`TRK_4` 线宽 0.080→0.100。修复后 0 违例、0 回归。

### 案例 2：阻焊 / 钢网 / 丝印

```powershell
dfm-guard run case2_mask --apply
```

实测输出：

```text
案例: case2_mask
修复前: 共 3 条 (致命 1 / 加价 2 / 拖延 0)
已应用: 2 条；转人工: 1 条
已解决: 2 条；新增回归: 0 条
修复后: 共 1 条 (致命 0 / 加价 1 / 拖延 0)

✅ 修复后无致命违例，可进入下单前人工复核。
```

| 规则 | 涉事对象 | 实测 | 限值 | 严重级 | 修复 |
|---|---|---|---|---|---|
| `soldermask_bridge` | `PAD_C1_1` / `PAD_C1_2` | 0.080 mm | 0.100 mm | fatal | 移 `PAD_C1_2` +0.030 mm（自动） |
| `paste_aperture` | `PAD_U2_1` | 1.35 | 1.10 | cost | **转人工**（需实际 stencil 参数） |
| `silk_on_pad` | `SILK_BAD` / `PAD_R5_1` | 相交（`null`） | — | cost | 移丝印 +0.5 mm（自动） |

这个案例专门演示**不是所有问题都能自动修**：钢网开窗比要按实际 SMT 参数定，硬修会错，所以明确标 `manual` + `confidence 0.0`，留人工。修复后剩 1 条 `cost`，致命归零。

### 案例 3：合规板（不误报）

```powershell
dfm-guard run case3_baseline --apply
```

实测输出：

```text
案例: case3_baseline
修复前: 共 0 条 (致命 0 / 加价 0 / 拖延 0)
已应用: 0 条；转人工: 0 条
已解决: 0 条；新增回归: 0 条
修复后: 共 0 条 (致命 0 / 加价 0 / 拖延 0)

✅ 修复后无致命违例，可进入下单前人工复核。
```

**这个案例比前两个更难通过。** 检出缺陷容易，不误报难——规则写激进一点，合规板也会报一堆；用户看两次就不再信任工具。5 焊盘 / 3 过孔 / 4 走线的合规板跑下来 0 条、退出码 0。

### 一次性核对全部案例

```powershell
python scripts/verify_cases.py
```

或直接跑测试（把三案例预期值全钉住）：

```powershell
python -m pytest tests/test_cases.py tests/test_expectations.py -v
```

---

## 目标验收表

「实测值」全部本机跑出，无估算。

| 指标 | 目标值 | 实测值 | 验证方式 |
|---|---|---|---|
| 单元 / 集成测试 | 全绿 | **565 collected**（离线 **557 passed** / 8 skipped 需桌面端 / 0 failed） | `pytest tests/ -q` |
| 工艺规则数量 | ≥ 10 条 | **15 条**（13 工艺几何 + 2 物理查表） | `dfm-guard rules` |
| 案例 1 检出数 | 3 条 | **3 条**（致命 3 / 加价 0） | `dfm-guard run case1_clearance` |
| 案例 2 检出数 | 3 条 | **3 条**（致命 1 / 加价 2） | `dfm-guard run case2_mask` |
| 案例 3 误报数 | 0 条 | **0 条** | `dfm-guard run case3_baseline` |
| 案例 1 自动修复率 | ≥ 75% | **100%**（3/3 自动，修复后 0 条） | `run case1_clearance --apply` |
| 案例 2 自动修复率 | ≥ 50% | **66.7%**（2/3 自动，1 条转人工，修复后致命 0） | `run case2_mask --apply` |
| 修复后回归数 | 0 | **0**（三个案例均 0） | `fix_plan.json` 的 `regressions` |
| 单板扫描耗时（500 焊盘） | ≤ 30 s | **34.4 ms** | `python scripts/benchmark.py` |
| 单板扫描耗时（5000 焊盘） | — | **389.3 ms** | `python scripts/benchmark.py --pads 5000` |
| 结果可复现性 | 同输入同输出 | **一致**（违例 ID 与规则分布两次扫描相同，有测试守住） | `tests/test_cases.py::test_deterministic` |
| 无外部运行时依赖 | 只依赖 PyYAML | **满足**（交互式 SVG 报告与 MCP Server 均零额外依赖） | `pyproject.toml` |
| 单板拼板 & TOP-3 特价框求解 | 精确枚举 + 联动板边 DFM | **通过**（40×30 做 100 片省 28.33%；30 片可卡 `90×100mm` 特价框） | `dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/demo_panel_30.html` |
| 多板混拼 Guillotine & 实体工程合并 | 无重叠 + 贯通刀路 + 真实合并 | **通过**（3 块真实 `.eprj3` 实体混拼卡入 `78.0×93.5mm ≤100×100`，官方校验 `ok=True / err=0 / 新码=[]`） | `python scripts/real_boards_verify.py` |
| 非矩形/异形多边形板框几何判定 | L 形凹槽/倒角外部防漏报 | **通过**（射线法 + 多边形边精确距边，缺口外侧直接判 `0.000mm`） | `pytest tests/test_geometry.py -v` |
| 拼板 / 安全修复写回 `.epcb2` | copy-first + 官方校验零增量 | **通过**（原始 20 问题 / 生成 20 问题，增量 **+0**，无 CRLF） | `pytest tests/test_official_validation.py tests/test_project_writer.py -v` |
| 零依赖 stdio MCP Server | 标准 JSON-RPC 2.0 | **通过**（暴露 14 个确定性工具，兼容 NDJSON / Content-Length） | `pytest tests/test_mcp_server.py -v` |
| 嘉立创多工艺预设 (`--profile`) | 4 套官方档案硬校验 | **通过**（`jlc_default` / `jlc_4layer` / `jlc_black_mask` / `jlc_2oz`） | `pytest tests/test_profiles.py -v` |
| 多厂商模型兼容性 | 同一作品 + 同一组案例横跑多家，只计实测通过的 | **已实测 1 家（Gemini 4 / Antigravity）**，其余待补充 | `docs/SUBMIT.md` §3 |

**实测环境：** Windows · PowerShell 7 · Python 3.12.10 · pytest 9.2.0。

**扫描耗时扩展性实测**（同一脚本，随机分布焊盘，`random.seed(42)`）：

| 焊盘数 | 违例数 | 耗时 |
|---|---|---|
| 500 | 26 | 34.4 ms |
| 1000 | 73 | 67.7 ms |
| 2000 | 289 | 141.3 ms |
| 5000 | 1543 | 389.3 ms |

接近线性增长。5000 焊盘 0.39 秒，远低于「单板 ≤30 s」的验收线。候选对剪枝（网格哈希 + AABB 膨胀）在起作用。

### 多厂商模型兼容性验证表（实测记录）

同一份 dfm-guard、同一组 3 个案例，横跑多家模型宿主，只记录**真实通过**的组合。

| # | 模型 / 宿主 | 版本或型号 | case1 | case2 | case3 | 通过 | 备注 |
|---|---|---|---|---|---|---|---|
| 1 | Google / Antigravity | Gemini 4（2026-12-12 实测） | 3 条 / 致命 3 | 3 条 / 致命 1 | 0 条 | ✅ 通过 | `doctor` 报 `connected: false` 后按 `SKILL.md` 走离线快照与拼板链路 |
| 2 | DeepSeek / DSH | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |
| 3 | Claude / Claude Code | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |

评判口径：Agent 调用 `dfm-guard run <case>` 后，输出必须与本文档「三个可运行的测试案例」一节的预期数字**完全一致**（case1 = 3 条 / 致命 3，case2 = 3 条 / 致命 1，case3 = 0 条）。数字对不上不算通过，不接受「大致正确」。

---

## 15 条内置规则（13 条工艺几何 + 2 条物理查表）

阈值全部来自 `config/jlc_default.yaml`，**代码里不写死任何数值**。

| # | ID | 名称 | 默认严重级 | 判据（实测 vs 下限） | 工艺依据 |
|---|---|---|---|---|---|
| 1 | `clearance_pad_pad` | 焊盘间距 | `fatal` | 同层异网焊盘间距 < **0.10 mm** | 嘉立创官网：最小线宽/线距（1oz）单双面板 0.10/0.10 mm，多层 0.09 mm |
| 2 | `via_to_pad` | 过孔到焊盘间距 | `fatal` | 过孔外缘到异网焊盘 < **0.10 mm** | 嘉立创官网：异网焊盘/过孔间距 ≥0.10 mm（多层 0.09 mm，2oz 0.15 mm） |
| 3 | `drill_to_copper` | 孔到铜距离 | `fatal` | 孔壁到异网铜（焊盘/走线）< **0.20 mm** | 嘉立创板厂：孔壁到异网铜皮最小 0.20 mm |
| 4 | `via_annular_ring` | 过孔环宽 | `fatal` | (外径−孔径)/2 < **0.050 mm** | 嘉立创官网：过孔外径须比内径大 ≥0.10 mm（即单边环宽 ≥0.050 mm；官方最小 0.15/0.25 与推荐 0.30/0.45 均合规） |
| 5 | `soldermask_bridge` | 阻焊桥宽度 | `fatal` | 相邻异网焊盘间距 < **0.10 mm**（LDI 1:1 开窗） | 嘉立创官网（2025-06 LDI 升级）：1oz 彩油 ≥0.10 mm、黑白油 ≥0.13 mm、2oz ≥0.20 mm |
| 6 | `board_edge_margin` | 板边安全距离 | `fatal` | 铜/孔到板框 < **0.20 mm**（V 割处 0.40） | 嘉立创官网：锣边处走线和焊盘距板边 ≥0.20 mm；V 割处 ≥0.40 mm |
| 7 | `paste_aperture` | 钢网开窗比 | `cost` | 开窗面积比不在 **[0.90, 1.10]** | SMT 工艺：开窗比超出 0.90～1.10 易锡珠 / 少锡 |
| 8 | `silk_on_pad` | 丝印压焊盘 | `cost` | 丝印图元与焊盘开窗**相交** | 装配工艺：丝印压盘导致上锡不良 / 字符缺失 |
| 9 | `trace_width` | 走线线宽 | `fatal` | 线宽 < **0.10 mm**（4 层 0.09 mm） | 嘉立创官网：低于最小制造线宽（1oz 单双面 0.10 / 多层 0.09 mm）无法生产 |
| 10 | `panel_spacing` | 拼板间距 | `cost` | 拼板单元间距 < **1.60 mm** | 拼板工艺：铣槽拼板单元间距最小 1.60 mm |
| 11 | `vcut_margin` | V-CUT 余量 | `cost` | 连接筋 < **2.00 mm** 或 铜/器件到切割线 < **0.40 mm** | 嘉立创官方 guide_69：连接筋极限 ≥2.00 mm（推荐 3.00）；到切割线 ≥0.40 mm |
| 12 | `clearance_track` | 走线间距 | `fatal` | 异网走线间铜距 < **0.10 mm**；走线到异网焊盘 < **0.10 mm** | 嘉立创官网：走线到走线/焊盘 ≥0.10 mm（多层 0.09 mm） |
| 13 | `clearance_via_via` | 过孔间距 / 孔边到孔边 | `fatal` | 异网过孔盘-盘 < **0.10 mm**（含物理重叠短路）或 孔边-孔边 < **0.20 mm** | 嘉立创官网：异网过孔盘-盘 ≥0.10 mm，钻孔孔边到孔边 ≥0.20 mm；兼作 `RESIZE_VIA` 自动修复事务回滚安全门 |
| 14 | `trace_current` | 线宽载流查表 | `fatal` / `cost` | 声明电流下线宽 < IPC-2221 查表需求（缺口 >50% 判 `fatal`） | IPC-2221 载流经验式（外层 k=0.048 / 内层 0.024，1oz=1.37mil，双源对照见 `IPC2221_CROSSCHECK.md`） |
| 15 | `creepage_clearance` | 电压差间距查表 | `fatal` | 声明电压网络对间距 < IPC-2221B Table 6-1 / 用户档位 | IPC-2221B Table 6-1（B1/B2/B4 双源核验）或用户显式配置 |

> **第 12 条为什么是后来补的**：`fixer` 的 `WIDEN_TRACE` 会把窄线加宽到下限。若邻线很近，加宽后铜可能贴上——在此之前没有任何规则能发现，复扫会报「已解决 + 零回归」，形成**假修复**。`clearance_track` 既是检查项，也是修复安全性的验收依据。

严重级可在配置里覆盖，不用改代码：

```yaml
severity:
  clearance_pad_pad: fatal
  paste_aperture: cost
  panel_spacing: delay     # 你家产线卡得松，降级成「拖延」
```

### ⚠️ 规则引擎支持 ≠ 你的输入能喂饱它

**这一节请务必读完再引用「15 条规则」这个数字。**

15 条是**规则引擎已实现**的条数，不等于**每次运行都会检查**。部分规则依赖特定字段，输入里没有该字段时**不会触发**——这是「没查」，不是「通过了」。

| 规则 | 依赖字段 | `--geometry` 离线快照 | `--project` CLI 直读 |
|---|---|---|---|
| `clearance_pad_pad` | `pads` | ✅ 有则触发 | ✅ |
| `via_to_pad` | `pads` + `vias` | ✅ | ✅ |
| `drill_to_copper` | `vias` + `pads`/`tracks` | ✅ | ✅ |
| `via_annular_ring` | `vias` | ✅ | ✅ |
| `soldermask_bridge` | `pads` | ✅ | ✅ |
| `board_edge_margin` | `board` + `pads`/`vias`/`tracks` | ✅ | ✅ |
| `trace_width` | `tracks` | ✅ | ✅ |
| `paste_aperture` | `pads[].paste_ratio` | ⚠️ 需手填 | ❌ **不触发** |
| `silk_on_pad` | `silks` | ⚠️ 需手填 | ❌ **不触发** |
| `panel_spacing` | `board.is_panel` + `board.unit_spacing` | ⚠️ 需手填 | ❌ **不触发** |
| `vcut_margin` | `board.vcut_enabled` + `vcut_lines` / `vcut_tab_widths` | ⚠️ 需手填 | ❌ **不触发** |
| `trace_current` | `net_currents` | ⚠️ 需显式声明 | ⚠️ 需显式声明 |
| `creepage_clearance` | `net_voltages` / `voltage_clearance_pairs` | ⚠️ 需显式声明 | ⚠️ 需显式声明 |

**结论：`--project` 直读 `.eprj3` 时实际只有 7 条工艺几何规则生效**（`extractor.py` 只产出 `board`/`pads`/`vias`/`tracks`，不提取丝印、钢网开窗比、拼板与 V-CUT 状态）。另外 4 条要用离线快照手工补字段；2 条物理查表规则在未声明 `net_currents` / `net_voltages` 时**静默不报不猜**。

**别靠记忆，跑一条命令就知道：**

```bash
dfm-guard coverage --geometry cases/case2_mask/extracted.json
# 规则引擎共 15 条
# 本次输入可覆盖 9 条：
#   ✓ clearance_pad_pad ...
# 本次输入缺字段，以下 2 条不会触发（不是通过，是没查）：
#   ✗ panel_spacing  需要 `is_panel`（拼板状态）
#   ✗ vcut_margin    需要 `vcut_enabled`（V-CUT 状态）
#   ✗ trace_current  需要 `net_currents`（声明网络电流）
#   ✗ creepage_clearance 需要 `net_voltages`（声明网络电压）
```

`coverage` 是**每次扫描都该先跑一遍**的命令：它告诉你这次报告的结论覆盖了哪些检查项、哪些根本没查。

判据公式、边界值取舍、为什么某条是 fatal 而另一条是 cost，见 [`RULES.md`](RULES.md)。

> **边界取向：实测 == 下限判通过。** 例如环宽正好 0.050 mm 对下限 0.050 mm → PASS（配置写「最小 0.050」意味着 0.050 能做）。浮点比较带 `1e-12` 容差防误报。

---

## 架构

```text
                         ┌──────────────────────────────┐
                         │  config/jlc_default.yaml     │
                         │  全部工艺阈值 + 严重级映射   │
                         │  来源 URL + 抓取日期          │
                         └───────────────┬──────────────┘
                                         │ load_config()：校验必需键/数值/严重级
                                         ▼
 ┌───────────────┐            ┌─────────────────────┐
 │ board.eprj3   │            │  Scanner（编排）     │
 │ （嘉立创EDA） │            │  按注册顺序跑规则     │
 └───────┬───────┘            │  fatal > cost > delay│
         │                    └──────────┬──────────┘
         │  ┌────────────────────────────┴───────────────┐
         ▼  ▼                                            ▼
 ┌──────────────────────┐                    ┌────────────────────────┐
 │ Extractor（两级兜底） │                    │ RuleRegistry（15 条）   │
 │                      │                    │ clearance_pad_pad      │
 │ Level 1              │                    │ via_to_pad             │
 │   lceda-pro invoke   │                    │ drill_to_copper        │
 │   eda.pcb_*_getAll() │                    │ via_annular_ring       │
 │   mil → mm           │                    │ soldermask_bridge      │
 │                      │                    │ board_edge_margin      │
 │ Level 2              │                    │ paste_aperture         │
 │   extracted.json     │                    │ silk_on_pad            │
 │   （离线快照）        │                    │ trace_width            │
 └──────────┬───────────┘                    │ panel_spacing          │
            │                                │ vcut_margin            │
            │  两条路产出同一个 Geometry       └───────────┬────────────┘
            └────────────────┬───────────────────────────┘
                             ▼
                  ┌────────────────────────┐
                  │ Geometry（中间表示）    │
                  │ board / pads / vias    │
                  │ tracks / silks / nets  │
                  │ 统一 mm，稳定 ID        │
                  └───────────┬────────────┘
                              │
              ┌───────────────┴───────────────┐
              ▼                               ▼
    ┌──────────────────┐          ┌─────────────────────┐
    │ GeometryEngine    │          │ Violation[]         │
    │ Rect/Circle/      │          │ rule / severity     │
    │ Capsule/Polygon   │          │ measured / limit    │
    │ 精确距离 + 网格剪枝│          │ basis / fix_hint    │
    └──────────────────┘          └──────────┬──────────┘
                                             │
                                             ▼
                                  ┌─────────────────────┐
                                  │ Fixer（修复方案）    │
                                  │ 参数明确 → 自动修    │
                                  │ 需工艺参数 → manual │
                                  │ 带 confidence       │
                                  └──────────┬──────────┘
                                             │
                       ┌─────────────────────┴──────────────────┐
                       ▼                                        ▼
             ┌──────────────────┐                    ┌────────────────────┐
             │ 只出报告          │                    │ Pipeline（--apply） │
             │ violations.json  │                    │ 1. scan(before)    │
             │ report.html      │                    │ 2. apply_fixes     │
             └──────────────────┘                    │    （改深拷贝）     │
                       ▲                             │ 3. scan(after)     │
                       │                             │ 4. resolved /      │
                       │                             │    regressions     │
                       └─────────────────────────────┤    clean           │
                                                     └────────┬───────────┘
                                                              ▼
                                             ┌────────────────────────┐
                                             │ after.json             │
                                             │ fix_plan.json          │
                                             │ report.html（前后对比） │
                                             │ 退出码 0/1 → 可进 CI    │
                                             └────────────────────────┘
```

三个设计要点：

1. **提取与规则解耦。** 规则引擎只吃 `Geometry`，不关心数据来自 CLI 还是离线快照。CLI 挂了不影响审查能力——这是项目能活下来的底线。
2. **几何用精确形状距离，不用 AABB 近似。** AABB 对旋转焊盘和圆形焊盘会算大间距，导致**漏报**；而「看起来合规」实际会短路的板子是最危险的输出。`geometry_engine.py` 支持矩形/圆/胶囊/多边形两两求距，AABB 只用于候选对剪枝（它的值 ≤ 真实距离，所以剪枝安全）。
3. **修复必须复验。** 移动焊盘可能撞上别的东西。`--apply` 不是「改完就结束」，而是「改完再扫一遍，报告解决了多少、新增了多少」。新增回归会被单独列出来。

---

## 目录结构

```text
jlc-dfm-agent/
├── README.md                          # 本文件
├── SKILL.md                           # 给 AI Agent 加载的 skill 指令
├── LICENSE                            # MIT + NO CLAUDE (MITNC-1.0) 全文
├── pyproject.toml                     # 打包 / 依赖 / pytest 配置
├── .gitignore
│
├── config/
│   ├── jlc_default.yaml               # 默认工艺阈值（单双面 1oz 绿油，外置不写死）
│   ├── jlc_4layer.yaml                # 4 层板工艺预设（0.09mm 线宽/线距）
│   ├── jlc_black_mask.yaml            # 黑/白油墨预设（0.13mm 阻焊桥）
│   └── jlc_2oz.yaml                   # 2oz 厚铜工艺预设（0.20mm 阻焊桥 / 0.15mm 线宽）
│
├── src/dfm_agent/
│   ├── __init__.py                    # 版本号
│   ├── __main__.py                    # CLI：scan/run/ci/panelize/mix-panel/mcp/baseline/doctor 等
│   ├── models.py                      # 数据模型：Geometry/Pad/Via/Track/Violation/Fix + net_relation
│   ├── geometry_engine.py             # 精确几何：Rect/Circle/Capsule/Polygon + 非矩形板框多边形判定
│   ├── config.py                      # YAML 多预设加载与硬校验（--profile / --config）
│   ├── extractor.py                   # 两级提取：lceda-pro invoke / 离线快照 / load_board_size 快速路径
│   ├── epcb2.py                       # **静态解析 .epcb2**（板框/多边形outline/过孔/走线/独立焊盘）
│   ├── scanner.py                     # 规则编排 + 稳定排序
│   ├── fixer.py                       # 修复动作生成 + apply_fixes（改深拷贝）
│   ├── project_writer.py              # **安全子集写回**（copy-first 写回 .epcb2 + 封装边界保护）
│   ├── pipeline.py                    # 修复 → 复验，before/after 对比
│   ├── reporter.py                    # JSON + 单文件交互式 SVG 拼板工作台 + 根因聚类 HTML
│   ├── clustering.py                  # **告警聚类**（同根因合并，改一处解一片）
│   ├── cost.py                        # **成本估算**（板费/表面处理/返工风险）
│   ├── terminal_ui.py                 # **终端仪表盘**（零依赖 ANSI：比例条/聚类/成本/拼板图）
│   ├── baseline.py                    # **基线快照 + 回归告警**（save/diff，退化退出码 1）
│   ├── panelize.py                    # **拼板求解**（行式网格枚举/TOP-3 100×100特价框/板边DFM联动）
│   ├── panel_project.py               # **单板拼板工程生成**（copy-first 写 PANELIZE）
│   ├── multi_panel.py                 # **多板混拼 Guillotine 求解**（V-CUT 贯通判定 + 交互式 SVG）
│   ├── multi_panel_project.py         # **多板实体合并导出**（81 库去重 + 定位孔/Mark点/邮票孔）
│   ├── mcp_server.py                  # **零依赖 stdio MCP Server**（14 工具，NDJSON / Content-Length）
│   ├── validate.py                    # **官方 format validate 封装**（对比原始 vs 生成）
│   └── rules/
│       ├── __init__.py                # 导入即注册（顺序决定报告顺序）
│       ├── base.py                    # Rule 基类 + RuleRegistry + 规则隔离
│       ├── clearance.py               # 焊盘间距 / 过孔到焊盘 / 孔到铜
│       ├── annular.py                 # 过孔环宽
│       ├── soldermask.py              # 阻焊桥 / 钢网开窗比 / 丝印压焊盘
│       ├── track_clearance.py         # 走线-走线 / 走线-焊盘间距
│       └── geometry.py                # 线宽 / 板边距 / 拼板间距 / V-CUT 余量
│
├── cases/
│   ├── case1_clearance/
│   │   ├── extracted.json             # 几何快照（双层小板，4 埋点）
│   │   └── expect.json                # 预期检出（自动化验收用）
│   ├── case2_mask/
│   │   ├── extracted.json             # 四层板，3 埋点
│   │   └── expect.json
│   ├── case3_baseline/
│   │   ├── extracted.json             # 合规板，测不误报
│   │   └── expect.json
│   └── official/                      # **真实板**：官方参考板提取结果
│       ├── extracted.json             # 719 焊盘 / 380 过孔 / 2475 走线 / 74 网络
│       └── expected/violations.json    # 对齐嘉立创 LDI 1:1 工艺后 0 误报
│
├── tests/                             # 565 项 pytest
│   ├── test_geometry.py               # 22 项：形状距离 / 板边 / 候选对
│   ├── test_rules.py                  # 26 项：15 条规则边界值（另附 test_adversarial_jlc_spec.py 对抗回归集）
│   ├── test_cases.py                  # 15 项：三案例端到端 + 可复现性
│   ├── test_expectations.py           #  6 项：expect.json 与实测对齐
│   ├── test_extractor.py              #  9 项：mil→mm / 形状解析 / session id
│   ├── test_pipeline.py               #  3 项：修复 → 复验
│   ├── test_cli.py                    #  7 项：命令输出与退出码
│   ├── test_official_board.py         # 12 项：真实官方板数字锁定
│   ├── test_track_clearance.py        #  9 项：走线间距
│   ├── test_clustering_cost.py        # 14 项：聚类压缩比 / 成本计算
│   ├── test_terminal_ui.py            # 18 项：宽度计算 / 颜色开关 / 渲染
│   ├── test_baseline.py               # 14 项：确定性 / 退化改善新增消失
│   ├── test_panelize.py               # 21 项：网格求解 / 按量最优 / V-CUT
│   ├── test_panel_project.py          # 11 项：PANELIZE 写入 / copy-first
│   ├── test_validate.py               # 11 项：clean 判据 / 不可用不谎报
│   └── test_official_validation.py    #  3 项：官方校验零新增 + 无 CRLF
│
├── docs/
│   ├── PLAN.md                        # 立项方案（定位、赛道、时间表、风险）
│   ├── DESIGN.md                      # 技术设计（数据模型、规则接口、稳定性）
│   ├── RULES.md                       # 15 条内置规则逐条详解（13 工艺几何 + 2 物理查表）
│   ├── SUBMIT.md                      # 提交清单 + 评审四维度自检
│   ├── COMPETITOR-REPORT.md           # **竞品调研**（71 仓库方向分布 + 空白分析）
│   └── VIDEO-SCRIPT.md                # **演示视频脚本**（8 拍旁白 + 必录画面）
│
├── scripts/
│   ├── ci.py                          # **CI 门禁**（5 步：测试/自审/文档/案例/拼板+官方校验）
│   ├── self_audit.py                  # 对抗自审 14 项
│   ├── doc_consistency_audit.py        # 文档-代码一致性
│   ├── demo.ps1                       # 演示脚本（8 拍，录屏用）
│   ├── record_demo.ps1                # ffmpeg 抓屏 + 自动跑 demo
│   ├── validate_panel.py              # 单文件官方校验
│   ├── compare_validation.py          # 原始 vs 生成 对比
│   ├── verify_cases.py                # 一次性核对三案例结果
│   └── benchmark.py                   # 500 焊盘性能基准
│
└── out/                               # 运行产物（.gitignore 已排除）
```

---

## 与官方方向的对应关系

### 主体：方向 6「AI 辅助 DFM 检查」（AI Agent 赛道选题，本项目按自选题实现）

官方的 23 个参考方向里，「AI 辅助 DFM 检查」列在 **AI Agent 赛道**的 13 项中。本项目不接大模型，按官方唯一的赛道判别标准——「核心功能是否依赖大模型」——报**工具生态赛道**，并把这条方向作为**自选题**实现（官方 FAQ：可自行选题，灵感库仅供参考，项目规模不是统一门槛）。dfm-guard 的检查部分与该方向要解决的工程问题一致，逐条对上：

| 方向 6 的要求 | dfm-guard 的做法 | 位置 |
|---|---|---|
| 用真实工艺边界做检查，不拍脑袋定阈值 | 全部阈值外置到 YAML，**逐条附官网原文摘录**与抓取日期 | `config/jlc_default.yaml` |
| 检查结果要落到具体对象 | 每条违例带 `objects[]`（焊盘/过孔/走线 ID）、`location` 坐标、`measured` 实测值、`limit` 限值 | `models.py::Violation` |
| 要能区分严重程度 | 三档 `fatal` / `cost` / `delay`，可在配置里覆盖 | `models.py::Severity` |
| 要给修复方向，不能只报错 | 每条带 `fix_hint`；能自动修的给明确参数（`move_pad dx/dy`、`resize_via new_pad`、`widen_trace new_width`），不能修的标 `manual` 并说明原因 | `fixer.py` |
| 修完要能验证修好了 | `--apply` 把三步串起来：扫描 → 改深拷贝 → 复扫，输出 resolved / regressions / clean | `pipeline.py` |
| 要能进工程流程 | `ci` 子命令，有 fatal 退出码 1，可直接串 GitHub Actions | `__main__.py::cmd_ci` |
| 检查要基于真实工程数据 | 支持 `.eprj3` 直读（`lceda-pro invoke` + `eda.pcb_PrimitivePad.getAll()`） | `extractor.py::from_project` |
| 要能在没有客户端的环境跑 | 三级兜底：CLI → 静态解析 `.epcb2` → 离线快照 | `extractor.py` / `epcb2.py` |
| 结果要人能看懂 | 单文件 HTML 仪表盘 + **零依赖终端仪表盘**（`--ui`） | `reporter.py` / `terminal_ui.py` |

一个额外的设计选择：**坚持「不静默通过」**。CLI 连不上就抛错退出（码 3），配置缺键就抛错（码 2），规则崩了就产出 `delay` 违例而不是打条日志。DFM 工具最坏的行为是「什么都没报」而用户以为是「没问题」。

### 差异化：拼板与 V-CUT 编排（自选方向）

官方 23 个参考方向里**没有拼板**，而它是量产前最脏的活。调研 71 个参赛仓库后确认：
**拼板编排是零覆盖的空白**（详见 [`COMPETITOR-REPORT.md`](COMPETITOR-REPORT.md)）。

官方明说「不限制具体题目，自选题在立项审核、评审与获奖评比上完全一视同仁」，
所以这条自选方向与方向 6 同等成立。

| 拼板要解决的问题 | dfm-guard 的做法 | 位置 |
|---|---|---|
| 手工摆阵列费时 | 行式网格**精确枚举**，可证明最优 | `panelize.py::solve_grid` |
| 最大利用率 ≠ 最省钱 | 按订单量反推最省料方案，实测省 28% | `panelize.py::solve_for_qty` |
| 工艺边/间距/V-CUT 约束靠记 | 按官网原文校验，不合规直接提示 | `panelize.py::PanelSpec.validate` |
| V-CUT 手工画 | 按排布自动生成 V-CUT 线与连接筋 | `panelize.py::vcut_plan` |
| 拼板文件不会写 | copy-first 写入官方 `PANELIZE` 记录，原工程不动 | `panel_project.py` |
| 写完不知道对不对 | **官方 `format validate` 自校验**，问题数增加即失败 | `validate.py` |

---

## 工艺阈值从哪来

全部集中在 `config/jlc_default.yaml`：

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

来源：

- 板厂工艺参数页：<https://www.jlc.com/portal/vtechnology.html>
- SMT 工艺能力：<https://www.jlcsmt.com/>
- 抓取日期：**2026-12-08**（写在配置文件头部注释）

换板厂 / 换产线**不用改代码**：复制一份 YAML 改数值，`--config` 传进去。这也是为什么配置加载器做硬校验——配置是唯一事实来源，它错了整个工具就错了。

> 数值是「默认保守值」。量产前请以板厂最新工艺文件为准。我们把来源 URL 和抓取日期摆在最显眼位置，就是为了让你知道什么时候该重新核对。

---

## 已知限制

诚实写，不粉饰。

### 1. `.eprj3` 直读：已在官方参考板上验证，但 fresh headless 有竞态

已在打开的编辑器会话里，用官方参考板 `board/rev3-4layer` 读出 **719 pads / 380 vias / 2475 tracks**，板框 **96.52 × 49.53 mm**；`from_lceda_payload` 能正确转成 mm Geometry。

但 `--project` 从零启动 headless 会话时，编辑器/文档加载有竞态：`open` 返回 sessionId 后，工程树和 PCB 文档需要几秒才就绪。代码已加 `wait_for_project` + JS `waitAll`，仍可能受机器负载影响。CI 里建议先 `lceda-pro open` 预热，或改用离线快照。

**校准记录（2026-12-09）：** 初次用默认 config 扫官方参考板报 **456 条 fatal**（380 环宽 / 33 阻焊桥 / 32 焊盘间距 / 11 过孔到焊盘）。逐步定位后发现两类问题：

> ⚠️ **证据状态：历史观测，原始数据未随仓库发布。**
> **证据状态：现已可复现。** 官方参考板的提取结果已随仓库发布：
> `cases/official/extracted.json`（719 焊盘 / 380 过孔 / 2475 走线 / 74 网络）
> 与 `cases/official/expected/violations.json`（检出结果）。
> 复现只需一条命令，**不需要装编辑器**：
>
> ```powershell
> dfm-guard scan --geometry cases/official/extracted.json
> ```
>
> `tests/test_official_board.py` 的 12 项测试把这些数字锁死了，改错就红。

1. **解析器 bug（假阳性主因）：** `getState_Pad()` 返回 `['OVAL', w, h]` 时，`_parse_pad_shape` 未识别 `OVAL` 标签，掉进兜底分支当成 24×24 mil 方块，把 0.27×1.50 mm 的引脚焊盘放大成大块，导致相邻引脚全部「重叠」（32 条焊盘间距 + 33 条阻焊桥）。已补 `OVAL/OBROUND/ROUND/CAPSULE` 分支，并让胶囊形焊盘应用 `getState_Rotation()`。
2. **阈值口径与官方标准对齐：** 官方 DFM 扩展 `standards.ts` 对 FR4 ≥2 层只约束过孔孔径 ≥0.15 mm、外径 ≥0.25 mm，未规定固定环宽；按官方「外径比内径大 0.10 mm」折算单边环宽下限 **0.05 mm**，故 `min_annular_ring_mm = 0.05`；`min_via_to_pad_mm` 取 **0.10**（与 `standards.ts` 口径一致；官方工艺页未单列该值）。官方参考板 380 个过孔全部是 0.305/0.523 mm（单边环宽 0.109 mm），在 0.05 mm 下限之上，属可制造设计——阈值不拿单板实测最小值反推。

对齐嘉立创官网 2025-06 LDI 1:1 阻焊开窗（无旧 0.05 mm 单边补偿）与单边环宽 ≥0.050 mm 后，官方 4 层参考板（原 LED 脚距 0.198 mm ≥ 0.10 mm）实现 **0 误报**；另通过 `tests/test_adversarial_jlc_spec.py` 钉死官方合规板、异网过孔短路板与自动修复事务回滚陷阱板。

跑 `--project` 时如果 `connected: false`，会得到退出码 3 与明确的提示，不会静默返回空几何。

### 2. `doctor` 的退出码语义（CI 判错用）

| 退出码 | 含义 | 处置 |
|---|---|---|
| `0` | CLI 在且编辑器已连接 | 可用 `--project` |
| `5` | CLI 在，但编辑器未连（`connected: false`） | 打开编辑器，或改用 `--geometry` |
| `3` | 未找到 `lceda-pro` / `easyeda-pro` | 装客户端，或改用 `--geometry` |
| `4` | doctor 命令本身执行失败 | 检查客户端安装完整性 |

`5` 与 `3` 分开是为了让 CI 区分「装了但没开」和「根本没装」——告警该发给不同的人。**三者都不影响离线模式。**

### 3. 不支持 SPICE 仿真 / 电气检查

dfm-guard 不做电气仿真（阻抗场、压降、温升分布、信号完整性）；`trace_width` 仅查板厂最小线宽工艺极限。如需校验电源走线载流或高压网络间距，请在配置中显式声明 `net_currents` / `net_voltages` 启用内置查表类物理规则 `trace_current`（IPC-2221 查表）与 `creepage_clearance`（用户配置查表）。

### 4. V-CUT / 拼板规则需要工程提供额外字段

`panel_spacing` 和 `vcut_margin` 只在几何里带了以下字段时才生效，否则**静默返回空**（是「不适用」，不是「通过」）：

| 规则 | 需要的字段 |
|---|---|
| `panel_spacing` | `board.is_panel: true` + `board.unit_spacing` |
| `vcut_margin` | `board.vcut_enabled: true` + `board.vcut_lines` / `board.vcut_tab_widths` |

`.epcb2` 静态解析路径（`epcb2.py::to_geometry_dict`）现已自动提取 `PANELIZE` 记录中的 `unit_spacing`（邮票孔/铣槽）与 `vcut_lines`（零间距 V-CUT），可直接触发 `panel_spacing` 与 `vcut_margin` 规则形成闭环；`lceda-pro` CLI 直读路径（`from_lceda_payload`）受上游 API 限制暂未返回 `PANELIZE` 元数据。

### 5. `measured` / `limit` 可能为 `null`

**布尔相交判定类规则没有可比度量值，`measured` 和 `limit` 会是 `null`。** 当前明确属于这种情况的是 `silk_on_pad`（丝印与焊盘是否相交）。

另外要注意：凡是「相交 / 覆盖 / 包含」这类判定，即使将来新增规则，也可能只有布尔结论而没有标量。**下游消费 `violations.json` 时必须做 `None` 判断。**

```python
# 错误：会崩或打印 "None"
f"实测 {v['measured']:.3f} mm"

# 正确
m = v["measured"]
txt = f"{m:.3f} mm" if m is not None else "相交（无标量）"
```

同时提醒：`paste_aperture` 是**有**标量的（`measured` = 实际开窗比），只是它的修复转人工。别把两者搞混。

### 6. 钢网开窗比必须由数据提供，工具不猜

`paste_aperture` 只在焊盘带 `paste_ratio` 字段时才检查。缺失就跳过——开窗比取决于钢网厚度、开窗形状、面积比计算口径，工具不该瞎猜。

**「规则未触发」不等于「开窗比合格」，可能只是数据没提供。** 案例 2 的 `PAD_U2_1` 显式写了 `paste_ratio: 1.35` 才被检出。

### 7. 阻焊开窗补偿已外置，但仍是单一全局值

`soldermask_expansion_mm: 0.00`（JLC 2025-06 起 LDI 1:1 开窗；属 `config.py` 的必需键，缺了直接报错）。这条阈值影响阻焊桥判定的口径：

```
阻焊桥宽 = 焊盘间隙 - 2 × soldermask_expansion_mm
```

默认 0.00 时阻焊桥宽等于焊盘间隙；若板厂仍用非零补偿，按实际值改配置。例：某板厂补偿 0.05，焊盘间隙 0.180 → 桥宽 = 0.180 − 0.100 = **0.080 mm** < 0.100 → 报 fatal；同一块板在 JLC 默认 1:1 口径下判 0.180 合规。

限制在于它**只有一个全局值**：真实板厂对不同封装、不同油墨可能用不同补偿（常见 0.05~0.075，也有非均匀补偿），工具会按这个全局值统一扣减。按自己板厂的实际值改配置即可。

### 8. 多边形焊盘的开窗外扩用 AABB 保守近似

`pad_mask_shape` 对 `polygon` 形状用轴对齐包围盒外扩，而不是真正的多边形外扩。对不规则异形焊盘的阻焊桥判断会偏保守（多报）。报告里保留说明，不静默当合规，但精度确实不如矩形/圆形路径。

### 9. 异形板框已支持多边形直边轮廓，圆弧边仍按折线离散逼近

`Board.outline` 已接入 `geometry_engine.py`（`point_in_polygon` 射线法 + 逐边精确距离）：对 L 形缺口、带凹槽、45° 倒角等非矩形多边形板框，落在缺口或切角外部的对象会直接判距边 `0.000 mm`，不再漏报；`epcb2.py` 也会自动提取折线多边形 `OUTLINE` 顶点。

剩余边界：对于含真实圆弧（`ARC`）的圆形/圆角板框，当前仍按多边形折线顶点逼近处理，未直接做圆弧解析求距。

### 10. 性能已在合成数据与官方真实参考板上双重验证

`scripts/benchmark.py --all` 同时覆盖随机合成板与仓库内置官方真实 4 层参考板（`cases/official/extracted.json`：719 焊盘 / 380 过孔 / 2475 走线 / 74 网络）：
- **合成基准**（500 焊盘）：~34–45 ms；
- **真实官方板基准**：为 `clearance_track` / `via_to_pad` / `drill_to_copper` 引入无损空间网格 + AABB 剪枝后，15 条规则全量扫描中位耗时从 **41.9 s 降至 0.16 s（158 ms，提速 >260 倍）**，远优于 ≤30 s 验收门槛且 `--deterministic` 输出逐字节不变。超大规模板（如万级走线）仍建议按层拆分或后续评估 C/Rust 加速。

### 11. 成本 / 工期量化为公开档位量级估算（非实时 API 报价）

`cost.py::estimate_violation_impact` 已实现违例级工艺加价（按规则去重计费）、返工风险与典型 EQ/改版交期顺延（工作日）的确定性估算，并自动嵌入单文件 HTML 报告。需注意该数据基于嘉立创公开工艺档位做保守量级参考，实际结算价格与实时交期仍以下单系统为准。

### 12. 修复写回仅覆盖顶层安全子集，封装内部焊盘仍需手工微调

默认 `--apply` 改的是内存里的 `Geometry` 深拷贝（`fixer.py::apply_fixes`），产物是 `after.json` + 修复对比 HTML，默认不触碰源工程。

若显式传入 `--source-project <源.eprj3> --write-project <输出目录>`，`project_writer.py` 会按 **copy-first + 纯 LF 写回** 将 `.epcb2` 顶层记录可直接表达的安全子集（`LINE` 走线线宽、`VIA` 过孔外径与位移、独立 `PAD` 位移、`PANELIZE` 拼板间距）写入新工程副本，并自动跑官方 `lceda-pro format validate` 校验零新增错误。

**限制边界仍在**：器件焊盘图形定义在封装库（`LIB_Footprint`）中，静态写回**不会越权篡改封装库**；涉及封装内部焊盘位移、丝印或钢网层的动作会如实归入 `writeback.deferred`，仍需工程师按 `fix_plan.json` 在编辑器中落地。

### 13. 违例 ID 稳定性（已用 SHA1 跨进程锁定）

`vid` 由 `hashlib.sha1(rule_id + sorted(objects))` 生成，取前 8 位大写十六进制（形如 `V8F6A6510`）。**不依赖 `PYTHONHASHSEED`**，跨机器、跨进程、跨 Python 版本对同一违例都给出同一 ID，因此可以跨机器 diff 报告、也可以拿 ID 做修复对照。

> 早期版本曾用内置 `hash()`，受 `PYTHONHASHSEED` 影响（实测 SEED=1 与 SEED=99 得到完全不同的 ID 集），已改为 sha1 并加测试锁定。

### 14. 内层间距用的是外层阈值

`clearance_pad_pad` 对所有层用同一个 0.10 mm（官方单双面档）。多层板官方能力更好（0.09 mm），所以这条对多层板**偏保守**（会少量多报）。

---

## 测试

### 一条命令跑完全部门禁

```powershell
$env:LCEDA_EXE = "<你的安装目录>\lceda-pro.exe"   # 可选；不给则跳过拼板校验
python scripts/ci.py
```

`scripts/ci.py` 顺序执行 5 步，任何一步失败即返回非零：

| # | 门禁 | 检查什么 |
|---|---|---|
| 1 | 全量单测 | 565 项 |
| 2 | 对抗自审 | 14 项（含「假修复」「确定性」「copy-first」等） |
| 3 | 文档-代码一致性 | README 里每个数字/命令/阈值都必须能对上代码 |
| 4 | 内置案例预期值 | 3 个案例的 expect.json |
| 5 | **拼板生成 + 官方校验** | 生成拼板工程后跑 `lceda-pro format validate`，**问题数增加即失败** |

第 5 步是本项目最有价值的门禁：**它用官方校验器验收自己的输出**。
没有 `lceda-pro` 时该步自动跳过，并在输出里明说「跳过」，不假装通过。

### 只跑单测

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m pytest tests/ -q
```

本机实测输出：

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0
rootdir: <仓库根>
configfile: pyproject.toml
collected 565 items

（仅列尾部文件）
tests\test_skill_contract.py ...                                         [ 88%]
tests\test_terminal_ui.py ..................                             [ 93%]
tests\test_track_clearance.py .........                                  [ 95%]
tests\test_validate.py .........ss                                       [ 98%]
tests\test_yinyang_and_cad.py ......                                     [100%]

============================= 557 passed, 8 skipped in 12.72s ==============================
```

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `test_geometry.py` | 22 | 旋转矩形 / 圆 / 胶囊 / 多边形两两距离、板边距离、候选对剪枝 |
| `test_rules.py` | 26 | 15 条规则边界值（等于下限 / 差一点 / 远超） |
| `test_cases.py` | 15 | 三案例端到端 + 退出码 + 可复现性 + 违例 ID 稳定 |
| `test_expectations.py` | 6 | `expect.json` 与实际扫描 / 修复结果对齐 |
| `test_extractor.py` | 9 | mil→mm、形状解析（ELLIPSE/RECT/POLYGON）、session id 提取 |
| `test_cli.py` | 7 | `scan`/`run`/`ci`/`rules`/`explain` 输出与退出码 |
| `test_pipeline.py` | 3 | 修复 → 复验：resolved / regressions / clean |

只跑案例相关：

```powershell
python -m pytest tests/test_cases.py tests/test_expectations.py -v
```

性能基准：

```powershell
python scripts/benchmark.py
# pads=500 violations=26 elapsed=34.4 ms
```

---

## 许可证与致谢

### 许可证

**MIT + NO CLAUDE License (MITNC-1.0)**（`LicenseRef-MITNC-1.0`），全文见 [LICENSE](../LICENSE)。

除 Anthropic / Claude 及其关联方、人员、爬虫与自动化系统（见 `LICENSE` 第 2 节排除条款）外，任何个人和组织可按 MIT 条款自由使用、修改与分发（含商用），保留版权声明与许可证文本即可；`third_party/` 第三方开源样本及引用的官方扩展保留原作者原始许可。

### 致谢

- **嘉立创 / 立创EDA**：公开的板厂工艺参数页与 SMT 工艺能力文档是整个阈值表的依据来源；嘉立创EDA专业版的 `lceda-pro` CLI 与 `eda.*` API 是 `.eprj3` 直读路径的基础。
- **PyYAML**（MIT）：工艺配置解析。
- **pytest**（MIT）：565 项测试的框架。
- 每一个被板厂退过单、排队等过交期的硬件工程师——这个工具的存在理由就是让「点下单」少一点赌运气。

---

`#嘉立创EDA AI生态热身赛`
