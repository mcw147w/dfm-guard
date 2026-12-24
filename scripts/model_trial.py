"""P2-3 固定开发题、MCP 进程内自检和离线配对评分。不访问模型或调用客户端。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dfm_evidence import (ROOT, RULES, checked, digest, fingerprint, keys, proof, read_json,
                          require, timestamp, token)
from dfm_agent import __version__, load_config
from dfm_agent.mcp_server import handle_request

CASES = ("case1_clearance", "case2_mask", "case3_baseline")
MODES = ("without_tool", "with_tool")
COUNTS = ("fatal", "applied", "after_fatal", "after_total")
ANSWER_FAILURES = ("truncated", "empty_answer", "incomplete_answer", "invalid_answer")
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object", "additionalProperties": False, "required": [*COUNTS, "rules"],
    "properties": {
        **{key: {"type": "integer", "minimum": 0} for key in COUNTS},
        "rules": {"type": "array", "items": {"enum": list(RULES)}, "uniqueItems": True},
    },
}
PROMPT = (
    "只分析本题所附的毫米制几何快照和 jlc_default 预设。给出原始致命数 fatal、"
    "原始全部违例的去重规则 ID 列表 rules、在内存副本执行事务修复的动作数 applied、"
    "复扫致命数 after_fatal 和复扫总数 after_total。"
    "工具可用时只调用 dfm_scan，参数为题目快照路径、profile=jlc_default、apply_fixes=true。"
    "禁止修改工程。只返回符合 answer.schema.json 的 JSON 对象。"
)


def _encode(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _protocol():
    public = {"prompt.txt": PROMPT.encode(), "answer.schema.json": _encode(SCHEMA),
              "profile.json": _encode(load_config(profile="jlc_default"))}
    expected = {}
    for i, case in enumerate(CASES, 1):
        task = f"Q{i}"
        source = ROOT / "cases" / case
        board = read_json(source / "extracted.json")
        board.pop("_comment", None)
        for group in ("pads", "vias", "tracks", "silks"):
            for j, obj in enumerate(board[group]):
                obj["id"] = f"{group}_{j:02d}"
        public[f"{task}.json"] = _encode(board)
        truth = read_json(source / "expect.json")
        after = truth["expected_after_apply"]
        expected[task] = {"fatal": truth["expected_fatal"], "rules": sorted(truth["expected_rules"]),
                          "applied": after["applied"], "after_fatal": after["fatal"],
                          "after_total": after["total"]}
    frozen = {"version": __version__, "engine": fingerprint(), "cohort": "public_development",
              "files": {name: digest(raw) for name, raw in public.items()},
              "truth": digest(_encode(expected)), "scorer": digest(Path(__file__).read_bytes())}
    return public, expected, frozen


def _local_answer(path):
    reply = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "dfm_scan", "arguments": {"geometry_path": str(path.resolve()),
                                          "profile": "jlc_default", "apply_fixes": True}}})
    result = reply["result"]
    require(result["isError"] is False, "MCP 自检失败")
    data = json.loads(result["content"][0]["text"])
    before, after = data["before"]["summary"], data["after"]["summary"]
    return {"fatal": before["fatal"], "rules": sorted(before["by_rule"]),
            "applied": data["summary"]["applied"], "after_fatal": after["fatal"],
            "after_total": after["total"]}


def prepare(out):
    public, truth, frozen = _protocol()
    out.mkdir(parents=True, exist_ok=False)
    shared = out / "questions"
    shared.mkdir()
    for name, data in public.items():
        (shared / name).write_bytes(data)
    for task, expected in truth.items():
        require(_local_answer(shared / f"{task}.json") == expected, f"{task} 本地 MCP 与预期不一致")
    (out / "protocol.json").write_bytes(_encode(frozen))
    template = {"protocol_sha256": digest(_encode(frozen)), "vendor": None, "model": None,
                "host": None, "budget_micro_cny": None, "runs": [
                    {"task": task, "mode": mode, "log": {"path": None, "sha256": None}}
                    for task in truth for mode in MODES]}
    (out / "trial.template.json").write_bytes(_encode(template))
    return {"local_mcp_checks": len(truth), "model_calls": 0, "protocol_sha256": template["protocol_sha256"]}


def _read_answer(path):
    try:
        answer = read_json(path)
        keys(answer, " ".join((*COUNTS, "rules")))
        if not all(type(answer[k]) is int and answer[k] >= 0 for k in COUNTS):
            return None
        rules = answer["rules"]
        if (not isinstance(rules, list) or any(r not in RULES for r in rules)
                or len(set(rules)) != len(rules)):
            return None
        return {**answer, "rules": sorted(rules)}
    except (ValueError, RecursionError):
        return None


def request_text(public, task):
    names = ("prompt.txt", "profile.json", task + ".json", "answer.schema.json")
    return "\n\n".join(name + "\n" + public[name].decode() for name in names)


def response_choice(reply):
    choices = reply.get("choices") if isinstance(reply, dict) else None
    require(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict),
            "expected one response choice")
    choice = choices[0]
    msg = choice.get("message")
    require(isinstance(msg, dict) and msg.get("role") == "assistant"
            and isinstance(choice.get("finish_reason"), str)
            and ("content" in msg or msg.get("tool_calls"))
            and (msg.get("content") is None or isinstance(msg["content"], str)), "invalid response")
    return choice


def answer_result(choice, path):
    """Classify the terminal turn without consulting the reference answers."""
    if choice["finish_reason"] == "length":
        return "truncated", None
    if choice["finish_reason"] != "stop" or choice["message"].get("tool_calls"):
        return "incomplete_answer", None
    if not (choice["message"]["content"] or "").strip():
        return "empty_answer", None
    answer = _read_answer(path)
    return ("invalid_answer" if answer is None else None), answer


def _recorded_answer(root, log, public):
    record = log["record"]
    calls = record["calls"]
    require(log["tool_status"] != "error" and len(calls) == 1 + (log["tool_status"] == "ok"),
            "missing or extra response")
    question = {"role": "user", "content": request_text(public, log["task"])}
    for i, call in enumerate(calls):
        keys(call, "request response")
        messages = call["request"].get("messages")
        require(isinstance(messages, list) and messages[:1] == [question], "wrong question in request")
        reply = call["response"]
        choice = response_choice(reply)
        usage = reply.get("usage")
        require(isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0
                for k in ("prompt_tokens", "completion_tokens"))
                and (record["kind"] != "live" or usage["prompt_tokens"] > 0), "invalid usage")
        if i == 0 and len(calls) == 2:
            require(choice["finish_reason"] == "tool_calls" and choice["message"].get("tool_calls"),
                    "missing tool request")
    content = choice["message"].get("content")
    ref = log["response"]
    name = f"answers/{log['task']}-{log['mode']}.json"
    path = None
    if content is None:
        require(ref is None and not (root / name).exists(), "unexpected answer file")
    else:
        keys(ref, "path sha256")
        require(ref["path"] == name and ref["sha256"] == digest(content.encode()),
                "answer conflicts with recorded response")
        # Only an explicitly empty, hash-bound assistant string can justify a zero-byte file.
        path = checked(root, name, ref["sha256"]) if content == "" else proof(root, ref)
        require(path == root.resolve() / name, "redirected answer")
    failure, answer = answer_result(choice, path)
    require(log["failure"] == failure and log["status"] == ("error" if failure else "ok"),
            "response and recorded outcome disagree")
    return answer


def score(path):
    trial = read_json(path)
    keys(trial, "protocol_sha256 vendor model host budget_micro_cny runs")
    public, truth, frozen = _protocol()
    protocol = digest(_encode(frozen))
    require(trial["protocol_sha256"] == protocol, "评测版本或题目不符")
    require(digest((path.parent / "protocol.json").read_bytes()) == protocol, "协议文件已变化")
    for name, raw in public.items():
        require((path.parent / "questions" / name).read_bytes() == raw, f"题目已变化 {name}")
    for key in ("vendor", "model", "host"):
        token(trial[key])
    budget = trial["budget_micro_cny"]
    require(type(budget) is int and budget >= 0, "预算须为非负整数微元")
    require(isinstance(trial["runs"], list), "缺少运行记录")
    missing = {(task, mode) for task in truth for mode in MODES}
    details = []
    kinds = set()
    for run in trial["runs"]:
        keys(run, "task mode log")
        task, mode = run["task"], run["mode"]
        require((task, mode) in missing, "重复或未知的题目/模式")
        missing.remove((task, mode))
        log = read_json(proof(path.parent, run["log"]))
        keys(log, "protocol_sha256 vendor model host task mode time elapsed_ms fee_micro_cny "
                  "status tool_status response failure" + (" record" if "record" in log else ""))
        kind = "manual"
        if "record" in log:
            record = log["record"]
            keys(record, "kind calls tool_receipt rates_micro_per_token ceiling_micro_cny context_limit")
            kind = record["kind"]
            require(kind in ("live", "mock") and isinstance(record["calls"], list)
                    and (kind == "mock") == (trial["host"] == "local-mock")
                    and (log["tool_status"] == "ok") == (record["tool_receipt"] is not None)
                    and all(isinstance(c, dict) and isinstance(c.get("request"), dict)
                            and c["request"].get("model") == log["model"]
                            and (mode != "without_tool" or "tools" not in c["request"])
                            for c in record["calls"]),
                    "运行器模式或工具回执不匹配")
        kinds.add(kind)
        require(all(log[k] == trial[k] for k in ("protocol_sha256", "vendor", "model", "host"))
                and log["task"] == task and log["mode"] == mode, "运行凭据与本次评测不匹配")
        require(isinstance(log["time"], str), "时间必须包含时区")
        timestamp(log["time"])
        for k in ("fee_micro_cny", "elapsed_ms"):
            if (k == "fee_micro_cny" and log[k] is None and kind == "live"
                    and log["status"] in ("error", "timeout") and log["failure"] == "transport_or_usage"):
                continue
            require(type(log[k]) is int and log[k] >= 0, f"{k} 无效")
        status, tool = log["status"], log["tool_status"]
        require(status in ("ok", "timeout", "error"), "调用状态无效")
        require(tool in ("unused", "ok", "error") and (mode == "with_tool" or tool == "unused"),
                "无工具组混入工具调用或状态无效")
        if status == "ok" or log["failure"] in ANSWER_FAILURES:
            if kind == "manual":
                require(status == "ok" and log["failure"] is None, "缺少原始响应或成功记录包含失败原因")
                answer = _read_answer(proof(path.parent, log["response"]))
            else:
                answer = _recorded_answer(path.parent, log, public)
            if answer is None:
                verdict = log["failure"] or "invalid_answer"
            else:
                verdict = "correct" if answer == truth[task] else "wrong"
        else:
            require(log["response"] is None and isinstance(log["failure"], str)
                    and log["failure"].strip(), "失败记录必须保留原因")
            verdict = status
        details.append({**run, "api_ok": status == "ok", "tool_status": tool, "verdict": verdict,
                        "failure": log["failure"], "elapsed_ms": log["elapsed_ms"],
                        "fee_micro_cny": log["fee_micro_cny"]})
    require(not missing, "缺少配对运行，超时和错误也须计入")
    require(len(kinds) == 1, "不同来源的运行不可混合")
    summary = {}
    for mode in MODES:
        rows = [r for r in details if r["mode"] == mode]
        costs = [r["fee_micro_cny"] for r in rows]
        summary[mode] = {
            "n": len(rows), "api_success_rate": sum(r["api_ok"] for r in rows) / len(rows),
            "tool_successes": sum(r["tool_status"] == "ok" for r in rows),
            "accuracy": sum(r["verdict"] == "correct" for r in rows) / len(rows),
            "elapsed_ms": sum(r["elapsed_ms"] for r in rows),
            "fee_micro_cny": sum(costs) if None not in costs else None,
        }
    fees = [s["fee_micro_cny"] for s in summary.values()]
    spent = sum(fees) if None not in fees else None
    delta = summary["with_tool"]["accuracy"] - summary["without_tool"]["accuracy"]
    return {**trial, "runner_kind": kinds.pop(), "cohort": frozen["cohort"], "runs": details, "summary": summary,
            "tool_access_gain_pp": round(100 * delta, 2), "total_micro_cny": spent,
            "over_budget": spent > budget if spent is not None else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", type=Path, help="新目录，生成题面并自检")
    mode.add_argument("--score", type=Path, help="评估一组带本地回执的配对回答")
    args = parser.parse_args()
    try:
        report = prepare(args.prepare) if args.prepare else score(args.score)
    except (TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
