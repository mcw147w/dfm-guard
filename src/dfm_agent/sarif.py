"""行业标准 SARIF v2.1.0 报告导出器（零依赖，原生接入 GitHub Code Scanning / VS Code）。

将 dfm-guard 的 13 条嘉立创工艺规则违例（fatal -> error，cost -> warning，delay -> note）
映射为标准 Static Analysis Results Interchange Format (SARIF) 2.1.0 JSON，
使硬件工程 CI 流水线能在 GitHub Pull Request / Security 标签页中直接展示 DFM 告警。
"""

from __future__ import annotations

import hashlib
import json
from urllib.parse import quote
from pathlib import Path
from typing import Any

from . import __version__
from .models import ScanResult
from .scanner import available_rules

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"


def _severity_to_sarif_level(sev: str) -> str:
    s = str(sev).lower()
    if s == "fatal":
        return "error"
    if s == "cost":
        return "warning"
    return "note"


def _normalize_artifact_uri(raw: str) -> str:
    norm = str(raw or "board.epcb2").replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return quote(norm, safe="/:.-_~")


def to_sarif(
    result: ScanResult,
    *,
    artifact_uri: str = "board.epcb2",
    suppressed_keys: set[tuple[str, tuple[str, ...]]] | None = None,
) -> dict[str, Any]:
    """将 ScanResult 转换为标准 SARIF 2.1.0 字典结构。"""
    rules_meta = []
    for r in available_rules():
        sev = r.get("default_severity", "cost")
        rules_meta.append({
            "id": r["id"],
            "name": r["name"],
            "shortDescription": {"text": f"嘉立创 DFM 规则：{r['name']}"},
            "fullDescription": {"text": r.get("basis") or r.get("description") or r["name"]},
            "help": {
                "text": (
                    f"{r.get('basis') or r['name']}\n"
                    f"{r.get('description') or ''}"
                ).strip()
            },
            "defaultConfiguration": {
                "level": _severity_to_sarif_level(sev),
            },
            "properties": {
                "tags": ["pcb", "dfm", "jlcpcb", sev],
                "severity": sev,
            },
        })

    sarif_results: list[dict[str, Any]] = []
    for v in result.violations:
        sev = v.severity.value if hasattr(v.severity, "value") else str(v.severity)
        loc = v.location
        coord_str = ""
        props: dict[str, Any] = {
            "severity": sev,
            "measured": v.measured,
            "limit": v.limit,
            "basis": v.basis,
        }
        if loc is not None:
            coord_str = f" @ ({loc.x:.3f}, {loc.y:.3f}) mm"
            props["x_mm"] = round(loc.x, 4)
            props["y_mm"] = round(loc.y, 4)
        if v.objects:
            props["objects"] = list(v.objects)

        metric_str = ""
        if v.measured is not None or v.limit is not None:
            measured = f"{v.measured:.4g}" if v.measured is not None else "N/A"
            limit = f"{v.limit:.4g}" if v.limit is not None else "N/A"
            metric_str = f" (实测 {measured} / 限值 {limit})"
        msg = f"[{v.rule_id}] {v.message}{coord_str}{metric_str}"
        fp_src = (
            f"{v.rule_id}|{','.join(sorted(v.objects))}|"
            f"{round(loc.x, 3) if loc is not None else ''}|"
            f"{round(loc.y, 3) if loc is not None else ''}"
        )
        fp_hash = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:32]
        norm_uri = _normalize_artifact_uri(artifact_uri)
        entry: dict[str, Any] = {
            "ruleId": v.rule_id,
            "level": _severity_to_sarif_level(sev),
            "message": {"text": msg},
            "partialFingerprints": {
                "primaryLocationLineHash": fp_hash,
            },
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": norm_uri},
                        "region": {"startLine": 1, "startColumn": 1},
                    },
                    "logicalLocations": [
                        {
                            "name": (v.objects[0] if v.objects else "board"),
                            "kind": "pcb-entity",
                        }
                    ],
                }
            ],
            "properties": props,
        }
        if suppressed_keys and (v.rule_id, tuple(sorted(v.objects))) in suppressed_keys:
            entry["suppressions"] = [
                {
                    "kind": "external",
                    "status": "accepted",
                    "justification": "Suppressed by dfm-guard baseline snapshot",
                }
            ]
        sarif_results.append(entry)

    return {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "dfm-guard",
                        "version": __version__,
                        "informationUri": "https://github.com/mcw147w/dfm-guard",
                        "rules": rules_meta,
                    }
                },
                "results": sarif_results,
                "invocations": [
                    {
                        "executionSuccessful": True,
                        "properties": {
                            "geometry_stats": dict(result.geometry_stats),
                            "total_violations": len(result.violations),
                        },
                    }
                ],
            }
        ],
    }


def write_sarif(
    result: ScanResult,
    path: str | Path,
    *,
    artifact_uri: str = "board.epcb2",
    suppressed_keys: set[tuple[str, tuple[str, ...]]] | None = None,
) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = to_sarif(result, artifact_uri=artifact_uri, suppressed_keys=suppressed_keys)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return p
