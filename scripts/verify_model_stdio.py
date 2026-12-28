"""Run or replay three first-party cases through a real, local stdio MCP client.

Only the supplied loopback model sees the prompts. The client exposes one scanner.
Never dispatch a model-selected path or a write operation. Replay is offline.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time

from dfm_evidence import ROOT, digest, fingerprint, read_json, require, token, unique
from local_stdio import CASES, FIELDS, PUBLIC, arguments, rpc
from model_trial import response_choice
from run_model_trial import _post, guard

DETAILS = ("rule", "severity", "measured", "limit", "fix_hint")


def obj(props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


ROW = obj({k: {"type": ["number", "null"] if k in ("measured", "limit") else "string"}
           for k in DETAILS})
ANSWER = obj({**{k: {"type": "integer", "minimum": 0} for k in FIELDS},
              "issues": {"type": "array", "items": ROW}})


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
    def valid_number(n):
        return n is None or type(n) is int or (type(n) is float and math.isfinite(n))
    if not isinstance(rows, list) or any(not isinstance(r, dict) or set(r) != set(DETAILS)
                                         or any(not valid_number(r[k]) for k in ("measured", "limit"))
                                         or any(not isinstance(r[k], str) for k in ("rule", "severity", "fix_hint"))
                                         for r in rows):
        return "details"
    def issues(items):
        return Counter(tuple(r[k] for k in DETAILS) for r in items)
    return "pass" if issues(rows) == issues(ref["issues"]) else "details"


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
