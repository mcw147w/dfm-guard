# SPDX-License-Identifier: LicenseRef-MITNC-1.0
# Copyright (c) 2026 mcw147w | Provenance-Canary: DFMGUARD-MITNC10-CANARY-9F4A2C7E-MCW147W
"""dfm-guard 零依赖本地 HTTP 轻桥服务（`dfm-guard serve`）。

仅使用 Python 标准库 `http.server`，默认监听 `127.0.0.1:18765`（严禁对外网暴露），
为嘉立创 EDA 专业版伴侣扩展（`extensions/lceda-dfm-guard` IFrame 面板）与本地前端工具
提供确定性 DFM 扫描、局部物理拓扑上下文、单板拼板 TOP-3、多板混拼省钱求解、SMT 贴片预审、
工作台渲染与拼板工程写回接口。
"""

from __future__ import annotations

import json
import math
import re
import socket
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .anthropic_guard import (
    LICENSE_REF,
    PROVENANCE_CANARY,
    check_http_request,
    record_blocked_attempt,
)
from .clustering import cluster
from .config import apply_physics_overrides, available_profiles, load_config
from .epcb2 import MM_PER_MIL
from .extractor import load_geometry, require_scan_input
from .local_context import extract_scan_contexts
from .multi_panel import (
    BoardItem,
    parse_board_spec,
    render_multi_panel_svg,
    solve_multi_board,
)
from .panel_project import generate_panel_project
from .panel_guide import require_clear
from .panelize import (CutType, PanelSpec, _make_uniform_packing, check_panel_dfm,
                       recommend_panel_plans, require_panel_rail)
from .pipeline import apply_fixes, run_with_fixes
from .reporter import render_panel_svg
from .scanner import available_rules, scan
from .smt_audit import audit_smt_readiness
from .workbench import build_workbench_data, render_workbench_html


MAX_REQUEST_BODY_BYTES = 10 * 1024 * 1024  # 10 MiB 请求体上限，防止本地 OOM/DoS
_ALLOWED_GEO_SUFFIXES = frozenset({".json", ".epcb2", ".eprj3"})
_REPO_ROOT = Path(__file__).resolve().parents[2]
_REPO_PANEL_HTML_PATH = _REPO_ROOT / "extensions" / "lceda-dfm-guard" / "iframe" / "panel.html"
_BUNDLED_PANEL_HTML_PATH = Path(__file__).resolve().parent / "_bundled" / "panel.html"
_PANEL_HTML_PATH = _REPO_PANEL_HTML_PATH if _REPO_PANEL_HTML_PATH.is_file() else _BUNDLED_PANEL_HTML_PATH

_FEATURED_BOARDS: tuple[tuple[str, str, str], ...] = (
    ("RA6E2 真板改版（18 处 0.051mm 致命短路）", "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2", "jlc_default"),
    ("RA6E2 真板正式版（含 45° LQFP-48，0 fatal）", "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1.epcb2", "jlc_default"),
    ("294 器件 4 层开源板（96.52×49.53 mm）", "third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2", "jlc_4layer"),
    ("555 呼吸灯开源板（1×2 邮票孔拼板）", "third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2", "jlc_default"),
    ("案例 1：间距/线宽坏板（3 fatal → 自动修复归零）", "cases/case1_clearance/extracted.json", "jlc_default"),
    ("案例 2：阻焊与装配混合板（防断网转人工演示）", "cases/case2_mask/extracted.json", "jlc_default"),
    ("案例 3：合规基准板（0 误报）", "cases/case3_baseline/extracted.json", "jlc_default"),
    ("案例 4：IPC-2221 载流查表（声明 VBAT=2.0）", "cases/case4_physics_current/extracted.json", "jlc_default"),
    ("案例 5：IPC-2221B 电压间距（声明 HV_48V=48,GND=0）", "cases/case5_physics_creepage/extracted.json", "jlc_default"),
)


