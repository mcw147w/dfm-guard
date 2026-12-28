# DFM Guard · Windows x64 便携工作台

**先完整解压，再双击 `Start-DFM-Guard.cmd`。** 请用新目录，保留启动窗口。便携包内含 Python 和 PyYAML，启动时无需安装依赖。浏览器只访问本机随机端口。若没有自动打开，复制启动窗口显示的本机地址。请勿分享该地址。

本包供公开样例体验，不需要账号、模型密钥、EDA 或自己的 PCB。请先核对同名 `.zip.sha256` 文件。包内 `WORKBENCH.json` 记录 Git 提交号、依赖版本和逐文件摘要。提交号不同的结果请分开保存。能启动和生成报告并不代表通过生产审核。

## 第一次试用

1. **投板预检**　连接本地 MCP，扫描样板 01。选中一条提示，核对对象和距离，再做内存修复并复扫。样例原文件保留。
2. **三例对照**　分别查看样板 02 的待人工项和样板 03 的基线结果。记录哪条建议最难理解。
3. **阴阳拼板**　将需求从 30 改成 31 片并重新求解。注意整拼张数与余量的变化。
4. **工艺复核**　点选 P06 查看铜到切割线的要求。改变间距再做严格复核。未提供的条件仍须确认。
5. **保存本次结果**　浏览器下载 JSON 到本机。检查 `source_commit` 和输入摘要。若要反馈，请先审阅文件，只分享同意公开的内容。结束时在启动窗口按 Ctrl+C 关闭服务。

## 哪些是历史记录

“工程副本”页默认展示已有的编辑器截图。“验证记录”和“报价对照”使用历史公开材料。本包不含 C 板源工程和厂商校验器，不能作现场写回证明。模型分数和外部报价均不会随操作更新。试用结果不含正式报价、盲测成绩或 JLCDFM 原始报告。

## 包内许可与来源

- DFM Guard 源码许可见 `LICENSE`，截图所用公开板的许可见 `docs/validation/render/SpecGuard-MIT.txt`。
- [CPython 3.14.11 Windows x64 嵌入式包](https://www.python.org/downloads/release/python-31411/)的许可在 `runtime/LICENSE.txt`。包内 `python314._pth` 指向相对路径，供本地程序和 MCP 子进程加载模块。
- [PyYAML 6.0.5](https://pypi.org/project/PyYAML/6.0.5/) 只取纯 Python 模块与 `src/yaml/LICENSE`，不加载其他 Python 版本的二进制扩展。

## 从仓库制作同类便携包

本节仅供维护者使用。在仓库根目录准备 `deps`，放入上述来源的 `python-3.14.11-embed-amd64.zip` 和 `pyyaml-6.0.5-cp312-cp312-win_amd64.whl`。在已安装 Git 和 Python 3.10+ 的环境执行下列命令。

```powershell
python -B scripts/package_workbench.py --deps deps --out out/portable
```

脚本核对两份依赖的 SHA-256，只从当前 Git 提交取指定文件。它不执行打包后的程序，不覆盖已有同名 ZIP，也不发布到外部。
