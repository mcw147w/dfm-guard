"""批量把 third_party 下的 .epcb2 静态解析为 extracted.json（零客户端依赖）。

.eprj3 是 folder 格式工程容器，板数据不在容器 JSON 内，而是同目录 pcb/*.epcb2；
脚本会审计每个 .eprj3 并记录其关联的板文件，避免“漏提取”误判。

用法：
  python scripts/batch_extract_epcb2.py --root third_party --out data/raw_extracted
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path("third_party"))
    ap.add_argument("--out", type=Path, default=Path("data/raw_extracted"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    def slug_for(src: Path) -> str:
        rel = src.relative_to(args.root).as_posix()
        return hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]

    ok, failed = [], []
    for src in sorted(args.root.rglob("*.epcb2")):
        rel = src.relative_to(args.root).as_posix()
        slug = slug_for(src)
        try:
            res = parse_epcb2(src)
            data = to_geometry_dict(res)
            data["_source_path"] = str(src)
            data["_source_rel"] = rel
            data["_board_ok"] = bool(res.board_ok)
            data["_errors"] = list(getattr(res, "errors", []) or [])
            dest = args.out / f"{slug}_{src.stem}.json"
            dest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            ok.append({
                "source": str(src),
                "output": str(dest),
                "board_ok": bool(res.board_ok),
                "pads": len(data.get("pads") or []),
                "vias": len(data.get("vias") or []),
                "tracks": len(data.get("tracks") or []),
                "zones": len(data.get("zones") or []),
                "silks": len(data.get("silks") or []),
                "size_mm": [data["board"].get("width"), data["board"].get("height")],
                "layer_stack_len": len(data["board"].get("layer_stack") or []),
                "errors": data["_errors"],
            })
        except Exception as exc:
            failed.append({"source": str(src), "error": f"{type(exc).__name__}: {exc}"})

    proj = []
    for src in sorted(args.root.rglob("*.eprj3")):
        entry = {"source": str(src), "embedded_board_payload": False, "sibling_epcb2": []}
        try:
            meta = json.loads(src.read_text(encoding="utf-8-sig"))
            entry["format"] = meta.get("format")
            entry["pcb_count"] = meta.get("pcb_count")
            entry["boards_field_len"] = len(meta.get("boards") or [])
            content = meta.get("content") or ""
            entry["content_len"] = len(content)
            entry["content_is_description_html"] = content.lstrip().startswith("<p")
        except Exception as exc:
            entry["parse_error"] = f"{type(exc).__name__}: {exc}"
        siblings = sorted((src.parent / "pcb").glob("*.epcb2"))
        for sib in siblings:
            entry["sibling_epcb2"].append({
                "source": str(sib),
                "extracted": str(args.out / f"{slug_for(sib)}_{sib.stem}.json"),
            })
        entry["resolved"] = bool(siblings)
        proj.append(entry)

    unresolved = [p["source"] for p in proj if not p["resolved"]]
    report = {
        "epcb2_total": len(ok) + len(failed),
        "epcb2_ok": len(ok),
        "epcb2_failed": len(failed),
        "epcb2_with_zero_primitives": sum(
            1 for b in ok if not (b["pads"] or b["vias"] or b["tracks"] or b["zones"] or b["silks"])
        ),
        "eprj3_total": len(proj),
        "eprj3_with_sibling_epcb2": len(proj) - len(unresolved),
        "eprj3_unresolved": unresolved,
        "eprj3_note": (
            "EasyEDA Pro .eprj3 为 folder 格式工程容器：boards 字段为空，content 仅工程描述 HTML，"
            "板数据全部位于同目录 pcb/*.epcb2，已随 .epcb2 全量提取，无需客户端。"
        ),
        "boards": ok,
        "failures": failed,
        "eprj3_projects": proj,
    }
    (args.out.parent / "extraction_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: report[k] for k in (
        "epcb2_total", "epcb2_ok", "epcb2_failed", "epcb2_with_zero_primitives",
        "eprj3_total", "eprj3_with_sibling_epcb2", "eprj3_unresolved",
    )}, ensure_ascii=False, indent=2))
    for f in failed[:10]:
        print("FAIL", f)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