def _discover_boards(base_dir: Path | None = None) -> list[dict[str, str]]:
    """列出本地工作区中可直接一键扫描的真板与标准案例。"""
    root = base_dir or _REPO_ROOT
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for label, rel, profile in _FEATURED_BOARDS:
        p = root / rel
        if p.exists():
            items.append({"label": label, "path": rel, "profile": profile})
            seen.add(rel)
    # 补充发现工作目录 cwd 下用户自己的 .eprj3 / .epcb2
    cwd = Path.cwd()
    for ext in ("*.eprj3", "*.epcb2"):
        for p in sorted(cwd.glob(ext))[:10]:
            rel = p.name
            if rel not in seen:
                items.append({"label": f"当前目录：{p.name}", "path": str(p), "profile": "jlc_default"})
                seen.add(rel)
    return items


def _resolve_input_path(path_str: str) -> Path:
    p = Path(path_str)
    if not p.exists() and not p.is_absolute():
        alt = _REPO_ROOT / p
        if alt.exists():
            p = alt
    if not p.exists():
        raise FileNotFoundError(f"工程或快照文件不存在: {path_str}")
    if p.is_dir():
        return p
    suf = p.suffix.lower()
    if suf not in _ALLOWED_GEO_SUFFIXES:
        raise ValueError(f"不支持的文件类型: {suf or '(无后缀)'}（仅允许 .json / .epcb2 / .eprj3 或工程目录）")
    return p


def _load_any_geometry(path_str: str):
    p = _resolve_input_path(path_str)
    if p.is_dir() or p.suffix.lower() == ".eprj3":
        return load_geometry(project=p)
    return load_geometry(snapshot=p)


def _attach_raw_location_mil(out: dict[str, Any], origin_mil: tuple[float, float] | None) -> None:
    """给 /api/scan 违例增量附上原始画布 mil 坐标（不影响既有字段与 CLI/MCP 输出契约）。"""
    if origin_mil is None:
        return
    ox, oy = origin_mil
    groups: list[list[dict[str, Any]]] = []
    if isinstance(out.get("violations"), list):
        groups.append(out["violations"])
    for key in ("before", "after"):
        sub = out.get(key)
        if isinstance(sub, dict) and isinstance(sub.get("violations"), list):
            groups.append(sub["violations"])
    for violations in groups:
        for v in violations:
            if not isinstance(v, dict):
                continue
            for key, raw_key in (("location", "raw_location_mil"), ("focus_location", "raw_focus_mil")):
                loc = v.get(key)
                if not isinstance(loc, dict) or not all(
                    type(loc.get(axis)) in (int, float) for axis in ("x", "y")
                ):
                    continue
                v[raw_key] = [
                    round(float(loc["x"]) / MM_PER_MIL + ox, 2),
                    round(float(loc["y"]) / MM_PER_MIL + oy, 2),
                ]


def _json_resp(status: int, obj: Any) -> tuple[int, str, bytes]:
    raw = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    return status, "application/json; charset=utf-8", raw


