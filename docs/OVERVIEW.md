# DFM Guard 评审导览

更新于 2026-12-28 · 工具生态赛道 · [源码首页](../README.md) · [许可证 MITNC-1.0](../LICENSE) · [提交清单](SUBMIT.md)

## 从一块真实开源板开始

[工业 I/O 板 A 的回执](P2-REAL-BOARDS-E2E.md)记录了每次改动。扫描发现两处致命风险，工具只收窄了其中一条走线。另一条需要工程师重新布线。再看 B 板，六处致命风险都没有自动修改。评审时可以对照两份记录，检查程序何时停止写入。

## 三条复现路径

| 路径 | 输入与操作 | 看什么 |
| --- | --- | --- |
| [离线体验](OFFLINE-TRIAL.md) | Windows 预发布试用包，运行三个合成案例 | 依次得到 3、3、0 条初始结果。第二例修后仍保留风险 |
| [工艺复核](PANEL-GUIDE.md) | 主分支源码，输入 30 和 31 片，再加入冲突条件 | 比较整拼数、余量和严格模式拒绝导出的原因 |
| [AI 辅助](MODEL-TRIALS.md) | 对照三组公开题面和历史结果 | 模型有时能报对总数却虚构明细。表格保留了失败项 |

[编辑器画布、2D 预览和 CAM](validation/render/README.md)可直接查看。格式校验、编辑器显示和制造复检分别记录。几何对齐尚不足以确认可共用钢网。

## 检查范围与价格边界

[走线与拼板复核记录](validation/field-notes.md)列出两处焊盘的不同处理方法，另附三款板混拼反而贵 19.52 元的参数预估。可以在离线环境用同一组输入复算。

[首次使用任务单](validation/first-run.md)提供独立操作和匿名反馈表，使用公开样例即可。


- [四个公开工程案例](P2-REAL-BOARDS-E2E.md)曾参与开发，不计入独立真板盲测。
- [制造复检与报价任务单](validation/README.md)列出修后对象对照、飞针全测与交付片数等条件。没有正式报价前不声称已节省具体金额。
- 原生阴阳拼与 18 项复核需使用主分支。历史 [v0.8.0-rc.1](https://github.com/mcw147w/dfm-guard/releases/tag/v0.8.0-rc.1) 及其离线包不含这些后续功能。
- [当前 CI 记录](https://github.com/mcw147w/dfm-guard/actions/workflows/ci.yml?query=branch%3Amain)按提交查看。第三方许可、立项时间和参赛资格按主办方书面答复确认。

---

[早期立项记录归档](https://github.com/mcw147w/dfm-guard/blob/a53c359/docs/OVERVIEW.md)中的版本、许可和待办仅代表历史记录。
