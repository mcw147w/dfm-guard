# dfm-guard v0.7.2 演示视频分镜脚本（3 分钟真实 AI 客户端一镜到底）

> **参赛话题（视频标题或简介必须完整保留）**：`#嘉立创EDA AI生态热身赛`
> **赛道**：工具生态赛道 · **版本**：`v0.7.2` · **录制要求**：1080p、终端字号 ≥ 16pt、全程真实运行不剪掉等待、不虚构未跑结果。

## 一、录制前 30 秒环境检查

```bash
dfm-guard version                                # dfm-guard 0.7.2
dfm-guard rules                                  # 15 条已注册内置规则（13 条工艺几何 + 2 条物理查表）
pytest tests/ -q                                 # 630 collected，实测 628 passed, 2 skipped (.[dev] + lceda-pro)
node extensions/lceda-dfm-guard/scripts/build_eext.mjs   # 生成 dist/lceda-dfm-guard-0.7.2.eext
dfm-guard serve                                  # 本地轻桥 127.0.0.1:18765（配合嘉立创 EDA 侧边栏）
```

## 二、MCP 客户端配置片段（直接复制，录制零卡壳）

把下面片段粘贴进任意支持 stdio MCP 的 AI 客户端（Antigravity / Claude Code / Cursor / DSH 等）：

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

> 等价命令行：`dfm-guard mcp` 或 `python -m dfm_agent mcp`。挂载成功后客户端应看到 **14 工具**（含 `dfm_scan` / `dfm_rules` / `dfm_local_context` / `panelize_solve` 等），全部为确定性 JSON-RPC 2.0 工具。
> **工作目录说明**：MCP Server 已内置仓库根目录回退解析，支持从任意工作目录启动并直接识别仓库相对路径（如 `third_party/...`）；若客户端使用未执行 `pip install -e .` 的隔离 Python，请把 `command` 填为绝对 Python 路径，并将 `cwd` 设为 dfm-guard 仓库目录。

## 三、3 句可直接复制的自然语言提示词

1. **扫真板 + 3 mm 四向净空改板方案**
   > 请用 dfm-guard 扫描 `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2` 这块真实开源板，告诉我能不能直接下单、有几处致命违例；然后调用 `dfm_local_context` 给最严重的短路一个 3 mm 四向净空的可执行改板方案。
2. **物理查表边界（IPC-2221 载流 + IPC-2221B 电压间距）**
   > 给 `VBUS` 标 2A 电流、`HV_48V` 标 48V 电压再查一遍；如果当前板上没有这两个网络名，就映射到板上实际网络（例如 `USB_VBUS` 相对 `GND`）并说明哪些网络因未声明而静默，用 IPC-2221 载流与 IPC-2221B 电压间距双源核验。
3. **一键拼板降本（≤100×100mm 特价框）**
   > 请用 dfm-guard 对 `third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` 这块真实开源板求解 ≤100×100mm 嘉立创特价框拼板方案，给出利用率、阶梯成本对比，以及 V-CUT / 半孔冲突联动结果。

> **防卡壳口径（实测数据，可直接照念）**：
> - 真板 `PCB1_1.epcb2`：共 82 项违例，其中 **18 处 fatal 异网走线短路**（`0.051–0.076 mm < 0.10 mm`，`clearance_track`）；首条违例对象 `e1097` / `e1115`，板内坐标 `(21.77, 6.48) mm`，原始画布坐标 `(4916.6, -2845.0) mil`。
> - 物理查表：RA6E2 板实际网络为 `USB_VBUS`，声明 `USB_VBUS=2A` 且 `USB_VBUS=48V vs GND=0V` 可同时触发 `trace_current`（0.254 mm < 0.516 mm）与 `creepage_clearance`（0.127 mm < 0.130 mm）；若改用 4 层板 `third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2`（`96.52×49.53 mm`）做物理查表演示，声明 `VBUS=2A` 可命中 25 处 `trace_current`（0.2032 mm < 0.516 mm）。未声明的网络一律静默，不报不猜。
> - 真实开源板 breath555 `pcb1.epcb2`（`68.00×32.00 mm`，2 层）：`panelize_solve` 直读 `geometry_path` 开启板边 DFM 联动（`geometry_checked=true`）——最小板边距 `0.328 mm < 0.40 mm`（`J2.3` / `J2.4` 两处焊盘）触发 V-CUT 冲突，`vcut_safe=false`、`recommended_cut=stamp` 自动切换邮票孔；TOP-1 `1×2` 拼板 `78.00×75.61 mm` 卡进 `≤100×100mm` 特价框，利用率 `73.8%`，约 ¥36.27/拼（¥1.21/片）；TOP-2 `3×5` 邮票孔 `217.19×176.42 mm`，利用率 `85.2%`，约 ¥31.42/拼（¥1.05/片）；TOP-3 `3×5` V-CUT `213.99×170.02 mm`，利用率 `89.7%`，约 ¥29.83/拼（¥0.99/片，`dfm_safe=false` 因板边 V-CUT 冲突）。

