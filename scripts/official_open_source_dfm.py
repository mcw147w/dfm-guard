"""官方开源 DFM 规则扩展复核（easyeda/eext-jlc-order-dfm-checker）。

背景（为什么不是 JLCDFM 客户端 / pcb_Dfm API）：
  1. 独立「嘉立创DFM客户端 4.3.8」只提供 GUI（Gerber 导入 → 分析 → 导出 PDF），无 CLI；
  2. LCEDA Pro 公共版 `eda.pcb_Dfm.getDfmAvailability()` 实测返回
     `{"available": false, "reason": "NOT_PRIVATE"}`，官方文档明确「DFM 仅在私有化构建可用」。

因此使用官方**开源规则扩展**（Apache-2.0），在 LCEDA Pro 无头命令空间内执行同一套
18 项板级 DFM 标准，来源如实标注为 `official_open_source_dfm_extension`，不冒充 JLCDFM 终判。

用法：
    # 1. 跑板（需本机安装嘉立创EDA专业版桌面端，并把 lceda-pro 放进 PATH 或用 --cli 指定）
    python scripts/official_open_source_dfm.py run --manifest data/official_dfm_manifest.yaml

    # 2. 汇总为结构化摘要（供 YAML 真值标注与文档引用）
    python scripts/official_open_source_dfm.py summarize --manifest data/official_dfm_manifest.yaml

    # 3. 只看单板映射结果
    python scripts/official_open_source_dfm.py map --result data/official_dfm/results/ra6e2_pcb1_1.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

BUNDLE_DEFAULT = ROOT / "third_party" / "eext-jlc-order-dfm-checker" / "dfm-ext.js"
RESULTS_DEFAULT = ROOT / "data" / "official_dfm" / "results"

# 官方 18 项检查中，语义可等价映射到 dfm-guard **fatal** 规则的条目
# 注：官方「丝印字符」error 在 dfm-guard 中归为 cost（良率提示），不计入 fatal 真值，
#     单独记录到 mapped_cost_rules，避免把 cost/fatal 口径混为一谈。
ITEM_TO_FATAL_RULES: dict[str, tuple[str, ...]] = {
    "最小线宽": ("trace_width",),
    "最小线距": ("clearance_track",),
    # 官方「焊盘/过孔到线间距」只检查焊盘/过孔 ↔ 走线，对应 dfm-guard clearance_track
    # （该规则同时覆盖线-盘与线-过孔），因此不映射到 via_to_pad（官方 18 项无过孔↔焊盘项）。
    "焊盘/过孔到线间距": ("clearance_track",),
    "有铜插件焊盘焊环": ("via_annular_ring",),
    "无铜插件焊盘焊环": ("via_annular_ring",),
}
ITEM_TO_COST_RULES: dict[str, tuple[str, ...]] = {
    "丝印字符": ("silk_on_pad",),
}

# 无铜插件孔（NPTH）本身没有焊环，官方标准也只是「建议 ≥0.45mm」；
# 实测环宽 ≤ 该值即视为纯机械孔，不计入 dfm-guard via_annular_ring 的致命口径。
NPTH_RING_FATAL_MIN_MM = 0.001

# 官方扩展具备 fatal 判定能力（无论通过与否）的 dfm-guard 规则子集
COVERED_FATAL_RULES: tuple[str, ...] = (
    "trace_width",
    "clearance_track",
    "via_annular_ring",
)

DRIVER = r"""
const captured = { payload: null, openedIframe: null };
try {
  if (eda.sys_Storage && typeof eda.sys_Storage.setExtensionUserConfig === 'function') {
    const origSet = eda.sys_Storage.setExtensionUserConfig.bind(eda.sys_Storage);
    eda.sys_Storage.setExtensionUserConfig = async (key, value) => {
      if (key === 'pcbDfmReportData') captured.payload = value;
      try { return await origSet(key, value); } catch (e) { return true; }
    };
  }
} catch (e) {}
try { if (eda.sys_IFrame) eda.sys_IFrame.openIFrame = async (url) => { captured.openedIframe = url; return true; }; } catch (e) {}
try { if (!eda.sys_Log) eda.sys_Log = { add() {}, clear() {} }; } catch (e) {}
try { if (!eda.sys_PanelControl) eda.sys_PanelControl = { openBottomPanel() {} }; } catch (e) {}
try {
  globalThis.ESYS_BottomPanelTab = globalThis.ESYS_BottomPanelTab || { LOG: 'log' };
  globalThis.ESYS_LogType = globalThis.ESYS_LogType || { INFO: 'info', WARNING: 'warning', ERROR: 'error' };
} catch (e) {}

