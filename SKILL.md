---
name: dfm-guard
description: 在嘉立创（JLC）下单前对 PCB 做可制造性（DFM）预检与拼板降本编排：用真实板厂/SMT 产线工艺边界扫描板子几何，输出「会报废 / 会加价 / 会拖延」三档违例、根因聚类与参数化修复方案（支持 copy-first 安全子集落盘写回），并联动板边几何求解 TOP-3 拼板方案（含 100×100mm 特价框评估、V-CUT/邮票孔自动切换与内联 SVG 报告）。当用户说「这板子能不能下单」「帮我做个 DFM 预检」「怎么拼板最省钱」「能不能卡进 100×100 特价板」「V-CUT 会不会切到焊盘」时使用。
license: LicenseRef-MITNC-1.0
---

# dfm-guard · DFM 预检 Skill

给 AI Agent 用的操作指令。目标：让 Agent 在用户点「下单」之前，把一块 PCB 的工艺违例查出来、说清楚、给修法、修完复验。

**这个 Skill 不做的事：** 不画板、不改原理图、不做电气仿真。它只查几何工艺边界。

---

## 1. 何时触发

命中以下任一即加载本 Skill：

| 用户说法 | 实际任务 |
|---|---|
| 「这块板能不能直接下单 / 能不能打样」 | 全量 DFM 预检 |
| 「帮我做个 DFM 预检 / 可制造性检查 / 工艺检查」 | 全量扫描 |
| 「板厂为什么退我单 / 说间距不够 / 说线宽太细」 | 定向扫描 + 解释依据 |
| 「这个焊盘间距 0.13 能不能过 / 0.15 是不是下限」 | 单规则判据查询 |
| 「打样回来阻焊连桥了 / 上锡不良 / 丝印缺字」 | 阻焊 / 钢印 / 丝印相关规则 |
| 「拼板间距够不够 / V-CUT 会不会切到器件」 | 拼板 / V-CUT 规则（或走 §3.6 拼板联动预检） |
| 「帮我拼板 / 怎么拼最省料 / 卡进 100×100 特价板」 | `panelize` TOP-3 拼板求解 + SVG 报告（见 §3.6） |
| 「把能自动修的写回工程副本」 | `scan --apply --write-project` 安全子集落盘 |
| 「改完这些要多少钱 / 会拖几天」 | **违例加价只能定性回答**；板材面积料费仅可引用公开平米单价量级估算（见 §7） |

**不触发：** 让 AI 从需求生成一块新板（那是另一个方向）、纯电气问题（阻抗/压降/信号完整性）、Gerber 文件格式转换。

---

## 2. 前置检查（按顺序，30 秒内做完）

### 2.1 Python 版本

```powershell
python --version
```

要求 **Python 3.10+**。低于 3.10 直接告知用户升级，不要尝试绕过（`from __future__ import annotations` 用了 3.10+ 语法）。

### 2.2 dfm-guard 是否可执行

按顺序试，第一个成功的就用它，后面不再试：

```powershell
# 1) 直接调用（已 pip install -e 的情况）
dfm-guard version

# 2) 模块方式（不依赖 PATH，最稳）
python -m dfm_agent version

# 3) 没安装：用 PYTHONPATH 指向 src
$env:PYTHONPATH = "<仓库根>\src"   # 换成你自己的仓库路径
python -m dfm_agent version
```

核对实际输出与目标安装版本是否一致。当前内部候选预期输出 `dfm-guard 0.8.0`。

### 2.3 三态判定

| 结果 | 含义 | 下一步 |
|---|---|---|
| 输出与目标安装版本一致 | 就绪 | 走 §3 流程 |
| `ModuleNotFoundError: No module named 'dfm_agent'` | 未安装且未设 PYTHONPATH | 设 PYTHONPATH 后重试；仍失败走 §5.1 |
| `dfm_guard` 不是内部或外部命令 | PATH 里没有 Scripts | 改用 `python -m dfm_agent` |

**不要因为命令找不到就停止。** 换成 `python -m dfm_agent` 或设 `PYTHONPATH` 通常就能跑。

---

## 3. 执行流程（五步，不许跳）

### Step 1 — `doctor`：探测编辑器连接状态

