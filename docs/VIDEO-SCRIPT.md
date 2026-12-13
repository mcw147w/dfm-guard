# dfm-guard v0.3.0 五分钟演示视频可执行分镜脚本

> **参赛话题（视频标题或简介必须完整保留）**：`#嘉立创EDA AI生态热身赛`
> **赛道**：工具生态赛道 · **版本**：`v0.3.0` · **录制要求**：1080p、终端字号 ≥ 16pt、全程真实运行不剪掉等待、不虚构未跑结果。

## 录制前 30 秒环境检查

```bash
dfm-guard version                                # dfm-guard 0.3.0
dfm-guard rules                                  # 13 条已注册内置规则
pytest tests/ -q                                 # 499 passed, 7 skipped (506 collected)
```

---

## 五分钟分镜表

| 时间段 | 镜头主题 | 现场执行命令 / 画面操作 | 旁白核心要点（直奔干货） |
|---|---|---|---|
| **0:00–0:45** | **第一印象：零安装离线可视化工作台** | 浏览器直接双击打开 `docs/demo/workbench.html`（或现场跑 `dfm-guard demo --geometry cases/case1_clearance/extracted.json --out out/wb.html`） | 评委无需装任何软件就能看清效果：左侧板图 SVG 热点点击联动右侧违例明细（实测/阈值/嘉立创依据/修复建议），顶部一键切换「修复前 3 fatal → 修复后 0 fatal」，底部直接给出拼板 TOP-3 与面积参考估算（零 CDN、纯离线单文件）。 |
| **0:45–2:00** | **AI 的制造门禁后端：4 步 MCP 闭环** | 终端运行 `python scripts/agent_demo.py`，并切屏展示 `docs/compatibility/gemini_antigravity.md` | `dfm-guard` 不抢画板 AI 的活，而是给任意画板 Agent 提供确定性制造门禁后端：通过零依赖 stdio MCP Server 自动完成「`dfm_scan` 检出 3 fatal → 事务安全修复 3/3 + 防断网连通性门禁 → 复验 0 fatal → `panelize_solve` 40×30mm 30 片 TOP-3 拼板」。 |
| **2:00–3:20** | **与官方 JLCDFM 互补：三向对账 + 真实开源板分栏真值 + 自定义规则 SDK** | 1. `dfm-guard diff-jlcdfm --geometry cases/case1_clearance/extracted.json --jlcdfm data/sample_jlcdfm_report.json --out out/diff.html` 并打开三栏 HTML<br>2. 展示 `docs/CONFUSION_MATRIX.md` 分栏表<br>3. 展示 `docs/COVERAGE_MATRIX.md` 与 `--rules-dir` 30 行扩展 | 正面回答「为什么不用官方 JLCDFM」：官方数百项规则是下单终判，`dfm-guard` 是可进 CI/MCP 的离线第一道网。三栏对账明确区分「双方共同检出 / 仅官方扩展项 / 仅 dfm-guard 检出」；混淆矩阵严格把 6 块内置基线与 10 块真实开源 LCEDA 板人工复核分栏统计（均 0 FN / 0 FP）；需要厂内专项规则时通过 `--rules-dir` 30 行代码即插即用，不污染 13 条内置内核。 |
| **3:20–4:25** | **高密度真板离线直读 + 拼板降本与工艺包** | 1. `dfm-guard scan --project third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2 --profile jlc_4layer --out out/4l`<br>2. `dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/panel.html` | 无桌面端离线解析 4.7 MB / 294 器件真实 4 层板（~0.6s，0 fatal）；拼板求解器联动板边 DFM 与 `≤100×100mm` 特价框，明确标注面积估算非最终下单到手价。 |
| **4:25–5:00** | **诚实边界与收尾** | 展示 `python scripts/ci.py` 与 `python scripts/doc_consistency_audit.py` 全绿画面 | 坦诚交代边界：仅覆盖 13 条核心几何规则，不替代官方 JLCDFM 阻抗/3D/电镀终审；全量 506 项测试与 5 阶段 CI 门禁全绿，文档数字代码级防漂移。视频简介附 `#嘉立创EDA AI生态热身赛`。 |