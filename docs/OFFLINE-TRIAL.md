# DFM Guard 离线试用

适合想在下单前核对板级问题和拼板面积的工程师。全程只看自制数据，无需提供工程、打开 EDA 或访问网络。报告用于预检，正式投板仍需工程复核。

## Windows x64 离线安装与试用（约 15 分钟）

[下载 rev2 ZIP](https://github.com/mcw147w/dfm-guard/releases/download/v0.8.0-rc.1/DFM-Guard-0.8.0-rc1-Win64-Offline-Trial-rev2.zip) · [下载 ZIP 校验值](https://github.com/mcw147w/dfm-guard/releases/download/v0.8.0-rc.1/DFM-Guard-0.8.0-rc1-Win64-Offline-Trial-rev2.zip.sha256) · [预发布与许可说明](https://github.com/mcw147w/dfm-guard/releases/tag/v0.8.0-rc.1)

1. 准备 Windows x64 和 64 位 CPython 3.12（含 venv 和 pip）。ZIP 中包括原版 DFM Guard 0.8.0 和 PyYAML 6.0.4 安装包。
2. 在下载目录打开 PowerShell，执行以下校验。若结果不符，请停止使用该文件。

   ```powershell
   (Get-FileHash -Algorithm SHA256 -LiteralPath .\DFM-Guard-0.8.0-rc1-Win64-Offline-Trial-rev2.zip).Hash
   ```

   ZIP 的 SHA-256 为 `0b40622fa717b48832cee8c7f32afaf416f3250b2f52046b822003308e2f96c1`，忽略字母大小写。该附加试用包单独提供校验值，原三件发行文件的清单保持不变。
3. 解压到新目录，先读 `START-HERE.md` 和 `LICENSE`，按 `15分钟试用任务单.md` 核对两个安装包、创建独立环境，再运行三个合成案例和一次错误输入。修复预演只处理内存中的案例数据。
4. 受邀试用者可在 `反馈回收表.md` 记录实际耗时、错误和未完成的步骤。通过约定的私密渠道回传获准的内容。请勿在公开 Issue 中粘贴日志、截图、个人路径或工程文件。

## 从源码开始（约 5 分钟）

在包含该脚本的仓库根目录使用已有的 Python 3.10+ 和 PyYAML 6+。选择一个尚不存在的输出目录。

```sh
python -B scripts/offline_demo.py --out out/try-01
```

打开输出目录的 **index.html**。该页自带图表，可单独离线阅读。成功运行还会生成 receipt.json，包含同次输出文件的 SHA-256。只有部分文件或命令非零退出时，请保留原目录，排查后另选新目录。

- **第 1 分钟**　看案例 A，比较 cases/A 中的 before.json 和 after.json。副本只允许改变 SIG1 的线宽。原文件前后摘要见 cases/summary.json。
- **第 2 分钟**　看案例 B。在 64 个过孔中寻找 V3_3 和 V3_4。负间距表示铜环重叠。工具保留致命项并给出人工步骤，不应生成 B/copy。
- **第 3 分钟**　看案例 C。单板 40×30 mm，3 行 2 列，工艺边各 5 mm，整拼应为 90×100 mm。夹持检查用整拼外形，切割线退让用单板坐标。读回来自合成文件，官方格式和宿主显示仍需独立检查。
- **第 4 分钟**　对照三组板材面积。核对每组两种方案的行数 × 列数 × 张数都等于需求片数。相同面积差不保证实际订单等额降价。
- **第 5 分钟**　检查 trial/protocol.json、题面和 receipt.json。本地自检调用同进程的 MCP 处理器，不会调用模型。使用的是公开开发题。

找不到 yaml 时先确认所用解释器和现有依赖。找不到脚本时检查是否处在源码根目录。普通 wheel 的独立体验入口为 `dfm-guard run case1_clearance --apply --out demo-result`，仅在已经安装的环境使用。这个入口对快照进行内存预演，输出 report.html，不包含源码演示脚本。

## 复核报价

pricing/estimates.json 只估算板材费用。单价来自仓库内置参数。板厚假设 1.6 mm，零间距 V-CUT，四边各 5 mm。每种方案按面积先算总价，再四舍五入到分。暂不含工程费、税费、物流、实际阶梯价和特价框折扣，也未代替铜距检查。

有授权的真实报价后，将 `pricing/quotes.landed.template.json` 另存为 `quotes.json`。也可用 `python -B scripts/compare_quotes.py --prepare out/pricing` 在新目录生成模板。每组填两张独立凭据。两边应有相同板版次、报价方、日期、尺寸、片数、层数、板厚、加工工艺、配送和计税口径。日期用 YYYY-MM-DD。工艺写明材料、铜厚、表面处理和阻焊。分板方式单独填 `cut`。金额均为人民币整数分，合计制作费、运费、税额、其他费用和钢网费。含税价中已计入的税不要重复添加。evidence 填相对路径 path 和原始字节 sha256，凭据留在本机。

```sh
python -B scripts/compare_quotes.py --quotes out/try-01/pricing/quotes.json
```

旧模板 `quotes.template.json` 仍可用于历史小计。新模板需填写 `test_mode`（full 或 sampling），两笔测试方式不同会拒绝比较。单板 single 为 1×1、无边，张数等于需求。vcut 零间距，stamp 另填正数 `spacing_mm`，两种拼板四边各 5 mm。保留 `qty` 或使用 `requested_qty`，交付数量 `delivered_qty` 须与张数乘拼数一致。

除制作费外的未知费用逐项填 `null`，确认为零才填 0。只有同量交付、报价条件明确、费用齐全、工艺附加费已确认（`surcharges_verified`）且每笔都有独立带摘要的 PDF、PNG 或 JPEG 凭据，整组才标为 `verified_landed_quote`。工具只检查字段、文件头与哈希，凭据内容仍须人工审核。

例如需求 100 片，单板交 100 片，六拼交 20 张即 120 片。此时 `same_delivery_qty` 为 false，`known_delta_fen` 只记录两笔小计的差，整组不输出等量价差 `delta_fen` 或节省比例 `delta_pct`。可分别查看按需求和实际交付折算的单价。

三板混拼在 pairs 中放入对象，设 `mode=multi_bundle`，`singles` 为独立单板订单数组，`members` 为每套各一片的版次名称数组，`merged` 为整拼订单。每种单板需求均为套数，整拼需求为套数乘版次数，张数为交付套数，宽高填含边外形，行列均为 1。应填写实际报价工艺，分板建议不能替代工艺确认。案例 C 参数抄录可用 `python scripts/compare_quotes.py --observations quote-observations.json` 只读核算。

正差额表示第二种方案较低。负差额原样保留。工具检查字段、数量、费用和文件指纹。原始凭据真实来源、与录入字段是否相符及优惠适用范围仍靠独立核验。敏感凭据只留在授权的本地目录。

## 复核有工具与无工具的差别

每个厂商、准确模型版本和宿主准备一个独立目录。保留 trial 的题面和协议，另存 trial.template.json 为 trial.json。只向答题者给出同一份提示、预设、输出 Schema 和本题几何。隔离上下文，固定采样参数，先记录预算，经授权后才实际调用。两组各答三题，控制组禁用工具，实验组只开放 dfm_scan。公开题可检查流程，不能作为独立盲题。

- 在 trial.json 填 vendor、model、host 的版本标识和预算 budget_micro_cny。每次运行按 task、mode 绑定一份独立 log，使用相对路径和 SHA-256。
- 每份日志存为 JSON，复制协议字段 protocol_sha256、vendor、model、host、task、mode。另填带时区的 time、耗时 elapsed_ms、费用 fee_micro_cny（1 元等于 1,000,000 微元）、status、tool_status、response、failure。
- status 取 ok、timeout 或 error。tool_status 取 unused、ok 或 error。成功时 response 引用原样保存的模型回答文件，含 path 和 sha256，failure 为 null。调用失败时 response 为 null 并填写 failure。日志和回答路径均相对 trial.json 所在目录。费用为零也要记，费用未知时不要按零填。
- 三个计数与修复后总数均须为非负整数。原始规则 ID 去重、顺序不限。四个计数和完整规则集合都匹配才计正确。超时、调用失败、答案无效和答错均留在分母中。增益为实验组正确率减控制组正确率的百分点差，按工具可用性分组，同时列出实际工具成功次数。超预算会单列。日志来源和未使用其他工具仍需人工核验。

```sh
python -B scripts/model_trial.py --score out/try-01/trial/trial.json
```

### 配对运行器

```sh
python -B scripts/model_trial.py --prepare out/questions
python -B scripts/run_model_trial.py --prepared out/questions
python -B scripts/run_model_trial.py --prepared out/questions --mock --out out/mock
python -B scripts/model_trial.py --score out/mock/trial.json
```

默认只核对协议。mock 的无工具答案是固定基线，有工具组使用隔离快照的本地 MCP 摘要，二者均不调用模型。只使用同一评分器版本准备的 Q1–Q3 公开开发题。每家模型单独使用全新输出目录，保留两组各三次请求、回执、回答以及耗时。日志不含授权头。mock 不能充当模型实测，公开题不能充当独立盲测。

真实调用须提前确认提供方、可传数据与预算，遵守 MITNC-1.0。仅在已授权时使用 `--live`，指定 `--vendor`、`--model`、`--base-url`（含 API 版本的 HTTPS 根地址）、`--out` 和 `--max-budget-cny`。密钥只从 DFM_TRIAL_API_KEY 或 `--api-key-env` 指定的环境变量读取。只发送固定题面、工具定义与该题摘要。拒绝任意文件、附加输出和重定向。

每次请求含工具回传后续请求，都以服务端保证的计费输入上限 `--context-limit`、输出上限 `--max-tokens` 和两个单价上界 `--input-micro-per-token`、`--output-micro-per-token` 预留最坏费用。按实际 token 数乘录入单价向上取整到微元。余额不足、超上限或用量不明时停止后续请求。未知费用保留 null。供应商必须支持对应上限且无额外费用，应配置供应商侧硬限额。客户端不能保证未声明费率、超约定计费或多进程共享账户的总账单。

## 反馈与复验

按[体验反馈表](../.github/ISSUE_TEMPLATE/trial_experience.yml)先在本地记录最短复现步骤。不要上传私有板、密钥或未脱敏日志。维护者记录来源、首次复现版本、失败断言、修复差异、独立复验结果及日期。作者自测、合成故障与外部反馈分开统计。对照展示和取证方法见[演示与对比说明](DEMO-REVIEW.md)。