```powershell
dfm-guard doctor
```

三种结果，含义完全不同：

| 输出 | 含义 | 后续 |
|---|---|---|
| `CLI 可执行: ...` + `"connected": true` | 编辑器在跑，Bridge 通了 | 可用 `--project` 直读 `.eprj3` |
| `CLI 可执行: ...` + `"connected": false` | 找到可执行文件但编辑器没开 | **只能用 `--geometry` 离线快照** |
| `[未就绪] 未找到 lceda-pro / easyeda-pro` | 没装桌面客户端 | 只能用 `--geometry` 离线快照 |

> 环境备注：若 `doctor` 报 `connected: false`，说明 CLI 找到了但编辑器没连上。这不**影响**离线模式（`--geometry`）跑案例。

**关键判断：** 只要不是 `connected: true`，就不要用 `--project`。它必然失败（退出码 3），白跑一趟。

### Step 2 — `scan`：扫描

**离线模式（默认走这条）：**

```powershell
dfm-guard scan --geometry <快照路径>.json --out out/<项目名>
```

**CLI 直读模式（仅在 `connected: true` 时）：**

```powershell
dfm-guard scan --project <path>\board.eprj3 --out out/<项目名>
```

**带修复闭环：**

```powershell
dfm-guard scan --geometry <路径>.json --apply --out out/<项目名>
```

常用附加参数：

- `--only clearance_pad_pad,board_edge_margin` — 只查这几条
- `--skip panel_spacing,vcut_margin` — 跳过需额外字段的规则
- `--config <自定义>.yaml` — 换板厂阈值
- `--profile jlc_4layer|jlc_black_mask|jlc_2oz` — 一键切换嘉立创官方 4 层 / 黑白油墨 / 2oz 厚铜预设
- `--dry-run` — 配合 `--apply` 使用：仅预演每条修复的变更量与安全回滚结果，禁止 `--write-project` 落盘
- `--json --quiet` — 只要机器可读输出

**改板前后对比（回归门禁）：**

```powershell
dfm-guard diff <旧板>.epcb2 <新板>.epcb2 --html out/diff.html
```

### Step 3 — 读 `violations.json`

扫描后必读这个文件，不要只看 CLI 摘要（摘要丢了 `objects` / `measured` / `basis`）。

```json
{
  "geometry": {"pads": 6, "vias": 3, "tracks": 4, "silks": 2, "nets": 4},
  "summary": {
    "total": 4, "fatal": 4, "cost": 0, "delay": 0,
    "by_rule": {"clearance_pad_pad": 1, "soldermask_bridge": 1,
                "via_annular_ring": 1, "trace_width": 1},
    "elapsed_ms": 1
  },
  "violations": [
    {
      "id": "V00715",
      "rule": "clearance_pad_pad",
      "severity": "fatal",
      "message": "焊盘 PAD_R1_1 与 PAD_R1_2 间距 0.080 mm < 工艺下限 0.100 mm（网络 VCC/LED_A，层 top）",
      "objects": ["PAD_R1_1", "PAD_R1_2"],
      "location": {"x": 5.0, "y": 4.635},
      "measured": 0.08,
      "limit": 0.10,
      "basis": "嘉立创官方工艺：同层异网焊盘最小间距 0.10 mm",
      "fix_hint": "将 PAD_R1_2 沿最短路方向外移 0.030 mm，或缩小焊盘"
    }
  ],
  "fixes": [
    {
      "violation_id": "V00715",
      "action": "move_pad",
      "target": "PAD_R1_2",
      "params": {"dx": 0.0, "dy": -0.03},
      "expect": "间距 0.130 → 0.160 mm",
      "confidence": 0.9
    }
  ],
  "config": {"manufacturer": "JLC", "version": "2026.12",
             "source_url": "https://www.jlc.com/portal/vtechnology.html"}
}
```

必须逐条提取的字段：`severity`、`rule`、`objects`、`measured`、`limit`、`basis`、`fix_hint`，以及 `fixes[]` 里对应的 `action` / `target` / `params` / `confidence`。

**注意两个坑：**

