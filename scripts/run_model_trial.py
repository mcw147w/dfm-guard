"""One paired public-development trial. Dry run by default, never discover credentials."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
import os
from pathlib import Path
import re
import tempfile
from http.client import HTTPException
import time
from urllib import request
from urllib.parse import unquote, urlsplit

import model_trial as trial
from dfm_agent import mcp_server
from dfm_evidence import digest, read_json, require, token, unique


class SnapshotChanged(RuntimeError):
    pass


def guard(*values):
    for value in values:
        require(not re.search("anthropic|claude", unquote(value or ""), re.I),
                "MITNC-1.0 excludes this vendor, model or endpoint")


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--prepared", type=Path, required=True)
    p.add_argument("--out", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--local-port", type=int, help="Real local inference via llama.cpp on 127.0.0.1, no API key")
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--mock-runner", "--mock", action="store_true")
    for k in ("vendor", "model", "base-url"):
        p.add_argument("--" + k, action="append")
    p.add_argument("--api-key-env", default="DFM_TRIAL_API_KEY")
    p.add_argument("--max-budget-cny", type=Decimal)
    p.add_argument("--input-micro-per-token", type=Decimal)
    p.add_argument("--output-micro-per-token", type=Decimal)
    p.add_argument("--context-limit", type=int, help="Provider's maximum billable input tokens per call")
    p.add_argument("--max-tokens", type=int, default=1024)
    args = p.parse_args(argv)
    for attr in ("vendor", "model", "base_url"):
        values = getattr(args, attr) or []
        guard(*values)
        require(len(values) <= 1, "duplicate vendor, model or base URL")
        setattr(args, attr, values[0] if values else "")
    return args


def _charge(inp, out, rates):
    return int((inp * rates[0] + out * rates[1]).to_integral_value(rounding=ROUND_CEILING))


class Budget:
    """Reserve the entire contractual per-call ceiling, including a possible second turn."""
    def __init__(self, args):
        self.live = args.live or args.local_port is not None
        self.stopped = False
        self.spent = self.limit = self.ceiling = 0
        self.rates = (Decimal(0), Decimal(0))
        self.input_cap = self.output_cap = 0
        if not self.live:
            return
        if args.local_port is not None:
            require(1024 <= args.local_port <= 65535 and not args.base_url
                    and not any(x is not None for x in (args.max_budget_cny, args.input_micro_per_token,
                                                        args.output_micro_per_token))
                    and 0 < args.max_tokens <= (args.context_limit or 0) <= 1_000_000,
                    "local mode requires a port, context limit and no external URL or rates")
            self.input_cap, self.output_cap = args.context_limit, args.max_tokens
            return
        rates = (args.input_micro_per_token, args.output_micro_per_token)
        require(all(x is not None and x.is_finite() and 0 < x <= 10**9
                    for x in (*rates, args.max_budget_cny)), "positive finite budget and token rates required")
        limit = args.max_budget_cny * 1_000_000
        require(limit == int(limit) and 0 < (args.context_limit or 0) <= 10**9
                and 0 < args.max_tokens <= args.context_limit, "invalid micro-CNY budget or token caps")
        self.limit, self.rates = int(limit), rates
        self.input_cap, self.output_cap = args.context_limit, args.max_tokens
        self.ceiling = _charge(self.input_cap, self.output_cap, rates)
        require(self.ceiling <= self.limit, "budget below worst-case cost of one call")

    def reserve(self):
        if self.stopped or self.spent + self.ceiling > self.limit:
            self.stopped = True
            raise RuntimeError("budget circuit open")
        self.spent += self.ceiling

    def settle(self, usage):
        inp, out = usage["prompt_tokens"], usage["completion_tokens"]
        require(all(type(n) is int and n >= 0 for n in (inp, out))
                and (not self.live or inp > 0), "missing usage")
        fee = _charge(inp, out, self.rates)
        self.spent += fee - self.ceiling
        if inp > self.input_cap or out > self.output_cap:
            self.stopped = True
        return fee


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(endpoint, body, secret):
    headers = {"Content-Type": "application/json"}
    if secret is None:
        require(re.fullmatch(r"http://127\.0\.0\.1:[0-9]+/v1/chat/completions", endpoint),
                "local inference requires loopback")
    else:
        headers["Authorization"] = "Bearer " + secret
    req = request.Request(endpoint, data=trial._encode(body), headers=headers)
    opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=90) as stream:
        raw = stream.read(4_000_001)
    require(len(raw) <= 4_000_000, "oversized response")
    response = json.loads(raw, object_pairs_hook=unique)
    text = trial._encode(response).decode()
    require((secret is None or secret not in text)
            and not re.search(r'(?i)"(authorization|api[_-]?key|cookie)"\s*:|Bearer\s+', text),
            "unsafe response")
    return response


def _arguments(task):
    return {"geometry_path": task + ".json", "profile": "jlc_default", "apply_fixes": True}


def _request(public, model, task, mode, cap):
    text = trial.request_text(public, task)
    body = dict(model=model, messages=[dict(role="user", content=text)], max_tokens=cap)
    if mode == "with_tool":
        args = _arguments(task)
        params = dict(type="object", additionalProperties=False, required=list(args),
                      properties={k: {"type": "boolean" if k == "apply_fixes" else "string",
                                      "enum": [v]} for k, v in args.items()})
        body["tools"] = [dict(type="function", function=dict(name="dfm_scan", parameters=params))]
    return body


def _mcp(call, task, public):
    fn = call["function"]
    args = json.loads(fn["arguments"], object_pairs_hook=unique)
    require(call["type"] == "function" and fn["name"] == "dfm_scan"
            and isinstance(call["id"], str) and call["id"]
            and args == _arguments(task) and args["apply_fixes"] is True, "unexpected tool or arguments")
    name = task + ".json"
    with tempfile.TemporaryDirectory() as temp:
        snapshot = Path(temp) / name
        snapshot.write_bytes(public[name])
        # Never pass through a model-supplied path or any output options.
        reply = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "dfm_scan", "arguments": {**_arguments(task), "geometry_path": str(snapshot)}}})
        if snapshot.read_bytes() != public[name] or list(Path(temp).iterdir()) != [snapshot]:
            raise SnapshotChanged("isolated snapshot changed")
        result = reply["result"]
        require(result["isError"] is False, "scan failed")
        data = json.loads(result["content"][0]["text"])
        # Only the public task's summaries are needed. Exclude paths and diagnostic metadata.
        return dict(before=data["before"]["summary"], after=data["after"]["summary"],
                    applied=data["summary"]["applied"], input_sha256=digest(public[name]), unchanged=True)


def _mock(body, task):
    # A deliberately naive baseline, never read expected answers.
    msg = {"role": "assistant", "content": None}
    if "tools" in body:
        msg["tool_calls"] = [dict(id="offline", type="function", function={
            "name": "dfm_scan", "arguments": json.dumps(_arguments(task))})]
    elif body["messages"][-1]["role"] == "tool":
        d = json.loads(body["messages"][-1]["content"])
        msg["content"] = json.dumps(dict(fatal=d["before"]["fatal"], rules=sorted(d["before"]["by_rule"]),
                                         applied=d["applied"], after_fatal=d["after"]["fatal"],
                                         after_total=d["after"]["total"]))
    else:
        msg["content"] = json.dumps(dict(fatal=0, rules=[], applied=0, after_fatal=0, after_total=0))
    finish = "tool_calls" if msg.get("tool_calls") else "stop"
    return dict(choices=[{"message": msg, "finish_reason": finish}], usage=dict(prompt_tokens=0, completion_tokens=0))


def _write(root, name, raw):
    with (root / name).open("xb") as out:
        out.write(raw)
    return {"path": name, "sha256": digest(raw)}


def _one(meta, task, mode, public, root, budget, send, cap):
    started = time.monotonic()
    record = dict(kind="live" if budget.live else "mock", calls=[], tool_receipt=None,
                  rates_micro_per_token=list(map(str, budget.rates)), ceiling_micro_cny=budget.ceiling,
                  context_limit=budget.input_cap)
    log = dict(**meta, task=task, mode=mode, time=datetime.now(timezone.utc).isoformat(),
               fee_micro_cny=0, status="error", failure=None, tool_status="unused", response=None,
               record=record)
    body = _request(public, meta["model"], task, mode, cap)
    stage = "budget"
    try:
        for turn in range(2):
            stage = "budget"
            budget.reserve()
            stage = "transport_or_usage"
            exchange = {"request": body, "response": None}
            record["calls"].append(exchange)
            reply = send(body, task)
            exchange["response"] = reply
            fee = budget.settle(reply["usage"])
            log["fee_micro_cny"] += fee
            stage = "response"
            require(not budget.stopped, "token cap exceeded")
            try:
                guard(reply.get("model"))
            except ValueError:
                budget.stopped = True
                raise
            choice = trial.response_choice(reply)
            msg = choice["message"]
            calls = msg.get("tool_calls")
            if not calls or choice["finish_reason"] != "tool_calls":
                name = f"answers/{task}-{mode}.json"
                if msg.get("content") is not None:
                    log["response"] = _write(root, name, msg["content"].encode())
                log["failure"], _ = trial.answer_result(choice, root / name)
                if log["failure"] is None:
                    log["status"] = "ok"
                break
            stage = "tool"
            require(mode == "with_tool" and turn == 0 and len(calls) == 1, "tool not permitted")
            log["tool_status"] = "error"
            data = _mcp(calls[0], task, public)
            record["tool_receipt"] = data
            log["tool_status"] = "ok"
            body = dict(model=meta["model"], max_tokens=cap, messages=[*body["messages"], msg,
                        dict(role="tool", tool_call_id=calls[0]["id"], content=json.dumps(data))])
    except SnapshotChanged:
        raise
    except (ValueError, TypeError, KeyError, IndexError, OSError, RuntimeError, HTTPException, AttributeError) as exc:
        if stage == "transport_or_usage":
            budget.stopped = True
            log["fee_micro_cny"] = None
        log["status"] = "timeout" if isinstance(exc, TimeoutError) else "error"
        log["failure"] = stage  # Do not log URLs, credentials, server exceptions or local paths.
    log["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return _write(root, f"runs/{task}-{mode}.log.json", trial._encode(log))


def run(args):
    guard(args.vendor, args.model, args.base_url)
    budget = Budget(args)
    if args.local_port is not None:
        token(args.model)
        token(args.vendor)
        require(args.vendor.lower() != "mock", "reserved vendor")
        vendor, model, host = args.vendor, args.model, "llama.cpp-loopback"
        endpoint = f"http://127.0.0.1:{args.local_port}/v1/chat/completions"

        def send(body, task):
            # The same response grammar is used in both arms. No expected values
            # are transmitted. The tool arm measures required, not optional, use.
            body.update(temperature=0, seed=42, stream=False)
            if "tools" in body:
                body["tool_choice"] = "required"
            else:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "panel_answer", "schema": trial.SCHEMA}}
            reply = _post(endpoint, body, None)
            require(reply.get("model") == model, "local model alias mismatch")
            return reply
    elif args.live:
        require(args.vendor != "mock", "reserved vendor")
        token(args.model)
        token(args.vendor)
        url = urlsplit(args.base_url)
        require(url.scheme == "https" and url.hostname and url.netloc == url.hostname
                and not url.query and not url.fragment and re.fullmatch(r"[/a-zA-Z0-9._-]*", url.path),
                "HTTPS base URL without credentials or query required")
        require(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", args.api_key_env), "invalid key variable")
        key = os.environ.get(args.api_key_env)
        require(key and key.isascii() and not any(c.isspace() for c in key), "API key unavailable")
        endpoint = args.base_url.rstrip("/") + "/chat/completions"
        vendor, model, host = args.vendor, args.model, url.hostname
        require(all(key not in s for s in (vendor, model, endpoint)), "invalid endpoint metadata")

        def send(body, task):
            return _post(endpoint, body, key)
    else:
        vendor, model, host, send = "mock", "offline-fixture", "local-mock", _mock
    public, _, frozen = trial._protocol()
    raw = trial._encode(frozen)
    prepared = args.prepared
    def unchanged():
        require((prepared / "protocol.json").read_bytes() == raw and all(
            (prepared / "questions" / name).read_bytes() == data for name, data in public.items()),
            "prepared protocol or public questions changed")

    unchanged()
    if not (budget.live or args.mock_runner):
        return dict(kind="dry_run", tasks=3, paired_runs=6, model_calls=0)
    root = args.out
    require(root and not root.resolve().is_relative_to(prepared.resolve()), "use a separate new --out")
    root.mkdir(parents=True, exist_ok=False)
    for folder in ("questions", "answers", "runs"):
        (root / folder).mkdir()
    _write(root, "protocol.json", raw)
    for name, data in public.items():
        _write(root, "questions/" + name, data)
    meta = dict(protocol_sha256=digest(raw), vendor=vendor, model=model, host=host)
    runs = []
    for task_id in range(1, len(trial.CASES) + 1):
        for mode in trial.MODES:
            task = f"Q{task_id}"
            ref = _one(meta, task, mode, public, root, budget, send, args.max_tokens)
            unchanged()
            runs.append(dict(task=task, mode=mode, log=ref))
    manifest = dict(**meta, budget_micro_cny=budget.limit, runs=runs)
    ref = _write(root, "trial.json", trial._encode(manifest))
    return dict(kind="live" if budget.live else "mock", trial=ref, stopped=budget.stopped,
                model_calls=sum(len(read_json(root / r["log"]["path"])["record"]["calls"])
                                for r in runs) if budget.live else 0)


def main(argv=None):
    try:
        result = run(parse(argv))
    except (OSError, ValueError, ArithmeticError, TypeError, SnapshotChanged):
        raise SystemExit("Trial stopped. Check MITNC-1.0, inputs, endpoint, key and budget.") from None
    print(json.dumps(result))
    return int(result.get("stopped", False))


if __name__ == "__main__":
    raise SystemExit(main())