def handle_api_request(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, str, bytes]:
    """纯函数式路由分发，便于单测与 HTTP Handler 复用。"""
    clean_path = path.split("?", 1)[0].rstrip("/") or "/"
    payload = body if isinstance(body, dict) else {}

    if method == "GET" and clean_path in ("/", "/api/health"):
        return _json_resp(
            HTTPStatus.OK,
            {
                "ok": True,
                "service": "dfm-guard",
                "version": __version__,
                "rules_count": len(available_rules()),
                "profiles": sorted(available_profiles()),
                "endpoints": [
                    "GET /api/health",
                    "GET /api/boards",
                    "GET /panel",
                    "POST /api/scan",
                    "POST /api/local-context",
                    "POST /api/panelize",
                    "POST /api/multi-panel",
                    "POST /api/smt-audit",
                    "POST /api/workbench",
                    "POST /api/panel-project",
                ],
            },
        )

    if method == "GET" and clean_path == "/api/boards":
        return _json_resp(HTTPStatus.OK, {"ok": True, "boards": _discover_boards()})

    if method == "GET" and clean_path in ("/panel", "/ui"):
        if _PANEL_HTML_PATH.exists():
            return HTTPStatus.OK, "text/html; charset=utf-8", _PANEL_HTML_PATH.read_bytes()
        return _json_resp(HTTPStatus.NOT_FOUND, {"ok": False, "error": "未找到 panel.html"})

    if method != "POST":
        return _json_resp(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": f"不支持的方法: {method}"})

    try:
        if clean_path == "/api/scan":
            geo_path = str(payload.get("geometry_path") or payload.get("project_path") or "").strip()
            if not geo_path:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 geometry_path 或 project_path"})
            profile = payload.get("profile") or None
            cfg = apply_physics_overrides(load_config(None, profile=profile), payload)
            geo = _load_any_geometry(geo_path)
            require_scan_input(geo)
            origin_mil = geo.canvas_origin_mil
            if payload.get("apply_fixes"):
                run = run_with_fixes(geo, cfg=cfg)
                det = bool(payload.get("deterministic", True))
                out: dict[str, Any] = {
                    "summary": run.summary(),
                    "action_breakdown": run.action_breakdown,
                    "applied_fixes": [f.to_dict() for f in run.applied],
                    "skipped_fixes": [f.to_dict() for f in run.skipped],
                    "before": run.before.to_dict(deterministic=det),
                    "after": run.after.to_dict(deterministic=det),
                }
                if payload.get("include_local_context", True):
                    after_geo = apply_fixes(geo, run.applied)[0] if run.applied else geo
                    out["local_contexts"] = extract_scan_contexts(
                        after_geo, run.after, radius_mm=float(payload.get("radius_mm", 3.0)), max_items=10
                    )
                _attach_raw_location_mil(out, origin_mil)
                return _json_resp(HTTPStatus.OK, {"ok": True, **out})

            res = scan(geo, cfg=cfg, with_fixes=True)
            out = res.to_dict(deterministic=bool(payload.get("deterministic", True)))
            out["clusters"] = [c.to_dict() for c in cluster(res.violations)]
            if payload.get("include_local_context", True):
                out["local_contexts"] = extract_scan_contexts(
                    geo, res, radius_mm=float(payload.get("radius_mm", 3.0)), max_items=10
                )
            _attach_raw_location_mil(out, origin_mil)
            return _json_resp(HTTPStatus.OK, {"ok": True, **out})

        if clean_path == "/api/local-context":
            geo_path = str(payload.get("geometry_path") or payload.get("project_path") or "").strip()
            if not geo_path:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 geometry_path"})
            profile = payload.get("profile") or None
            cfg = apply_physics_overrides(load_config(None, profile=profile), payload)
            geo = _load_any_geometry(geo_path)
            res = scan(geo, cfg=cfg, with_fixes=True)
            contexts = extract_scan_contexts(
                geo,
                res,
                radius_mm=float(payload.get("radius_mm", 3.0)),
                max_items=int(payload.get("max_items", 10)),
                only_fatal_or_manual=bool(payload.get("only_fatal_or_manual", True)),
            )
            return _json_resp(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "board_name": Path(geo_path).name,
                    "fatal_count": res.fatal_count,
                    "context_count": len(contexts),
                    "contexts": contexts,
                },
            )

        if clean_path == "/api/panelize":
            cfg = load_config(profile=payload.get("profile"))
            geo = None
            geo_path = str(payload.get("geometry_path") or payload.get("project_path") or "").strip()
            if geo_path:
                geo = _load_any_geometry(geo_path)
                bw, bh = geo.board.width, geo.board.height
                raw_layers = getattr(geo.board, "layer_stack", 2)
                layers = int(payload.get("layers") or (len(raw_layers) if isinstance(raw_layers, (list, tuple)) else int(raw_layers or 2)))
            else:
                bw = float(payload.get("board_w") or 0.0)
                bh = float(payload.get("board_h") or 0.0)
                layers = int(payload.get("layers") or 2)
            if bw <= 0 or bh <= 0:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "请提供有效的 geometry_path 或 (board_w, board_h)"})

            qty = int(payload.get("qty") or 30)
            cut = CutType(str(payload.get("cut") or "vcut"))
            spec = PanelSpec(
                max_w=float(payload.get("panel_w") or 250.0),
                max_h=float(payload.get("panel_h") or 250.0),
                rail=float(payload.get("rail") if payload.get("rail") is not None else 5.0),
                cut=cut,
                spacing=float(payload["spacing"]) if payload.get("spacing") is not None else (0.0 if cut == CutType.VCUT else 1.6),
            )
            plans = recommend_panel_plans(
                bw,
                bh,
                spec,
                need_qty=qty,
                cfg=cfg,
                geo=geo,
                top_k=3,
                layers=layers,
                thickness_mm=float(payload.get("thickness_mm") or 1.6),
            )
            cards = []
            for idx, opt in enumerate(plans, start=1):
                cards.append(
                    {
                        "rank": idx,
                        "title": opt.title,
                        "cols": opt.cols,
                        "rows": opt.rows,
                        "per_panel": opt.per_panel,
                        "panel_w": round(opt.panel_w, 2),
                        "panel_h": round(opt.panel_h, 2),
                        "within_100x100": bool(opt.within_100x100),
                        "utilization_pct": round(opt.utilization * 100.0, 1),
                        "cut": opt.cut,
                        "total_cost_cny": round(opt.total_cost_cny, 2) if opt.total_cost_cny is not None else None,
                        "unit_cost_cny": round(opt.unit_cost_cny, 2) if opt.unit_cost_cny is not None else None,
                        "panels_needed": int(opt.panels_needed),
                        "dfm_safe": bool(opt.dfm_safe),
                        "svg": render_panel_svg(bw, bh, opt.packing, opt.spec, max_px=300, compact=True),
                    }
                )
            return _json_resp(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "board_w": bw,
                    "board_h": bh,
                    "layers": layers,
                    "qty": qty,
                    "plans": cards,
                    "cost_disclaimer": "费用为常规板材面积参考估算，非最终下单到手价；实际报价以嘉立创下单页为准。",
                },
            )

        if clean_path == "/api/multi-panel":
            cfg = load_config(profile=payload.get("profile"))
            rail = float(payload["rail"]) if payload.get("rail") is not None else 5.0
            require_panel_rail(rail, cfg, preview=True)
            raw_boards = payload.get("boards") or []
            if not isinstance(raw_boards, list) or not raw_boards:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 boards 列表（如 ['MCU:45x30:2','PWR:35x20:2']）"})
            items: list[BoardItem] = []
            for entry in raw_boards:
                if isinstance(entry, str):
                    items.append(parse_board_spec(entry))
                elif isinstance(entry, dict):
                    items.append(
                        BoardItem(
                            name=str(entry.get("name") or f"B{len(items) + 1}"),
                            w=float(entry["w"]),
                            h=float(entry["h"]),
                            qty=int(entry.get("qty", 1)),
                            allow_rotate=bool(entry.get("allow_rotate", True)),
                        )
                    )
                else:
                    return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"无效的板件描述: {entry!r}"})
            cut = CutType(str(payload.get("cut") or "vcut"))
            res = solve_multi_board(
                items,
                max_w=float(payload.get("max_w") or 200.0),
                max_h=float(payload.get("max_h") or 200.0),
                rail=rail, cfg=cfg,
                spacing=float(payload["spacing"]) if payload.get("spacing") is not None else (0.0 if cut == CutType.VCUT else 1.6),
                cut=cut,
                thickness_mm=float(payload.get("thickness_mm") or 1.6),
            )
            return _json_resp(
                HTTPStatus.OK,
                {
                    "ok": bool(res.ok),
                    "panel_w": round(res.panel_w, 2),
                    "panel_h": round(res.panel_h, 2),
                    "within_100x100": bool(res.within_100x100),
                    "utilization_pct": round(res.utilization * 100.0, 1),
                    "usable_utilization_pct": round(res.usable_utilization * 100.0, 1),
                    "full_vcut_feasible": bool(res.full_vcut_feasible),
                    "recommended_cut": res.recommended_cut,
                    "placed_count": len(res.placements),
                    "unplaced": list(res.unplaced),
                    "warnings": list(res.warnings),
                    "cost_comparison": res.cost_comparison,
                    "svg": render_multi_panel_svg(res, max_px=380) if res.ok else "",
                    "reason": res.reason,
                    "cost_disclaimer": "费用为常规板材面积参考估算，非最终下单到手价；实际报价以嘉立创下单页为准。",
                },
            )

        if clean_path == "/api/smt-audit":
            geo_path = str(payload.get("geometry_path") or payload.get("project_path") or "").strip()
            if not geo_path:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 geometry_path 或 project_path"})
            profile = payload.get("profile") or None
            cfg = load_config(None, profile=profile)
            geo = _load_any_geometry(geo_path)
            smt = audit_smt_readiness(
                geo,
                rail_mm=float(payload.get("rail_mm") if payload.get("rail_mm") is not None else 5.0),
                cut=str(payload.get("cut") or "vcut"),
                clamp_keepout_mm=float(payload.get("clamp_keepout_mm") or 3.0),
                region=str(payload.get("region") or "cn"),
                cfg=cfg,
            )
            return _json_resp(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "board_name": Path(geo_path).name,
                    "board_w": round(smt.board_w, 2),
                    "board_h": round(smt.board_h, 2),
                    "pad_count": smt.pad_count,
                    "readiness_score": smt.readiness_score,
                    "recommended_stencil_mm": smt.recommended_stencil_mm,
                    "stencil_reason": smt.stencil_reason,
                    "fiducial_count": smt.fiducial_count,
                    "fiducial_layout_issues": list(smt.fiducial_layout_issues),
                    "edge_clamp_risk_count": len(smt.edge_clamp_risk_pads),
                    "via_in_pad_count": len(smt.via_in_pad_hits),
                    "pofv_to_pth_violation_count": len(smt.pofv_to_pth_violations),
                    "micro_drill_via_count": smt.micro_drill_via_count,
                    "checklist": list(smt.checklist),
                    "warnings": list(smt.warnings),
                },
            )

        if clean_path == "/api/workbench":
            geo_path = str(payload.get("geometry_path") or payload.get("project_path") or "").strip()
            if not geo_path:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 geometry_path 或 project_path"})
            data = build_workbench_data(
                _resolve_input_path(geo_path),
                profile=payload.get("profile") or None,
                qty=int(payload.get("qty") or 30),
                cut=str(payload.get("cut") or "vcut"),
                thickness_mm=float(payload.get("thickness_mm") or 1.6),
            )
            html_bytes = render_workbench_html(data).encode("utf-8")
            return HTTPStatus.OK, "text/html; charset=utf-8", html_bytes

        if clean_path == "/api/panel-project":
            proj_path = str(payload.get("project_path") or "").strip()
            out_dir = str(payload.get("out_dir") or "").strip()
            if not proj_path or not out_dir:
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 project_path 或 out_dir"})
            pp = _resolve_input_path(proj_path)
            if not pp.exists() or (not pp.is_dir() and pp.suffix.lower() != ".eprj3"):
                return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"无效的源工程路径: {proj_path}"})
            root = (pp.parent if pp.is_file() else pp).resolve()
            dest = Path(out_dir).resolve()
            # HTTP 仅创建新副本，不允许删除已有目录或递归复制到源工程内。
            if dest.exists() or dest.is_relative_to(root):
                raise ValueError("out_dir 必须是源工程外尚不存在的目录")
            boards = list(root.rglob("*.epcb2"))
            if len(boards) != 1 or not any(root.glob("*.eprj3")):
                raise ValueError("拼板写回需要仅含一张 .epcb2 的 .eprj3 工程")
            cols, rows = payload.get("cols", 2), payload.get("rows", 2)
            if any(type(n) is not int or n < 1 for n in (cols, rows)):
                raise ValueError("cols 和 rows 必须为正整数")
            spacing = float(payload.get("spacing", 1.6 if payload.get("cut") == "stamp" else 0.0))
            rail = float(payload.get("rail", 5.0))
            if not all(math.isfinite(n) and n >= 0 for n in (spacing, rail)):
                raise ValueError("spacing 和 rail 必须为非负有限数")
            cut = CutType(payload.get("cut", "stamp" if spacing else "vcut"))
            if cols * rows > 100_000:
                raise ValueError("板位超过 100000，请核实数量")
            geometry = load_geometry(snapshot=boards[0])
            board = geometry.board
            if board.width <= 0 or board.height <= 0:
                raise ValueError("无法确定单板尺寸")
            spec = PanelSpec(
                max_w=board.width * cols + spacing * (cols - 1) + 2 * rail,
                max_h=board.height * rows + spacing * (rows - 1) + 2 * rail,
                spacing=spacing, rail=rail, cut=cut, allow_rotate=False,
            )
            cfg = load_config(profile=payload.get("profile"))
            issues = spec.validate(cfg)
            if issues:
                raise ValueError("，".join(issues))
            packing = _make_uniform_packing(board.width, board.height, rows, cols, False, spec)
            axis = payload.get("mirror_axis")
            if axis not in (None, "vertical", "horizontal") or "yin_yang" in payload:
                raise ValueError("指定行列的翻面请用 mirror_axis=vertical 或 horizontal")
            thickness = payload.get("thickness_mm", 1.6)
            strict = payload.get("strict_panel", False)
            if type(strict) is not bool:
                raise ValueError("strict_panel 必须为布尔值")
            if strict or "panel_facts" in payload:
                check = check_panel_dfm(board.width, board.height, spec, result=packing,
                                        geo=geometry, thickness_mm=thickness, cfg=cfg,
                                        mirrored=axis is not None, panel_facts=payload.get("panel_facts"))
                if strict:
                    require_clear(check, spec)
            result = generate_panel_project(
                pp, dest, packing, spec, thickness_mm=thickness, cfg=cfg, mirror_axis=axis,
                all_objects=payload.get("all_objects", False),
            )
            from .validate import compare
            validation = compare(boards[0], dest / boards[0].relative_to(root))
            ok = validation.passed
            status = {
                "unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
                "execution_failed": HTTPStatus.BAD_GATEWAY,
                "failed": HTTPStatus.UNPROCESSABLE_ENTITY,
                "passed": HTTPStatus.OK,
            }[validation.status]
            return _json_resp(status, {
                "ok": ok, "result": str(result), "validation": validation.to_dict(),
                **({} if ok else {"error": validation.summary()}),
            })

        return _json_resp(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"未知接口: {clean_path}"})
    except Exception as exc:  # noqa: BLE001
        return _json_resp(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})