1. `measured` 和 `limit` **可能为 `null`**（`silk_on_pad` 是布尔相交判定，没有标量）。别直接格式化输出，先判空。
2. `fixes[]` 里 `action = "manual"` 的条目 `confidence` 是 `0.0`，表示**必须人工处理**，不要把它当成可自动修复。

### Step 4 — 按严重级汇报

**顺序固定：fatal → cost → delay。** 不许把 cost 放在 fatal 前面，也不许因为 cost 数量多就把它说成主要问题。

| 严重级 | 汇报口径 | 结论强度 |
|---|---|---|
| `fatal` | 「这些会导致**退单或报废**，下不了单」 | 必须改完才能下单 |
| `cost` | 「这些**做得出来，但会加价或降良率**」 | 可以下单，需接受成本或改设计 |
| `delay` | 「这些**需要工程确认**，可能拖交期」 | 需要人介入判断 |

如果有 fatal，第一句话必须是「不建议直接下单」，并且说清有几条。

### Step 5 — 给修复建议

对每条违例，从 `fixes[]` 找到对应项：

- **`action != "manual"`**：直接给出参数化动作。
  例：`move_pad PAD_R1_2 dx=0.000 dy=-0.030`（间距 0.130 → 0.160 mm，置信度 0.9）
  置信度 < 1.0 的要提醒「移动后可能撞到邻近对象，需复验」。
- **`action == "manual"`**：如实说「这条不能自动修」，并引用 `expect` 字段说明原因（如「钢网开窗需按实际 stencil 参数调整」）。

若用户要「改了给我看」，用 `--apply` 复验：

```powershell
dfm-guard scan --geometry <路径>.json --apply --out out/<项目名>
```

读输出里的五个数：`修复前`、`已应用`、`转人工`、`已解决`、`新增回归`、`修复后`。**新增回归不为 0 时必须明确告警**——那说明修复引入了新问题。

若用户提供了源 `.eprj3` 工程并要求落盘生成修复后的工程副本，使用 copy-first 写回：

```powershell
dfm-guard scan --geometry <快照>.json --apply --source-project <源>.eprj3 --write-project out/fixed_proj --out out/<项目名>
```

**必须如实汇报 `writeback` 边界：** 仅 `.epcb2` 顶层记录（`LINE` 线宽、`VIA` 外径与位移、独立 `PAD` 位移、`PANELIZE` 间距）直接写入副本并通过官方 `format validate` 校验；器件封装内部焊盘（`LIB_Footprint`）会列入 `deferred`，需用户在编辑器中微调。

### Step 6（按需）— `panelize`：拼板 TOP-3 求解、板边联动与 SVG 报告

当用户询问拼板方案、材料利用率、打样怎么省料或生成拼板工程时执行：

```powershell
# 1) 离线几何快照：自动启用「DFM × 拼板」板边冲突预检 + TOP-3 方案 + 单文件 SVG HTML 报告
dfm-guard panelize --geometry <快照>.json --qty <目标片数> --auto-safe --html out/panel_report.html --json

# 2) 有源 .eprj3 工程且需生成可打开的拼板工程副本（自动跑官方 format validate 校验）
dfm-guard panelize --project <源>.eprj3 --qty <目标片数> --generate out/panel_proj --html out/panel_report.html --json
```

汇报 `panelize` 结果时必须检查并说明三件事：

1. **`dfm_check` 板边联动结论**：
   - `recommended_cut == "fix_board_first"`（存在 `<0.20 mm` 对象）：明确警告 V-CUT 与邮票孔均有铣边露铜风险，先改单板；
   - `recommended_cut == "stamp"`（存在 `[0.20, 0.40) mm` 对象，或拼板外框 `<70 mm`）：说明 V-CUT 会切伤边缘铜皮或无法上机夹持，推荐使用邮票孔（`STAMP`，间距 `1.6 mm`）；
   - `geometry_checked == false`（仅静态板框）：必须如实声明「仅读取了板框尺寸，未检查单板内部边缘铜皮」。
2. **`top_plans` TOP-3 候选对比**：列出推荐方案与备选方案的切法、行列数、每板片数 × 板数、外形尺寸（标注是否 `≤100×100mm` 特价尺寸框）、材料利用率与料费，并声明料费按嘉立创公开平米单价估算。
3. **交付产物**：指向生成的单文件 `panel_report.html`（离线交互式 SVG 工作台）及新拼板工程路径（若有）。

