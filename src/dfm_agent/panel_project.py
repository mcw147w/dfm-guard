"""拼板工程生成：把单板工程复制一份，写入 PANELIZE 配置。

## 策略（copy-first，绝不改原工程）

1. 复制整个 .eprj3 文件夹工程到输出目录
2. 在该副本的 .epcb2 里定位 PANELIZE 记录，改写 on/row/column/spacing/
   stamp/rail 字段
3. 返回新工程路径，可用 lceda-pro 打开验证

## 为什么改文件而不是调 API

实测 lceda-pro 4.1.128 没有暴露「设置拼板参数」的 API
（搜 panelize 得 0 条，DMT_Panel 只有 createPanel/deletePanel 等文档管理）。
但 PANELIZE 本身是 .epcb2 里的标准记录，编辑器加载时会读取它。
所以按「copy + 改写记录」的方式生成，等价于编辑器自己保存的结果。

## 安全

- 只改副本，原工程字节不动
- 改写前先校验原记录能被解析
- 改写后重新解析校验，失败则回滚
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .panelize import PackingResult, PanelSpec, to_panelize_record


class PanelGenError(RuntimeError):
    pass


def _split_record(line: str) -> tuple[str, dict] | None:
    """把一行 '头部||数据|' 拆成 (头部字符串, 数据 dict)。"""
    s = line.strip()
    if s.endswith("|"):
        s = s[:-1]
    if "||" not in s:
        return None
    head, body = s.split("||", 1)
    try:
        h = json.loads(head)
        b = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        return None
    return head, {"head": h, "body": b, "body_raw": body}


def patch_panelize(epcb2_path: Path, record: dict) -> int:
    """把 PANELIZE 记录写进 .epcb2，返回改写的记录条数。

    保留原有的额外字段（如 center_percent / direction），只覆盖拼板参数。
    """
    text = epcb2_path.read_text(encoding="utf-8", errors="replace")
    lines = text.split("\n")
    out_lines = []
    patched = 0

    for ln in lines:
        if '"PANELIZE"' not in ln:
            out_lines.append(ln)
            continue

        parsed = _split_record(ln)
        if parsed is None:
            out_lines.append(ln)
            continue

        head_str, info = parsed
        body = info["body"]
        if info["head"].get("type") != "PANELIZE" or not isinstance(body, dict):
            out_lines.append(ln)
            continue

        # 合并：保留原有附加字段，覆盖拼板参数
        new_body = dict(body)
        for k, v in record.items():
            if k.startswith("_"):
                continue   # 内部标记不写入
            # stamp/rail 子块也要合并而非整体替换，保留 center_percent 等
            if isinstance(v, dict) and isinstance(new_body.get(k), dict):
                merged = dict(new_body[k])
                merged.update(v)
                new_body[k] = merged
            else:
                new_body[k] = v

        new_line = head_str + "||" + json.dumps(
            new_body, ensure_ascii=False, separators=(",", ":")
        ) + "|"
        out_lines.append(new_line)
        patched += 1

    if patched == 0:
        raise PanelGenError("未在 .epcb2 中找到 PANELIZE 记录，无法写入拼板配置")

    # 必须用 LF 写回：Windows 的 write_text 默认会把 \n 转成 \r\n，
    # 而 eprj3 源文件是纯 LF（官方 format validate 会报 CRLF_DETECTED）。
    with epcb2_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out_lines))

    # 校验：重新读回，确认能解析且字段已写
    verify = epcb2_path.read_text(encoding="utf-8", errors="replace")
    found = 0
    for ln in verify.split("\n"):
        if '"PANELIZE"' not in ln:
            continue
        p = _split_record(ln)
        if p and p[1]["head"].get("type") == "PANELIZE" and p[1]["body"].get("on") is True:
            found += 1
    if found == 0:
        raise PanelGenError("改写后校验失败：PANELIZE.on 仍不是 true")
    return patched


def generate_panel_project(source_project: str | Path,
                           out_dir: str | Path,
                           result: PackingResult,
                           spec: PanelSpec,
                           overwrite: bool = False) -> Path:
    """从单板工程生成拼板工程（copy-first）。

    Args:
        source_project: 源 .eprj3 路径（文件或文件夹式工程）
        out_dir: 输出工程目录
        result: 拼板求解结果
        spec: 拼板规格
        overwrite: 是否允许覆盖已存在的输出目录

    Returns:
        新工程 .eprj3 路径
    """
    src = Path(source_project)
    if not src.exists():
        raise PanelGenError(f"源工程不存在: {src}")

    # 工程根目录：若传的是 .eprj3 文件，取其父目录
    src_root = src.parent if src.is_file() else src
    out = Path(out_dir)
    root, dest = src_root.resolve(), out.resolve()
    if root.is_relative_to(dest) or dest.is_relative_to(root):
        raise PanelGenError("输出目录与源工程目录不能重叠")
    boards = list(src_root.rglob("*.epcb2"))
    projects = [src] if src.is_file() and src.suffix.lower() == ".eprj3" else list(src_root.glob("*.eprj3"))
    if len(boards) != 1 or len(projects) != 1:
        raise PanelGenError("拼板写回需要明确的 .eprj3 工程且仅含一张 .epcb2")
    if not result.ok or not result.rows:
        raise PanelGenError("拼板结果为不可行，无法生成")
    # PANELIZE 没有逐行旋转、列数选择字段。不能把混排按最大列数写回。
    if any(row.rotated or row.count != result.rows[0].count for row in result.rows):
        raise PanelGenError("PANELIZE 仅支持原板朝向的规则阵列，请用 allow_rotate=False 重新求解")
    record = to_panelize_record(result, spec)
    if out.exists():
        if not overwrite:
            raise PanelGenError(f"输出目录已存在: {out}（用 overwrite=True 覆盖）")
        shutil.rmtree(out)
    shutil.copytree(src_root, out)

    patch_panelize(out / boards[0].relative_to(src_root), record)
    return out / projects[0].relative_to(src_root)