const args = (__CLI__ && __CLI__.args) || {};
await jlcDfmExt.pcbDfmWithMaterial(args.material || 'FR4', args.thickness || 1.6);
if (!captured.payload || !captured.payload.result) {
  return { ok: false, reason: 'NO_RESULT', openedIframe: captured.openedIframe };
}
return JSON.parse(JSON.stringify({
  ok: true,
  material: args.material || 'FR4',
  thickness: args.thickness || 1.6,
  meta: captured.payload.meta || [],
  result: captured.payload.result,
}));
"""


def _first_mm(text: Any) -> float | None:
    """从 "最小0.050mm" 这类文案里取第一个数值（mm）。"""
    if text is None:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(text))
    return float(m.group(1)) if m else None


def map_official_errors(official: dict[str, Any]) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """把官方 18 项结果中的 error 项映射为 dfm-guard 规则 ID。

    返回 (fatal 规则, cost 规则, 逐项明细)；warning 不计入。
    """
    fatal: set[str] = set()
    cost: set[str] = set()
    details: list[dict[str, Any]] = []
    for item in (official or {}).get("result", {}).get("results", []) or []:
        if item.get("result") != "error":
            continue
        name = str(item.get("item") or "")
        rules: set[str] = set(ITEM_TO_FATAL_RULES.get(name, ()))
        cost_rules: set[str] = set(ITEM_TO_COST_RULES.get(name, ()))
        npth_ring_mm: float | None = None
        if name == "无铜插件焊盘焊环":
            npth_ring_mm = _first_mm(item.get("actualValue"))
            if npth_ring_mm is not None and npth_ring_mm <= NPTH_RING_FATAL_MIN_MM:
                rules = set()  # 纯 NPTH 无铜环属合法工艺，不计致命
        fatal |= rules
        cost |= cost_rules
        details.append({
            "item": name,
            "fatal_rules": sorted(rules),
            "cost_rules": sorted(cost_rules),
            "actual_value": item.get("actualValue"),
            "standard_value": item.get("standardValue"),
            "npth_ring_mm": npth_ring_mm,
            "violations": len(item.get("violations") or []),
        })
    return sorted(fatal), sorted(cost), details


def summarize_result(payload: dict[str, Any]) -> dict[str, Any]:
    official = payload.get("official") or {}
    fatal, cost, details = map_official_errors(official)
    result = (official.get("result") or {})
    return {
        "id": payload.get("id"),
        "project": payload.get("project"),
        "pcb": payload.get("pcb"),
        "board_name": payload.get("board_name"),
        "elapsed_ms": payload.get("elapsed_ms"),
        "passed": result.get("passed"),
        "error_count": result.get("errorCount"),
        "warning_count": result.get("warningCount"),
        "mapped_fatal_rules": fatal,
        "mapped_cost_rules": cost,
        "covered_fatal_rules": list(COVERED_FATAL_RULES),
        "mapped_details": details,
        "items": [
            {
                "number": it.get("number"),
                "item": it.get("item"),
                "result": it.get("result"),
                "actual": it.get("actualValue"),
                "standard": it.get("standardValue"),
            }
            for it in (result.get("results") or [])
        ],
    }


def _cli(exe: str, args: list[str], timeout: int = 300) -> dict[str, Any]:
    proc = subprocess.run(
        [exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    text = proc.stdout.strip()
    for candidate in (text, text[text.find("{"):] if "{" in text else ""):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return {"ok": False, "raw": text[-800:], "stderr": proc.stderr[-800:]}


def _board_uuids(exe: str, session: str) -> dict[str, str]:
    code = (
        "const p=await eda.dmt_Project.getCurrentProjectInfo();"
        "if(!p) return [];"
        "return JSON.parse(JSON.stringify(p.data||[]));"
    )
    for _ in range(20):
        res = _cli(exe, ["invoke", "--session", session, "--code", code])
        out: dict[str, str] = {}
        if res.get("ok"):
            for item in res.get("value") or []:
                if item.get("itemType") == "Board" and item.get("pcb"):
                    out[str(item["pcb"].get("name") or "").lower()] = item["pcb"]["uuid"]
                elif item.get("itemType") == "PCB" and item.get("uuid"):
                    out[str(item.get("name") or "").lower()] = item["uuid"]
        if out:
            return out
        time.sleep(0.8)
    return {}


def _open_board(exe: str, session: str, uuid: str) -> int:
    code = (
        f"await eda.dmt_EditorControl.openDocument('{uuid}');"
        "await new Promise(r=>setTimeout(r,2000));"
        f"await eda.dmt_EditorControl.openDocument('{uuid}');"
        "let pads=null;"
        "for(let i=0;i<60;i++){try{pads=await eda.pcb_PrimitivePad.getAll(); if(pads && pads.length) break;}catch(e){}"
        "await new Promise(r=>setTimeout(r,500));}"
        "return {pads:(pads||[]).length};"
    )
    for _ in range(2):
        res = _cli(exe, ["invoke", "--session", session, "--code", code, "--timeout", "60000"])
        if res.get("ok"):
            pads = int((res.get("value") or {}).get("pads") or 0)
            if pads > 0:
                return pads
        time.sleep(2.0)
    return -1


def cmd_run(args: argparse.Namespace) -> int:
    manifest = yaml.safe_load(Path(args.manifest).read_text(encoding="utf-8")) or {}
    bundle = Path(args.bundle or manifest.get("extension", {}).get("bundle") or BUNDLE_DEFAULT)
    if not bundle.is_absolute():
        bundle = ROOT / bundle
    if not bundle.exists():
        print(f"[FATAL] 缺少官方扩展 bundle：{bundle}", file=sys.stderr)
        return 2
    script_text = bundle.read_text(encoding="utf-8") + "\n" + DRIVER
    out_dir = Path(args.results_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    only = set(args.only or [])
    boards = [b for b in manifest.get("boards") or [] if not only or b.get("id") in only]
    session = None
    current_project = None
    uuids: dict[str, str] = {}

    with tempfile.TemporaryDirectory(prefix="official_dfm_") as tmp:
        driver_path = Path(tmp) / "driver.js"
        driver_path.write_text(script_text, encoding="utf-8")
        for board in boards:
            bid = str(board.get("id"))
            dest = out_dir / f"{bid}.json"
            if board.get("quarantined"):
                print(f"[quarantine] {bid}: {board.get('quarantine_reason') or '结果不可信'}")
                continue
            if dest.exists() and not args.force:
                print(f"[skip] {bid}")
                continue
            project = (
                ROOT / board["project"]
                if board.get("in_repo")
                else Path(args.cache_root) / board["project"]
            )
            print(f"\n[{bid}] {project} :: {board.get('pcb')}", flush=True)
            if not project.exists():
                print("  MISSING PROJECT")
                continue
            if str(project) != current_project:
                if session:
                    _cli(args.cli, ["session", "close", session])
                opened = _cli(args.cli, ["open", "--path", str(project), "--headless"])
                session = opened.get("value", {}).get("sessionId") if opened.get("ok") else None
                current_project = str(project)
                time.sleep(3.0)
                uuids = _board_uuids(args.cli, session) if session else {}
            if not session:
                print("  OPEN FAIL")
                continue
            uuid = uuids.get(str(board.get("board_name") or "").lower())
            if not uuid:
                print(f"  BOARD NOT FOUND (available={sorted(uuids)})")
                continue
            pads = _open_board(args.cli, session, uuid)
            if pads <= 0:
                print("  NO GEOMETRY")
                continue
            t0 = time.time()
            res = _cli(args.cli, [
                "invoke", "--session", session, "--code-file", str(driver_path),
                "--args", json.dumps({"material": board.get("material", "FR4"),
                                      "thickness": board.get("thickness", 1.6)}),
                "--timeout", "300000",
            ])
            elapsed = int((time.time() - t0) * 1000)
            payload = {
                "id": bid,
                "project": str(project),
                "pcb": board.get("pcb"),
                "board_name": board.get("board_name"),
                "source": board.get("source"),
                "source_type": board.get("source_type"),
                "pads": pads,
                "elapsed_ms": elapsed,
                "official": res.get("value") if res.get("ok") else res,
            }
            dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  saved={dest.name} ({elapsed} ms)", flush=True)
        if session:
            _cli(args.cli, ["session", "close", session])
    return 0


def cmd_summarize(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    out: list[dict[str, Any]] = []
    for path in sorted(results_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        out.append(summarize_result(payload))
    dest = results_dir.parent / "summary.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"汇总 {len(out)} 块板 -> {dest}")
    for row in out:
        print(f"  {row['id']:<24} fatal={','.join(row['mapped_fatal_rules']) or '-'}")
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.result).read_text(encoding="utf-8"))
    print(json.dumps(summarize_result(payload), ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="官方开源 DFM 规则扩展批量复核")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="批量跑板并落盘官方 18 项结果")
    p_run.add_argument("--manifest", default="data/official_dfm_manifest.yaml")
    p_run.add_argument("--results-dir", default=str(RESULTS_DEFAULT))
    p_run.add_argument("--bundle", default=None)
    p_run.add_argument("--cli", default=os.environ.get("LCEDA_EXE", "lceda-pro"))
    p_run.add_argument(
        "--cache-root",
        default=os.environ.get("DFM_CACHE", str(Path.home() / ".cache" / "dfm-guard-boards")),
        help="外部真实板缓存根目录（manifest 中 in_repo=false 的 project 相对此目录）",
    )
    p_run.add_argument("--only", nargs="*", default=None)
    p_run.add_argument("--force", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_sum = sub.add_parser("summarize", help="汇总结果为 summary.json")
    p_sum.add_argument("--manifest", default="data/official_dfm_manifest.yaml")
    p_sum.add_argument("--results-dir", default=str(RESULTS_DEFAULT))
    p_sum.set_defaults(func=cmd_summarize)

    p_map = sub.add_parser("map", help="查看单板映射结果")
    p_map.add_argument("--result", required=True)
    p_map.set_defaults(func=cmd_map)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