若用户要把**多款不同尺寸的小板混拼到一张板里**，调用 `mix-panel`（支持纯尺寸 `--board` 或真实工程实体合并 `--project-board ... --generate`）：

```powershell
dfm-guard mix-panel --board MCU:50x40:1 --board KeyPad:35x20:2 --panel-w 100 --panel-h 100 --html out/mix_panel.html --json
```

### MCP 直连模式（可选，零第三方依赖）

支持 MCP 协议的宿主（Claude Code / Antigravity / Cursor / DSH）可直接挂载内置 14 工具 stdio MCP Server：

```json
{
  "mcpServers": {
    "dfm-guard": {
      "command": "python",
      "args": ["-m", "dfm_agent", "mcp"]
    }
  }
}
```

---

## 4. 输出格式约定

### 4.1 标准报告骨架

```markdown
## DFM 预检结果：<板子名>

**结论：** <不建议下单 / 可下单但需接受加价 / 可下单>
（共 N 条：致命 X / 加价 Y / 拖延 Z）

### 致命（必须改，X 条）

| # | 规则 | 对象 | 实测 | 下限 | 位置 | 修复 |
|---|---|---|---|---|---|---|
| 1 | `clearance_pad_pad` | PAD_R1_1 / PAD_R1_2 | 0.130 mm | 0.150 mm | (5.00, 4.64) | 移 PAD_R1_2 dy=-0.030 |

### 加价（可改可接受，Y 条）

<同上表格>

### 拖延（需工程确认，Z 条）

<同上表格>

### 工艺依据
<逐条引用 basis 字段 + config.source_url>

### 建议下一步
<按优先级给 1-3 条动作>
```

### 4.2 数字格式

- 尺寸统一 `0.000 mm`（三位小数），与 `violations.json` 的 `measured` 对齐
- 不四舍五入成「约 0.13」，直接写 `0.130 mm`
- 差值写明方向：`差 0.020 mm`，不是「差一点」

### 4.3 必须引用的元信息

每次报告结尾都要带：

```
工艺源：JLC v2026.12 · https://www.jlc.com/portal/vtechnology.html
规则数：15 条 · 扫描对象：pads=6 vias=3 tracks=4 silks=2
```

这样用户知道结论建立在什么阈值上。

---

## 5. 错误处理

### 5.1 CLI 不可用 → 降级到离线快照

这是**最重要的降级路径**。CLI 挂了、编辑器没开、`connected: false`，都不影响离线扫描。

```powershell
# 完整降级序列
$env:PYTHONPATH = "<仓库根>\src"   # 换成你自己的仓库路径
python -m dfm_agent scan --geometry cases/case1_clearance/extracted.json --out out/fallback
```

如果用户手上的板子只有 `.eprj3` 没有 `extracted.json`，告诉他两条路：

1. 在编辑器里「导出 Gerber / 坐标文件」，再转成 `extracted.json`（字段格式见 §6）
2. 启动编辑器客户端，让 `doctor` 变 `connected: true`，再走 `--project`

**绝不能说「没装客户端所以查不了」。** 离线路径永远可用。

### 5.2 退出码含义

| 退出码 | 含义 | Agent 应对 |
|---|---|---|
| `0` | 无致命违例 | 正常汇报 |
| `1` | 有致命违例 | **正常结果**，不是错误。继续汇报 |
| `2` | 配置错误 | 检查 YAML 缺键/负数/严重级拼错 |
| `3` | 几何提取失败 | 文件不存在 → 查路径；`connected:false` → 降级离线 |
| `4` | `doctor` 探测失败 | 环境问题，降级离线 |

**退出码 1 不是失败。** 检出致命违例本来就是工具的产出。别把它当报错吞掉。

### 5.3 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `ModuleNotFoundError: dfm_agent` | 未安装 | `$env:PYTHONPATH="...\src"` |
| `[配置错误] 配置缺少必需键: min_xxx` | YAML 不全 | 从 `config/jlc_default.yaml` 复制一份改 |
| `[提取失败] 几何快照不存在` | 路径错 | `Test-Path` 确认；注意 Windows 用正斜杠或转义 |
| `[提取失败] CLI 报告 connected:false` | 编辑器没开 | 改用 `--geometry` |
| 中文乱码 | Windows 控制台编码 | `chcp 65001` 或 `$env:PYTHONUTF8="1"` |
| 扫描耗时异常长 | 焊盘量很大 | 正常现象（未做性能优化），不是卡死 |

