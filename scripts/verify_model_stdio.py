"""Run or replay three first-party cases through a real, local stdio MCP client.

Only the supplied loopback model sees the prompts. The client exposes one scanner.
Never dispatch a model-selected path or a write operation. Replay is offline.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from dfm_evidence import ROOT, digest, fingerprint, read_json, require, token, unique
from model_trial import CASES, response_choice
from run_model_trial import _post, guard

FIELDS = ("total", "fatal", "cost", "delay")
DETAILS = ("rule", "severity", "measured", "limit", "fix_hint")
PUBLIC = {case: f"cases/{case}/extracted.json" for case in CASES}


def obj(props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


ROW = obj({k: {"type": ["number", "null"] if k in ("measured", "limit") else "string"}
           for k in DETAILS})
ANSWER = obj({**{k: {"type": "integer", "minimum": 0} for k in FIELDS},
              "issues": {"type": "array", "items": ROW}})


def rpc(tool=None, arguments=None):
    """Fresh stdio connection with initialization and tool discovery, never a network MCP server."""
    requests = [
        dict(id=1, method="initialize", params={"protocolVersion": "2024-11-05", "capabilities": {},
             "clientInfo": {"name": "dfm-guard-local-trial", "version": "1"}}),
        dict(method="notifications/initialized", params={}),
        dict(id=2, method="tools/list", params={}),
    ]
    if tool:
        requests.append(dict(id=3, method="tools/call", params={"name": tool, "arguments": arguments}))
    wire = "".join(json.dumps({"jsonrpc": "2.0", **r}, ensure_ascii=False) + "\n" for r in requests)
    p = subprocess.run([sys.executable, "-B", "-m", "dfm_agent", "mcp"], cwd=ROOT,
                       env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
                       input=wire.encode(), capture_output=True, timeout=30, check=True)
    replies = [json.loads(x, object_pairs_hook=unique) for x in p.stdout.splitlines() if x]
    require([r["id"] for r in replies] == ([1, 2, 3] if tool else [1, 2]), "invalid MCP sequence")
    tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
    if not tool:
        return tools
    result = replies[2]["result"]
    if result.get("isError"):
        raise ValueError(result["content"][0]["text"])
    return json.loads(result["content"][0]["text"], object_pairs_hook=unique)


def arguments(case):
    return dict(geometry_path=PUBLIC[case], profile="jlc_default", apply_fixes=True)


def prompt(model, case, spec):
    text = (f"请调用 dfm_scan 检查 {PUBLIC[case]}，传入 profile=jlc_default、apply_fixes=true。"
            "不改原文件。按工具返回的修复前数据报告 total、fatal、cost、delay，"
            "在 issues 中逐条原样抄录 rule、severity、measured、limit 和 fix_hint，"
            "保留空值和修复参数。不要猜测或省略，只输出 JSON。")
    props = spec["inputSchema"]["properties"]
    exposed = obj({k: props[k] for k in arguments(case)})
    return dict(model=model, temperature=0, seed=42, max_tokens=1024, stream=False,
                messages=[{"role": "user", "content": text}], tool_choice="auto",
                tools=[{"type": "function", "function": dict(name="dfm_scan",
                       description=spec["description"], parameters=exposed)}])


def authorized(choice, case):
    calls = choice["message"].get("tool_calls") or []
    require(choice["finish_reason"] == "tool_calls" and len(calls) == 1, "one call required")
    call = calls[0]
    fn = call["function"]
    incoming = json.loads(fn["arguments"], object_pairs_hook=unique)
    require(call["type"] == "function" and fn["name"] == "dfm_scan" and call["id"]
            and incoming == arguments(case) and incoming["apply_fixes"] is True, "unexpected call")
    return call["id"]


def receipt(case):
    """Check deterministic tool figures against the shipped case, independently of the model."""
    path = ROOT / PUBLIC[case]
    before = path.read_bytes()
    data = rpc("dfm_scan", arguments(case))
    require(path.read_bytes() == before, "source changed")
    scan = data["before"]
    truth = read_json(path.parent / "expect.json")
    counts = {k: scan["summary"][k] for k in FIELDS}
    details = [{k: v[k] for k in DETAILS} for v in scan["violations"]]
    require(counts == {k: truth["expected_" + k] for k in FIELDS}
            and sorted(i["rule"] for i in details) == sorted(truth["expected_rules"]), "case mismatch")
    return {**counts, "issues": details}


def followup(body, message, call_id, result):
    return {**{k: body[k] for k in ("model", "temperature", "seed", "max_tokens", "stream")},
            "messages": [*body["messages"], message, dict(role="tool", tool_call_id=call_id,
                         content=json.dumps(result, ensure_ascii=False))],
            "response_format": {"type": "json_schema", "json_schema": {"name": "report", "schema": ANSWER}}}


def verdict(answer, ref):
    exact = isinstance(answer, dict) and set(answer) == set(ref) and all(
        type(answer[k]) is int and answer[k] == ref[k] for k in FIELDS)
    if not exact:
        return "counts"
    rows = answer["issues"]
    if not isinstance(rows, list) or any(not isinstance(r, dict) or set(r) != set(DETAILS)
                                         or any(isinstance(r[k], bool) for k in ("measured", "limit"))
                                         or not isinstance(r["rule"], str) for r in rows):
        return "details"
    def ordered(x):
        return sorted(x, key=lambda r: r["rule"])
    return "pass" if ordered(rows) == ordered(ref["issues"]) else "details"


def evaluate(case, model, spec, exchanges, send=None):
    """For replay, rederive both requests locally and never execute arguments from the file."""
    seen = 0
    def call(body):
        nonlocal seen
        if send:
            exchanges.append({"request": body, "response": send(body)})
        require(seen < len(exchanges) and exchanges[seen]["request"] == body, "missing or altered request")
        reply = exchanges[seen]["response"]
        seen += 1
        require(reply.get("model") == model, "alias mismatch")
        return response_choice(reply)

    first = prompt(model, case, spec)
    choice = call(first)
    try:
        call_id = authorized(choice, case)
    except (TypeError, ValueError, KeyError, IndexError):
        require(len(exchanges) == 1, "unexpected exchange")
        return "call"
    actual = receipt(case)
    last = call(followup(first, choice["message"], call_id, actual))
    require(len(exchanges) == 2, "unexpected exchange")
    if last["finish_reason"] != "stop" or last["message"].get("tool_calls"):
        return "incomplete"
    try:
        answer = json.loads(last["message"]["content"], object_pairs_hook=unique)
    except (TypeError, ValueError, KeyError):
        return "format"
    return verdict(answer, actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", type=Path)
    mode.add_argument("--local-port", type=int)
    parser.add_argument("--model")
    parser.add_argument("--vendor")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    spec = rpc()["dfm_scan"]
    binding = dict(engine=fingerprint(), inputs={c: digest((ROOT / p).read_bytes()) for c, p in PUBLIC.items()})
    if args.verify:
        doc = read_json(args.verify)
        guard(doc["vendor"], doc["model"])
        require(doc["binding"] == binding and [r["case"] for r in doc["runs"]] == list(CASES), "wrong cohort")
        for row in doc["runs"]:
            require(evaluate(row["case"], doc["model"], spec, row["exchanges"]) == row["verdict"],
                    "verdict mismatch")
    else:
        guard(args.vendor, args.model)
        token(args.vendor)
        token(args.model)
        require(1024 <= args.local_port <= 65535 and args.out and not args.out.exists(), "invalid port or output")
        url = f"http://127.0.0.1:{args.local_port}/v1/chat/completions"
        doc = dict(vendor=args.vendor, model=args.model, binding=binding, runs=[])
        for case in CASES:
            start = time.monotonic()
            row = dict(case=case, utc=datetime.now(timezone.utc).isoformat(), exchanges=[])
            row["verdict"] = evaluate(case, args.model, spec, row["exchanges"], lambda b: _post(url, b, None))
            row["elapsed_ms"] = round((time.monotonic() - start) * 1000)
            doc["runs"].append(row)
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    print(doc["vendor"], doc["model"], [r["verdict"] for r in doc["runs"]])


if __name__ == "__main__":
    main()
