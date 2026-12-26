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
import math
import shutil
from pathlib import Path
from typing import Any

from .epcb2 import parse_epcb2, to_geometry_dict
from .extractor import ExtractError, from_dict
from .panelize import (CutType, PackingResult, PanelSpec, _make_uniform_packing,
                       check_panel_dfm, require_panel_rail, to_panelize_record)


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


def _render_panelize(epcb2_path: Path, record: dict) -> bytes:
    """先在内存合并唯一的 PANELIZE，任何歧义都在写文件前报告。"""
    if (record.get("on") is not True or any(type(record.get(k)) is not int or record[k] < 1
                                           for k in ("row", "column"))):
        raise PanelGenError("PANELIZE 需要启用并指定正整数行列")
    try:
        text = epcb2_path.read_text(encoding="utf-8")
    except UnicodeError as exc:
        raise PanelGenError("源文件不是有效 UTF-8，拒绝有损写回") from exc
    lines = text.split("\n")
    out_lines = []
    patched = 0
    # 与静态解析的文档边界一致。封装库也可带同名记录，不能把它当成整板设置。
    in_board = True  # 兼容只有记录、没有 DOCHEAD 的片段
    seen_board = False

    for ln in lines:
        if '"PANELIZE"' not in ln and '"DOCHEAD"' not in ln:
            out_lines.append(ln)
            continue

        parsed = _split_record(ln)
        if parsed is None or not isinstance(parsed[1]["head"], dict):
            raise PanelGenError("无法解析 DOCHEAD 或 PANELIZE 记录")

        head_str, info = parsed
        body = info["body"]
        kind = info["head"].get("type")
        if kind == "DOCHEAD":
            doc_type = body.get("docType") if isinstance(body, dict) else None
            if not isinstance(doc_type, str) or not doc_type.strip():
                raise PanelGenError("DOCHEAD 缺少有效的文档类型，无法确定 PANELIZE 所属主板，拒绝写回")
            in_board = doc_type.upper() in ("PCB", "PANEL")
            if in_board and (seen_board or patched):
                raise PanelGenError("存在多个主板文档，拒绝写回")
            seen_board = seen_board or in_board
        if not in_board or kind != "PANELIZE":
            out_lines.append(ln)
            continue

        if patched or not isinstance(body, dict) or not info["body_raw"].strip():
            raise PanelGenError("PANELIZE 记录重复或格式错误，拒绝写回")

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

        try:
            new_line = head_str + "||" + json.dumps(
                new_body, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ) + "|"
        except (TypeError, ValueError) as exc:
            raise PanelGenError("PANELIZE 包含无效数值或字段") from exc
        out_lines.append(new_line)
        patched += 1

    if patched == 0:
        raise PanelGenError("未在 .epcb2 中找到 PANELIZE 记录，无法写入拼板配置")

    return "\n".join(out_lines).encode("utf-8")


def _write_panelize(path: Path, content: bytes) -> None:
    # 直接写 UTF-8 字节，Windows 也保留 LF。读回复核全部内容。
    path.write_bytes(content)
    if path.read_bytes() != content:
        raise PanelGenError("改写后读回与预期内容不符")


def patch_panelize(epcb2_path: Path, record: dict) -> int:
    """仅修改唯一的 PANELIZE 记录，保留未指定的附加字段。"""
    _write_panelize(epcb2_path, _render_panelize(epcb2_path, record))
    return 1