---

## 6. 几何快照格式（用户要自己准备数据时用）

`extracted.json` 的最小结构：

```json
{
  "board": {
    "width": 40.0, "height": 30.0,
    "layer_stack": ["L1", "L2"],
    "is_panel": false,
    "vcut_enabled": false
  },
  "pads": [
    {"id": "PAD_1", "net": "VCC", "x": 5.0, "y": 5.0,
     "w": 1.0, "h": 0.6, "shape": "rect", "rot": 0, "layer": "top",
     "is_smd": true, "paste": true, "paste_ratio": 1.0}
  ],
  "vias": [
    {"id": "VIA_1", "net": "GND", "x": 10.0, "y": 15.0,
     "drill": 0.3, "pad": 0.6}
  ],
  "tracks": [
    {"id": "TRK_1", "net": "VCC", "width": 0.25,
     "pts": [[10.0, 15.0], [20.0, 10.0]], "layer": "top"}
  ],
  "silks": [
    {"id": "SILK_1", "x": 4.5, "y": 6.0, "w": 1.5, "h": 0.3, "layer": "top_silk"}
  ],
  "nets": {"VCC": 5, "GND": 6}
}
```

要点：

- **单位一律 mm**，坐标原点在板框左下角
- `shape` 可选 `rect` / `circle` / `obround` / `polygon`（polygon 需额外 `points`）
- `paste_ratio` 只在有钢网开窗数据时填，不填则跳过 `paste_aperture` 规则
- 拼板间距要 `board.is_panel: true` + `board.unit_spacing`
- V-CUT 要 `board.vcut_enabled: true` + `board.vcut_lines` / `board.vcut_tab_widths`
- 缺字段不会报错，但对应规则会**静默不触发**（不是通过）——必须告知用户

---

## 7. 禁止事项

### 7.1 不得虚构违例

工具报了几条就是几条。**不许**：

- 凭「经验」补充工具没报的问题（「我感觉这个散热不行」要看用户是否问，不是 DFM 结论）
- 把 `--skip` 跳过的规则说成「已检查通过」
- 把 `null` 的 `measured` 编造成一个数字
- 在没有 `paste_ratio` 字段时说「钢网开窗比正常」

如果某条规则因为缺字段没跑，**明确说「该项未检查，因为几何数据缺 XXX 字段」**。

### 7.2 不得跳过致命项

`fatal` 级违例必须**每一条都出现在报告里**，包括：

- 不许因为「用户只问了间距」就省略同时检出的其他 fatal
- 不许把多条 fatal 合并成「几处间距问题」
- 不许在结论里含糊说「有一些问题」而不给数字

结论句必须含具体数字：`存在 3 条致命违例`，不是 `存在一些致命违例`。

### 7.3 不得把 cost 说成 fatal，反之亦然

严重级由配置决定，不由 Agent 判断。用户如果想改严重级，改 YAML 里的 `severity:`，不要口头重分类。

### 7.4 不得给出没有依据的成本/工期数字

工具目前**不产出金额和天数**。所以：

- ❌「这大概要加 50 块」
- ❌「会拖 3 天」
- ✅「这是 `cost` 级，属于会加价或降良率的项；具体金额要问板厂报价」
- ✅「这是 `fatal` 级，板厂通常会直接拒单」

### 7.5 不得声称 `--project` 可用而实际未验证

如果 `doctor` 不是 `connected: true`，就不要演示 `--project` 命令并声称能跑。可以说「这条路径需要编辑器在跑，当前环境未连通」。

### 7.6 不得修改 `src/` 来「修好」结果

如果用户觉得某条不该报，正确做法是改 `config/jlc_default.yaml` 的阈值或 `severity`，**不是改规则代码**。改代码会让回归测试红掉（测试集钉住了三案例的预期值）。

---

## 8. 快速参考

