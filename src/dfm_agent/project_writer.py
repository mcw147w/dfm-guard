"""DFM 修复写回工程（copy-first 安全子集落盘）。

## 设计原则与诚实边界

1. **Copy-first（绝不改原工程）**：
   先完整复制源 `.eprj3` 文件夹工程到目标目录，只在副本的 `.epcb2` 上改写记录；
   原工程字节不动，写回失败自动抛错。
2. **纯 LF 换行保护**：
   `.epcb2` 源文件使用 LF (`\\n`) 换行；Windows 下必须显式 `newline="\\n"`，
   否则官方 `lceda-pro format validate` 会报 `CRLF_DETECTED`。
3. **安全子集与封装边界如实披露**：
   `.epcb2` 顶层直接持有独立图元（`LINE` 走线、`VIA` 过孔、独立 `PAD`、`PANELIZE`），
   但器件焊盘图形定义在封装库（`LIB_Footprint`）中。因此：
   - **可直接落盘写回**：
     * `WIDEN_TRACE` / `NARROW_TRACE` -> 更新顶层 `LINE.width`（mm -> mil）
     * `RESIZE_VIA` -> 更新顶层 `VIA.viaDiameter`（mm -> mil）
     * `MOVE_COMPONENT`（目标为顶层 `VIA`）-> 更新 `VIA.centerX / centerY`（mm -> mil）
     * `MOVE_PAD`（目标为顶层独立 `PAD`）-> 更新 `PAD.centerX / centerY`（mm -> mil）
     * `INCREASE_PANEL_SPACING` -> 更新 `PANELIZE.rowSpacing / columnSpacing`（mm -> mil）
   - **不越权篡改封装库（诚实归入 deferred）**：
     * 器件封装内部焊盘的 `MOVE_PAD`、`SHIFT_SILK`、`ADJUST_PASTE` 等，不直接篡改封装定义，
       如实列入 `deferred` 清单，交由工程师按 `fix_plan.json` 在编辑器内确认。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .extractor import _epcb2_candidates
from .models import Fix, FixAction, Track
from .net_classify import width_change_problem
from .panel_project import _split_record

MIL_PER_MM = 1.0 / 0.0254


class ProjectWriteError(RuntimeError):
    pass


@dataclass
class DeferredFix:
    fix: Fix
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "violation_id": self.fix.violation_id,
            "action": self.fix.action.value,
            "target": self.fix.target,
            "reason": self.reason,
        }


@dataclass
class WritebackResult:
    project_path: Path
    epcb2_files: list[Path] = field(default_factory=list)
    written: list[Fix] = field(default_factory=list)
    deferred: list[DeferredFix] = field(default_factory=list)
    target_epcb2: Path | None = None
    orig_epcb2: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": str(self.project_path),
            "written_count": len(self.written),
            "deferred_count": len(self.deferred),
            "written": [f.to_dict() for f in self.written],
            "deferred": [d.to_dict() for d in self.deferred],
        }


def patch_epcb2_fixes(
    epcb2_path: Path,
    fixes: list[Fix],
) -> tuple[list[Fix], list[DeferredFix]]:
    """将可静态落盘的修复动作写入单个 .epcb2 文件（纯 LF 写回）。"""
    actionable: list[Fix] = []
    deferred: list[DeferredFix] = []

    by_target: dict[str, list[Fix]] = {}
    panel_spacing_fixes: list[Fix] = []

    supported_actions = {
        FixAction.WIDEN_TRACE,
        FixAction.NARROW_TRACE,
        FixAction.RESIZE_VIA,
        FixAction.MOVE_COMPONENT,
        FixAction.MOVE_PAD,
        FixAction.SHIFT_SILK,
        FixAction.INCREASE_PANEL_SPACING,
    }

    for f in fixes:
        if f.action == FixAction.MANUAL:
            deferred.append(DeferredFix(f, "需人工确认的修复项"))
            continue
        if f.action not in supported_actions:
            deferred.append(DeferredFix(
                f, f"动作 {f.action.value} 涉及丝印或钢网层，静态落盘暂不直接改写"
            ))
            continue
        actionable.append(f)
        if f.action == FixAction.INCREASE_PANEL_SPACING:
            panel_spacing_fixes.append(f)
        else:
            by_target.setdefault(f.target, []).append(f)

    if not actionable:
        return [], deferred

    text = epcb2_path.read_text(encoding="utf-8", errors="replace")
    lines = text.split("\n")
    out_lines: list[str] = []
    applied_ids: set[int] = set()
    blocked: dict[int, str] = {}
    in_pcb_section = True

    for ln in lines:
        parsed = _split_record(ln)
        if parsed is None:
            out_lines.append(ln)
            continue

        head_str, info = parsed
        head = info["head"]
        body = info["body"]
        if not isinstance(head, dict) or not isinstance(body, dict):
            out_lines.append(ln)
            continue

        rtype = head.get("type")
        if rtype == "DOCHEAD":
            dt = str(body.get("docType") or "").upper()
            in_pcb_section = dt in ("", "PCB")
            out_lines.append(ln)
            continue

        if not in_pcb_section:
            out_lines.append(ln)
            continue

        rid = str(head.get("id") or "")
        changed = False
        new_body = dict(body)

        if rtype == "PANELIZE" and panel_spacing_fixes:
            for pf in panel_spacing_fixes:
                sp_mm = float(pf.params.get("new_spacing", 0.0))
                sp_mil = round(sp_mm * MIL_PER_MM, 3)
                new_body["rowSpacing"] = sp_mil
                new_body["columnSpacing"] = sp_mil
                applied_ids.add(id(pf))
                changed = True

        elif rid and rid in by_target:
            for tf in by_target[rid]:
                if rtype == "LINE" and tf.action in (
                    FixAction.WIDEN_TRACE, FixAction.NARROW_TRACE
                ):
                    value = new_body.get("width")
                    if type(value) not in (float, int):
                        blocked[id(tf)] = "工程记录缺少数值线宽"
                        continue
                    current = Track(id=rid, net=str(new_body.get("netName") or new_body.get("net") or ""),
                                    width=value / MIL_PER_MM, pts=[])
                    # 静态提取保留 4 位小数（mm），允许半个末位单位的换算误差。
                    reason = width_change_problem(current, tf.params,
                                                  narrowing=tf.action == FixAction.NARROW_TRACE,
                                                  tolerance=0.000050001)
                    if reason:
                        blocked[id(tf)] = reason
                        continue
                    updated = round(float(tf.params["new_width"]) * MIL_PER_MM, 4)
                    if updated <= 0 or updated == value:
                        blocked[id(tf)] = "目标线宽在工程精度下无有效变化"
                        continue
                    new_body["width"] = updated
                    applied_ids.add(id(tf))
                    changed = True

                elif rtype == "VIA" and tf.action == FixAction.RESIZE_VIA:
                    if "new_pad" in tf.params:
                        new_dia = round(float(tf.params["new_pad"]) * MIL_PER_MM, 4)
                        if "viaDiameter" in new_body or "diameter" not in new_body:
                            new_body["viaDiameter"] = new_dia
                        else:
                            new_body["diameter"] = new_dia
                        applied_ids.add(id(tf))
                        changed = True

                elif rtype == "VIA" and tf.action == FixAction.MOVE_COMPONENT:
                    dx_mil = float(tf.params.get("dx", 0.0)) * MIL_PER_MM
                    dy_mil = float(tf.params.get("dy", 0.0)) * MIL_PER_MM
                    kx = "centerX" if "centerX" in new_body else ("x" if "x" in new_body else None)
                    ky = "centerY" if "centerY" in new_body else ("y" if "y" in new_body else None)
                    if kx and ky:
                        new_body[kx] = round(float(new_body[kx]) + dx_mil, 4)
                        new_body[ky] = round(float(new_body[ky]) + dy_mil, 4)
                        applied_ids.add(id(tf))
                        changed = True

                elif rtype == "PAD" and tf.action == FixAction.MOVE_PAD:
                    dx_mil = float(tf.params.get("dx", 0.0)) * MIL_PER_MM
                    dy_mil = float(tf.params.get("dy", 0.0)) * MIL_PER_MM
                    if "centerX" in new_body and "centerY" in new_body:
                        new_body["centerX"] = round(float(new_body["centerX"]) + dx_mil, 4)
                        new_body["centerY"] = round(float(new_body["centerY"]) + dy_mil, 4)
                        applied_ids.add(id(tf))
                        changed = True

                elif rtype in ("STRING", "TEXT", "ATTR") and tf.action == FixAction.SHIFT_SILK:
                    dx_mil = float(tf.params.get("dx", 0.0)) * MIL_PER_MM
                    dy_mil = float(tf.params.get("dy", 0.0)) * MIL_PER_MM
                    kx = "x" if "x" in new_body else ("centerX" if "centerX" in new_body else None)
                    ky = "y" if "y" in new_body else ("centerY" if "centerY" in new_body else None)
                    if kx and ky:
                        new_body[kx] = round(float(new_body[kx]) + dx_mil, 4)
                        new_body[ky] = round(float(new_body[ky]) + dy_mil, 4)
                        applied_ids.add(id(tf))
                        changed = True

        if changed:
            new_line = head_str + "||" + json.dumps(
                new_body, ensure_ascii=False, separators=(",", ":")
            ) + "|"
            out_lines.append(new_line)
        else:
            out_lines.append(ln)

    if applied_ids:
        with epcb2_path.open("w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out_lines))

    written: list[Fix] = []
    for f in actionable:
        if id(f) in applied_ids:
            written.append(f)
        elif id(f) in blocked:
            deferred.append(DeferredFix(f, blocked[id(f)]))
        else:
            reason = (
                "目标属于器件封装内部焊盘（定义在 LIB_Footprint 中），"
                "静态写回不越权改动封装库，请按 fix_plan.json 在编辑器内微调"
                if f.action == FixAction.MOVE_PAD
                else f"在顶层 .epcb2 记录中未定位到 ID={f.target!r}"
            )
            deferred.append(DeferredFix(f, reason))

    return written, deferred


def write_fixes_to_project(
    source_project: str | Path,
    out_dir: str | Path,
    fixes: list[Fix],
    overwrite: bool = False,
    *,
    source_epcb2: Path | None = None,
) -> WritebackResult:
    """复制源工程，只在实际扫描的子板副本中应用修复。多板时不能仅凭图元 ID 猜测目标。"""
    src = Path(source_project)
    if not src.exists():
        raise ProjectWriteError(f"源工程不存在: {src}")
    if src.is_file() and src.suffix.lower() not in (".epcb2", ".eprj3"):
        raise ProjectWriteError(f"源工程需要 .eprj3、.epcb2 或工程目录: {src}")

    src_root = src.parent if src.is_file() else src
    # 显式指定 pcb/ 下的子板时仍复制完整工程，保留工程入口和元数据。
    if src.is_file() and src.suffix.lower() == ".epcb2" and src_root.name.lower() == "pcb":
        if any(src_root.parent.glob("*.eprj3")):
            src_root = src_root.parent
    out = Path(out_dir)
    root, dest = src_root.resolve(), out.resolve()
    if root.is_relative_to(dest) or dest.is_relative_to(root):
        raise ProjectWriteError("输出目录与源工程目录不能重叠")

    # 在复制或覆盖已有输出前确认目标。快照和编辑器提取结果可能不含磁盘子板路径。
    candidates = _epcb2_candidates(src)
    if not candidates:
        raise ProjectWriteError(f"源工程中未找到 .epcb2 文件: {src}")
    if source_epcb2 is None:
        if len(candidates) != 1:
            raise ProjectWriteError("多板工程无法确定写回目标，请明确指定要修复的 .epcb2 文件")
        orig_target = candidates[0]
    else:
        selected = source_epcb2.resolve()
        orig_target = next((p for p in candidates if p.resolve() == selected), None)
        if orig_target is None:
            raise ProjectWriteError(f"扫描子板与指定源工程不匹配: {source_epcb2}")
    target_epcb = out / orig_target.relative_to(src_root)

    if out.exists():
        if not overwrite:
            raise ProjectWriteError(f"输出工程目录已存在: {out}（传 overwrite=True 允许覆盖）")
        shutil.rmtree(out)

    shutil.copytree(src_root, out)

    epcb2s = sorted(out.rglob("*.epcb2"))
    if not target_epcb.is_file():
        raise ProjectWriteError(f"工程副本中未找到目标子板: {target_epcb}")

    all_written, final_deferred = patch_epcb2_fixes(target_epcb, list(fixes))
    ordered_epcb2s = [target_epcb] + [e for e in epcb2s if e != target_epcb]

    if src.is_file() and src.suffix.lower() == ".eprj3":
        proj_entry = out / src.name
    else:
        proj_entry = next(out.glob("*.eprj3"), out)
    return WritebackResult(
        project_path=proj_entry,
        epcb2_files=ordered_epcb2s,
        written=all_written,
        deferred=final_deferred,
        target_epcb2=target_epcb,
        orig_epcb2=orig_target,
    )