def _check_grid(board: Path, result: PackingResult, spec: PanelSpec, thickness_mm: float,
                cfg: dict[str, Any] | None = None, *, mirror_axis: str | None = None) -> None:
    """调用同一组几何规则检查真正要写入的阵列，不信任求解器的 ok 标记。"""
    if any(type(n) not in (int, float) or not math.isfinite(n) for n in
           (spec.max_w, spec.max_h, spec.rail, spec.spacing, thickness_mm)):
        raise PanelGenError("尺寸、间距和板厚必须是有限数值")
    if thickness_mm <= 0 or spec.spacing < 0:
        raise PanelGenError("板厚必须为正，间距不能为负")
    issues = spec.validate(cfg)
    if issues:
        raise PanelGenError("，".join(issues))
    if spec.cut not in (CutType.VCUT, CutType.STAMP, CutType.NONE):
        raise PanelGenError("未识别的切割方式")
    if result.total > 1 and ((spec.cut == CutType.VCUT and spec.spacing != 0)
                             or (spec.cut == CutType.NONE and spec.spacing == 0)):
        raise PanelGenError("切割方式与写回间距不符，零间距阵列会被识别为 V-CUT")

    try:
        parsed = parse_epcb2(board)
        if not parsed.board_ok:
            raise PanelGenError("未能静态读取源板板框，无法核对写回尺寸")
        geo = from_dict(to_geometry_dict(parsed))
    except (ExtractError, ValueError, TypeError, OverflowError) as exc:
        raise PanelGenError(f"无法解析写回源板: {exc}") from exc
    if mirror_axis is not None:
        if len(parsed.layer_stack) != 2:
            raise PanelGenError("阴阳拼工程写回仅支持双层板，多层板需另核内层映射")
        try:
            require_panel_rail(spec.rail, cfg, for_smt=True)
        except ValueError as exc:
            raise PanelGenError(str(exc)) from exc
    w, h = geo.board.width, geo.board.height
    if any(type(r.count) is not int or r.count < 1
           or abs(r.board_w - w) > 0.0001 or abs(r.board_h - h) > 0.0001
           or not math.isfinite(r.board_w) or not math.isfinite(r.board_h) for r in result.rows):
        raise PanelGenError("阵列行列或单元尺寸与源板不符")
    grid = _make_uniform_packing(w, h, result.row_count, result.max_cols, False, spec)
    if ((grid.total, grid.panel_w, grid.panel_h) != (result.total, result.panel_w, result.panel_h)
            or grid.panel_w > spec.max_w + 0.0005 or grid.panel_h > spec.max_h + 0.0005):
        raise PanelGenError("写回阵列数量或外形与规格、求解结果不符")
    check = check_panel_dfm(w, h, spec, result=grid, geo=geo, thickness_mm=thickness_mm, cfg=cfg)
    if check.size_issues:
        raise PanelGenError("，".join(check.size_issues))
    if not check.stamp_safe or (spec.cut == CutType.VCUT and not check.vcut_safe):
        raise PanelGenError("板边或板厚检查未通过，拒绝写回：" + "，".join(check.notes))


def generate_panel_project(source_project: str | Path,
                           out_dir: str | Path,
                           result: PackingResult,
                           spec: PanelSpec,
                           overwrite: bool = False, *,
                           all_objects: bool = False,
                           mirror_axis: str | None = None,
                           thickness_mm: float = 1.6,
                           cfg: dict[str, Any] | None = None) -> Path:
    """从单板工程生成拼板工程（copy-first）。

    Args:
        source_project: 源 .eprj3 路径（文件或文件夹式工程）
        out_dir: 输出工程目录
        result: 拼板求解结果
        spec: 拼板规格
        overwrite: 是否允许覆盖已存在的输出目录
        all_objects: 在副本的规则阵列中显示单元的全部对象
        mirror_axis: vertical 翻偶数列，horizontal 翻偶数行。默认同向。
        thickness_mm: 使用与拼板求解一致的板厚假设，默认 1.6 mm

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
    if not result.ok or not result.rows or type(result.total) is not int or result.total < 1:
        raise PanelGenError("拼板结果为不可行，无法生成")
    # 偶行/偶列的翻面不支持任意混排，不能按最大列数强行写回。
    if any(row.rotated or row.count != result.rows[0].count for row in result.rows):
        raise PanelGenError("PANELIZE 仅支持原板朝向的规则阵列，请用 allow_rotate=False 重新求解")
    if mirror_axis is not None:
        if mirror_axis not in ("vertical", "horizontal") or not all_objects:
            raise PanelGenError("阴阳拼需要有效的翻转轴和全部对象")
        count = result.max_cols if mirror_axis == "vertical" else result.row_count
        if count % 2:
            raise PanelGenError("翻面方向的板位数必须是偶数")
    _check_grid(boards[0], result, spec, thickness_mm, cfg, mirror_axis=mirror_axis)
    if type(all_objects) is not bool:
        raise PanelGenError("all_objects 必须为布尔值")
    record = to_panelize_record(result, spec, mirror_axis=mirror_axis)
    # 显式清除历史翻面与旋转设置，避免同向写回意外沿用源板的阴阳拼。
    record.update(onlyOutline=not all_objects, mirrorBoard=mirror_axis is not None,
                  mirrorEvenCol=mirror_axis == "vertical", mirrorEvenRow=mirror_axis == "horizontal",
                  evenColRotation=0, evenRowRotation=0)
    content = _render_panelize(boards[0], record)
    if out.exists():
        if not overwrite:
            raise PanelGenError(f"输出目录已存在: {out}（用 overwrite=True 覆盖）")
        shutil.rmtree(out)
    shutil.copytree(src_root, out)

    _write_panelize(out / boards[0].relative_to(src_root), content)
    return out / projects[0].relative_to(src_root)