### 15 条规则速查（13 条工艺几何 + 2 条物理查表，对齐 `config/jlc_default.yaml`）

| ID | 名称 | 默认级 | 关键阈值 |
|---|---|---|---|
| `clearance_pad_pad` | 焊盘间距 | fatal | ≥ 0.10 mm |
| `clearance_track` | 走线间距 | fatal | 线-线 ≥ 0.10 / 线-盘 ≥ 0.10 mm |
| `via_to_pad` | 过孔到焊盘 | fatal | ≥ 0.10 mm |
| `clearance_via_via` | 过孔到过孔 | fatal | 焊盘 ≥ 0.10 / 孔边 ≥ 0.20 mm |
| `drill_to_copper` | 孔到铜 | fatal | ≥ 0.20 mm |
| `via_annular_ring` | 过孔环宽 | fatal | ≥ 0.05 mm（外径比内径大 0.10 mm） |
| `soldermask_bridge` | 阻焊桥 | fatal | ≥ 0.10 mm（LDI 1:1 开窗） |
| `board_edge_margin` | 板边距 | fatal | ≥ 0.20 mm（锣边） |
| `paste_aperture` | 钢网开窗比 | cost | 0.90 ~ 1.10 |
| `silk_on_pad` | 丝印压焊盘 | cost | 不得相交 |
| `trace_width` | 线宽 | fatal | ≥ 0.10 mm |
| `panel_spacing` | 拼板间距 | cost | ≥ 1.60 mm |
| `vcut_margin` | V-CUT 余量 | cost | 筋 ≥ 2.00 / 距线 ≥ 0.40 mm |
| `trace_current` | 线宽载流查表（IPC-2221） | fatal/cost | 仅校验 `net_currents` 显式声明电流的网络；未声明静默 |
| `creepage_clearance` | 电压差间距查表（用户配置） | fatal | 仅校验 `net_voltages` + `voltage_clearance_tiers/pairs` 声明对；未声明静默 |

查单条细节：`dfm-guard explain <rule_id>` / `dfm-guard rules --profile jlc_2026q1 --json`（另支持 `scan/ci --junit` 与根目录 `.pre-commit-hooks.yaml`）

### 三个内置案例（可用来验证环境）

| 案例 | 预期检出 | 命令 |
|---|---|---|
| `case1_clearance` | 4 条（致命 4 / 加价 0） | `dfm-guard run case1_clearance` |
| `case2_mask` | 4 条（致命 2 / 加价 2） | `dfm-guard run case2_mask` |
| `case3_baseline` | 0 条（合规板，测不误报） | `dfm-guard run case3_baseline` |

**自检技巧：** 环境搭好后先跑 `case1_clearance`，如果得到 4 条（致命 4），说明工具链正常。对不上就是环境或配置有问题，先别扫用户的板子。

---

## 9. 一句话工作流

```
doctor 看连接 → scan --geometry 扫描 → 读 violations.json
→ fatal 优先汇报（给数字）→ 引 basis 说依据 → 按 fixes 给参数化修复
→ 需要验证就 --apply 复验 → 检查 regressions 是否为 0
```


## 四步制造门禁 MCP 闭环（Agent 标准工作流）

当画板或编码 Agent 完成 PCB 布局布线后，通过 `dfm-guard mcp`（stdio JSON-RPC 2.0）按以下 4 步执行确定性制造门禁：

1. **初扫拦截**：调用 `dfm_scan(geometry_path="cases/case1_clearance/extracted.json", apply_fixes=False)`，获取 `fatal` 违例列表与工艺依据。
2. **事务修复**：调用 `dfm_scan(geometry_path="cases/case1_clearance/extracted.json", apply_fixes=True)`，自动应用白名单安全修复并触发防断网连通性门禁。
3. **复验归零**：检查返回 `after.summary.fatal == 0`；若仍有无法自动修复的项（`MANUAL`），将精确参数交由工程师人工复核。
4. **拼板降本**：调用 `panelize_solve(board_w=40, board_h=30, qty=30, cut="vcut")`，生成 TOP-3 拼板方案与 `≤100×100 mm` 特价框推荐。

一键本地复现脚本：`python scripts/agent_demo.py`（详见 `docs/AGENT_DEMO.md`）。
