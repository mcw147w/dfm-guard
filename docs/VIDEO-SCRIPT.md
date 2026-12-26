# DFM Guard 0.8.0 分支实录与复现

`#嘉立创EDA AI生态热身赛`

[观看实录及章节](VIDEO-DESCRIPTION.md) · [中文字幕](demo/dfm-guard-demo.zh-CN.srt) · [11 次操作回执](validation/demo-receipt.json)

视频为 1920 × 1080、30 fps 的连续本地操作实录，3 分 28 秒，9 个章节，35 条中文字幕，无音轨。录制程序驱动浏览器真实点击与输入，保留后端执行和等待时间。工具列举与只读扫描经 stdio MCP 完成，复扫、拼板和工程写回通过命令行执行。编辑器原图与模型结果取自已标注的存档。

## 启动

```bash
git clone --branch evidence-20261226 https://github.com/mcw147w/dfm-guard.git
cd dfm-guard
python -m pip install -e .
python scripts/screen_demo/client.py
```

本地服务绑定 `127.0.0.1` 的随机端口，只展示公开案例。用 Ctrl+C 结束，临时生成目录随之清理。也可用 `--no-browser` 手动打开终端打印的地址。无需模型或账号。

若要操作工程写回按钮，先按[原图说明](validation/render/README.md)准备双层公开电源板和官方 `lceda-pro`，再运行下列命令。未提供指定样例时仍可查看归档图片。无需导入个人 PCB。

```bash
python scripts/screen_demo/client.py --c-project <DualLDO样例目录>
```

## 操作顺序

1. 点击连接，核实 `tools/list` 返回 14 个工具。扫描第一个样例，点击风险项核对数值和板上位置，再执行内存复扫。
2. 切到三例对照，执行第二和第三例。第一例致命数从 3 降至 0，第二例剩 1 项开窗复核，第三例未检出。
3. 求解 30 片阴阳拼，再输入 31。旧结果立即失效，重新求解由 5 张变成 6 张。
4. 工艺复核先输入 0.39 和 5，再改成 0.40 和 5.01。第一次 P06、P15 冲突。第二次仍有 9 项待核。两次严格模式都应停止导出。
5. 在 100 mm 和 130 mm 上限下分别生成新的工程副本。比较 PCB 哈希、官方格式校验和原生画布，核对 2D 存档。
6. 查看四家量化模型的[历史逐题记录](MODEL-TRIALS.md)。TRAE 单列为终端转录。实录没有调用在线模型。

## 测试边界

**977 collected**。Windows 常规环境实测 **975 passed, 2 skipped**。补齐 Shapely 与两份外部混拼样板后，使用官方校验器全量运行，977 项全部通过。 实录只对应本分支源码。正式制造报价、厂商复检和独立新板盲测尚无本次签收证据。