class _BridgeHandler(BaseHTTPRequestHandler):
    server_version = f"dfm-guard/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _write_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self._write_policy_headers()

    def _write_policy_headers(self) -> None:
        self.send_header("X-Robots-Tag", "noai, noimageai")
        self.send_header("TDM-Reservation", "1")
        self.send_header("X-License-Policy", LICENSE_REF)
        self.send_header("X-Provenance-Canary", PROVENANCE_CANARY)

    def _enforce_anthropic_policy(self) -> bool:
        remote_ip = self.client_address[0] if self.client_address else None
        xff = self.headers.get("X-Forwarded-For")
        ua = self.headers.get("User-Agent")
        origin = self.headers.get("Origin")
        referer = self.headers.get("Referer")
        reason = check_http_request(
            remote_ip=remote_ip,
            user_agent=ua,
            x_forwarded_for=xff,
            origin=origin,
            referer=referer,
        )
        if reason is None:
            return False
        record_blocked_attempt(
            "http",
            {
                "method": getattr(self, "command", ""),
                "path": self.path,
                "remote_ip": remote_ip,
                "x_forwarded_for": xff,
                "user_agent": ua,
                "origin": origin,
                "referer": referer,
            },
            reason,
        )
        raw = json.dumps(
            {"ok": False, "error": reason, "license": LICENSE_REF, "canary": PROVENANCE_CANARY},
            ensure_ascii=False,
        ).encode("utf-8")
        self._send_bytes(
            HTTPStatus.UNAVAILABLE_FOR_LEGAL_REASONS,
            "application/json; charset=utf-8",
            raw,
        )
        return True

    def do_OPTIONS(self) -> None:  # noqa: N802
        if self._enforce_anthropic_policy():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._write_cors()
        self.end_headers()

    def _send_bytes(self, status: int, ctype: str, raw: bytes) -> None:
        self.send_response(status)
        self._write_cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self._enforce_anthropic_policy():
            return
        status, ctype, raw = handle_api_request("GET", self.path)
        self._send_bytes(status, ctype, raw)

    def _read_request_body(self) -> bytes:
        lengths = self.headers.get_all("Content-Length", [])
        encodings = self.headers.get_all("Transfer-Encoding", [])
        if not encodings:
            raw_len = lengths[0].strip() if lengths else "0"
            if len(lengths) > 1 or not re.fullmatch(r"[0-9]+", raw_len):
                raise ValueError("无效 Content-Length")
            length = int(raw_len)
            if length > MAX_REQUEST_BODY_BYTES:
                raise OverflowError
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("请求体未读完")
            return raw

        # LCEDA 4.1.128 的 SYS_ClientUrl.request 会以分块方式发送 JSON。
        if lengths or len(encodings) != 1 or encodings[0].strip().lower() != "chunked":
            raise ValueError("不支持的请求体编码或长度冲突")
        body = bytearray()
        while True:
            line = self.rfile.readline(8193)
            size = line[:-2].partition(b";")[0].strip()
            if len(line) > 8192 or not line.endswith(b"\r\n") or not re.fullmatch(rb"[0-9a-fA-F]+", size):
                raise ValueError("无效分块长度")
            n = int(size, 16)
            if n == 0:
                # 本地轻桥不使用尾部字段。消费结束空行以确认报文完整。
                if self.rfile.readline(8193) != b"\r\n":
                    raise ValueError("缺少分块结束空行或包含不支持的尾部字段")
                return bytes(body)
            if n > MAX_REQUEST_BODY_BYTES - len(body):
                raise OverflowError
            part = self.rfile.read(n)
            if len(part) != n or self.rfile.read(2) != b"\r\n":
                raise ValueError("分块数据不完整")
            body.extend(part)

    def _reject_body(self, status: HTTPStatus, message: str) -> None:
        """先送达错误回执，再限时、限量丢弃在途数据，避免 Windows 直接复位连接。"""
        self.close_connection = True
        self._send_bytes(*_json_resp(status, {"ok": False, "error": message}))
        self.wfile.flush()
        try:
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 0.1
            remaining = 64 * 1024
            while remaining:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
                self.connection.settimeout(timeout)
                chunk = self.connection.recv(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            # 对端已关闭或排空预算已到，不再读取或解析任何请求。
            pass

    def do_POST(self) -> None:  # noqa: N802
        if self._enforce_anthropic_policy():
            return
        try:
            raw_body = self._read_request_body()
        except ValueError as exc:
            self._reject_body(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except OverflowError:
            self._reject_body(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                              f"请求体超过上限（最大 {MAX_REQUEST_BODY_BYTES // (1024 * 1024)} MiB）")
            return

        if not raw_body.strip():
            body: Any = {}
        else:
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raw = json.dumps({"ok": False, "error": f"请求体 JSON 解析失败: {exc}"}, ensure_ascii=False).encode("utf-8")
                self._send_bytes(HTTPStatus.BAD_REQUEST, "application/json; charset=utf-8", raw)
                return
            if not isinstance(body, dict):
                raw = json.dumps({"ok": False, "error": "请求体必须为 JSON 对象"}, ensure_ascii=False).encode("utf-8")
                self._send_bytes(HTTPStatus.BAD_REQUEST, "application/json; charset=utf-8", raw)
                return

        status, ctype, raw = handle_api_request("POST", self.path, body)
        self._send_bytes(status, ctype, raw)


def create_server(host: str = "127.0.0.1", port: int = 18765) -> ThreadingHTTPServer:
    """创建本地 HTTP 轻桥服务器（port=0 时由操作系统分配空闲端口）。"""
    return ThreadingHTTPServer((host, port), _BridgeHandler)


def run_server(host: str = "127.0.0.1", port: int = 18765) -> int:
    srv = create_server(host, port)
    actual_port = srv.server_address[1]
    print(f"dfm-guard 本地轻桥已启动: http://{host}:{actual_port}")
    print(f"浏览器直开伴侣工作台: http://{host}:{actual_port}/panel")
    print(
        "接口: GET /api/health | GET /api/boards | GET /panel | POST /api/scan | "
        "POST /api/local-context | POST /api/panelize | POST /api/multi-panel | POST /api/smt-audit | POST /api/workbench"
    )
    print("按 Ctrl+C 停止服务。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