## 四、3 分钟一镜到底分镜表

| 时间段 | 画面 / 现场操作 | 旁白与硬证据 |
|---|---|---|
| **0:00–0:20** | 开场：展示板厂退单 / 加价 / 返修三个真实痛点，切到已挂载 `dfm-guard` **14 工具** stdio MCP Server 的真实 AI 客户端界面（工具列表可见 14 个确定性工具） | 官方免费 JLCDFM 擅长云端终审与 GUI，但无法被 AI Agent / CI 无人离线直调；dfm-guard 是下单前的确定性离线第一道网，AI 客户端挂上就能直接调用。 |
| **0:20–1:15** | **一镜到底自然语言扫真板**：输入提示词 1，让 AI 直接扫描真实开源板 `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2`；AI 自动调用 `dfm_scan` 返回 **18 处致命短路**（`0.051–0.076 mm`），再自动调用 `dfm_local_context` 输出 3 mm 局部拓扑 | 不装桌面端、零网络直读真实 `.epcb2`，毫秒级拦截 18 处异网短路；`dfm_local_context` 给出 3 mm 半径内器件位号、敏感网络标签与 **±X / ±Y 四向净空余量**（如首条违例最空旷方向 `+Y` 净空约 `1.96 mm`），形成可直接落地的改板方案，而不是泛泛报错。 |
| **1:15–1:45** | **物理查表边界演示**：自然语言追问“给 `VBUS` 标 2A 电流、`HV_48V` 标 48V 电压再查一遍”（提示词 2），AI 自动映射板上实际网络并再次调用 `dfm_scan` | 触发 `trace_current`（IPC-2221 载流经验式）与 `creepage_clearance`（IPC-2221B 电压间距 Table 6-1 双源核验）；每条违例都带出处与阈值。**未声明电流/电压的网络静默不猜**，查表不是仿真、不伪造结论。 |
| **1:45–2:20** | **一键拼板降本收尾**：输入提示词 3，让 AI 对真实开源板 `third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` 求解 `≤100×100mm` 嘉立创特价框拼板方案 | AI 调用 `panelize_solve` 直读 `.epcb2` 并开启板边 DFM 联动（`geometry_checked=true`）：检出 `J2.3` / `J2.4` 距板边 `0.328 mm < 0.40 mm` 自动切邮票孔；TOP-1 `1×2`（`78.00×75.61 mm`，利用率 `73.8%`，约 ¥1.21/片）卡进特价框，并输出 TOP-2 / TOP-3 阶梯成本对比与 `dfm_safe` 联动结果。 |
| **2:20–2:35** | **15 秒实机点亮硬证据**：切到已安装 `extensions/lceda-dfm-guard/dist/lceda-dfm-guard-0.7.2.eext` 的**嘉立创 EDA 专业版**，打开 `dfm-guard` 侧边栏工作台扫描同一块真板 `PCB1_1.epcb2`，点击列表第一条违例 | 画布**瞬间自动居中缩放并高亮选中短路走线 `e1097` / `e1115`**：优先调用 `pcb_SelectControl.clearSelected` → `doSelectPrimitives(['e1097','e1115'])` → `dmt_EditorControl.zoomToSelectedPrimitives()`，无原生 ID 时回退 `dmt_EditorControl.zoomToRegion`（原始画布 mil 坐标，零偏移），并弹出 `已定位并高亮违例图元: e1097, e1115`。 |
| **2:35–3:00** | **收尾定格**：展示 `pytest tests/ -q` **全量实跑结果**，本机实测 630 项测试（628 通过、2 跳过）与 47 条历史标注分栏对账（本地复算 16，缺缓存 31）（`docs/CONFUSION_MATRIX.md`：板级 / 规则级致命 FN=0、FP=0）；画面定格仓库地址与完整话题标签 | 15 条内置规则（13 条工艺几何 + 2 条物理查表）、7 套内置工艺预设（含 `jlc_2026q1` 季度锁定快照）、14 工具 MCP Server、`.eext` 真机定位高亮全链路实测；诚实定位为官方 JLCDFM 下单前的离线第一道网。仓库：<https://github.com/mcw147w/dfm-guard> · `#嘉立创EDA AI生态热身赛` |

## 五、录制要点

- **必须展示真实运行**：AI 客户端的工具调用、JSON 结果、EDA 画布缩放高亮均现场触发，不能只放截图。
- **AI 客户端先挂好 MCP**：录制前用 §二 的配置片段确认 `tools/list` 返回 14 个工具，避免现场配置卡壳。
- **终端字号 ≥ 16pt**，分辨率 1080p；中文编码先设好 `chcp 65001`、`$env:PYTHONUTF8 = "1"`。
- **不要剪辑掉等待**：扫描本身是毫秒级，真实等待比剪接更有说服力。
- **视频简介必须含** `#嘉立创EDA AI生态热身赛`（完整保留，不要拆开或改写）。
