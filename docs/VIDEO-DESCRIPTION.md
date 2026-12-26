# DFM Guard｜投板前找出三处风险，再验证阴阳拼板

#嘉立创EDA AI生态热身赛

一块 40 × 30 mm 的小板，焊盘只隔了 0.08 mm。送去打样前，能先找出哪些问题？

[观看或下载 1080p 静音实录](https://raw.githubusercontent.com/mcw147w/dfm-guard/evidence-20261226/docs/demo/dfm-guard-demo.mp4) · [中文字幕 SRT](demo/dfm-guard-demo.zh-CN.srt) · [本分支源码](https://github.com/mcw147w/dfm-guard/tree/evidence-20261226)

这段 3 分 28 秒的连续录屏，展示了工程师和 AI 助手怎样通过 MCP 与命令行做投板前的检查。第一块样板在内存副本中复扫，致命项从 3 降到 0。第二块仍留下钢网开窗风险。第三块用于检查零违例时的行为。

把需求从 30 片改到 31 片，工具会重新计算整拼数量。接着用两组工艺参数演示严格模式，再把六拼、十二拼方案写入公开双层样板的工程副本，现场校验文件格式与 PCB 摘要。

| 进度 | 内容 |
| --- | --- |
| 00:00 | 间距只有 0.08 mm，怎样提前发现 |
| 00:12 | 连接 MCP、列出 14 个工具并扫描第一块板 |
| 00:35 | 在内存副本执行三项调整并复扫 |
| 00:48 | 三块公开样板的修前、修后结果 |
| 01:10 | 阴阳拼板与数量变化 |
| 01:39 | 18 项工艺复核与两次导出拦截 |
| 02:09 | 双层工程写回、官方格式校验和画布核对 |
| 02:54 | 四家历史模型评测与 TRAE 终端记录 |
| 03:12 | 复现步骤与适用范围 |

操作由脚本驱动真实本地工作台，保留命令实际等待时间。原生编辑器图像和模型结果取自已归档的证据，画面中均有标注。没有调用在线模型。这里没有厂商生产批准、六拼正式报价或独立盲测成绩。制板前还要复核钢网光点、器件干涉及装配条件。

公开电源板来自 [SpecGuard-EDA 的 DualLDO 样例](https://github.com/downsslowly/SpecGuard-EDA/tree/29d50728555ffae131528e47f31fc060efbf5d3a/cases/Case1_Industrial_DualLDO_Board)，Copyright (c) 2026 Xuanwei Dong (SpecGuard-EDA Contributors)，[MIT 许可](validation/render/SpecGuard-MIT.txt)。

[运行演示](VIDEO-SCRIPT.md) · [阴阳拼与 18 项复核](PANEL-GUIDE.md) · [编辑器与 CAM](validation/render/README.md) · [模型实测记录](MODEL-TRIALS.md)
