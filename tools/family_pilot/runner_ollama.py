"""A minimal agent loop on a LOCAL Ollama model (free). Used to dry-run the pilot harness, not to estimate Claude's cost.

Records, per run: requests, prompt and output tokens per request, tool calls, wall time, the answer, and an EQUIVALENT cost: the same token flow priced at the
list prices in prices.json assuming perfect prefix caching (read what the previous request already held, write the rest). The equivalent cost describes this
local model's behaviour on this task; it does not transfer to Claude.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "skills", "token-budget", "scripts"))
import usage_report as ur  # noqa: E402

OLLAMA = "http://127.0.0.1:11434/api/chat"
SYSTEM = ("You are a careful coding agent working in one folder. Use the tools to read files and run tests; do not guess. "
          "Keep replies short. When the task is finished, reply with the final answer only.")
TOOLS = [
    {"type": "function", "function": {"name": "list_dir", "description": "List files in a folder", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read a text file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "grep", "description": "Search for a regex in all files; returns file:line:text", "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Replace a file with new full content", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "run_tests", "description": "Run the unit tests of this folder", "parameters": {"type": "object", "properties": {}}}},
]


def safe(root, rel):
    p = os.path.abspath(os.path.join(root, rel))
    if not p.startswith(os.path.abspath(root) + os.sep) and p != os.path.abspath(root):
        raise ValueError("path outside the sandbox")
    return p


def run_tool(root, name, args):
    try:
        if name == "list_dir":
            return "\n".join(sorted(os.listdir(safe(root, args.get("path", ".")))))
        if name == "read_file":
            with open(safe(root, args["path"]), encoding="utf8") as f:
                return f.read()[:6000]
        if name == "grep":
            import re
            rx = re.compile(args["pattern"])
            hits = []
            for d, _, fs in os.walk(root):
                for fn in sorted(fs):
                    if fn.endswith(".py"):
                        p = os.path.join(d, fn)
                        for i, line in enumerate(open(p, encoding="utf8"), 1):
                            if rx.search(line):
                                hits.append("%s:%d:%s" % (os.path.relpath(p, root), i, line.rstrip()))
            return "\n".join(hits[:40]) or "no matches"
        if name == "write_file":
            with open(safe(root, args["path"]), "w", encoding="utf8", newline="\n") as f:
                f.write(args["content"])
            return "written"
        if name == "run_tests":
            p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=root, capture_output=True, text=True, timeout=120)
            return (p.stdout + p.stderr)[-2500:]
    except Exception as e:  # noqa: BLE001
        return "tool error: %s" % e
    return "unknown tool"


def ollama_chat(model, messages, timeout=1800):
    body = json.dumps({"model": model, "stream": False, "tools": TOOLS, "options": {"temperature": 0, "seed": 7, "num_ctx": 16384, "num_predict": 600},
                       "messages": messages}).encode()
    req = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def equivalent_cost(reqs, price):
    """Price the token flow: each request reads what the previous one held and writes the rest; output at the output price."""
    total, prev = 0.0, 0
    for r in reqs:
        ctx = r["prompt"]
        read = min(prev, ctx)
        write = ctx - read
        total += (read * price["in"] * price["cache_read_x"] + write * price["in"] * price["write_5m_x"] + r["output"] * price["out"]) / 1e6
        prev = ctx + r["output"]
    return total


def run_agent(model, root, task, max_requests=14, max_seconds=1500, chat=ollama_chat, price_model="claude-sonnet-5-5"):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    reqs, calls, answer, t0 = [], 0, "", time.time()
    for _ in range(max_requests):
        if time.time() - t0 > max_seconds:
            break
        resp = chat(model, messages)
        msg = resp.get("message", {})
        reqs.append({"prompt": resp.get("prompt_eval_count", 0), "output": resp.get("eval_count", 0)})
        messages.append(msg)
        tcs = msg.get("tool_calls") or []
        if not tcs:
            answer = msg.get("content", "")
            break
        for tc in tcs:
            fn = tc.get("function", {})
            calls += 1
            messages.append({"role": "tool", "tool_name": fn.get("name"), "content": run_tool(root, fn.get("name"), fn.get("arguments") or {})})
    price = ur.load_prices(None).get(price_model)
    return {"requests": len(reqs), "tool_calls": calls, "answer": answer, "seconds": round(time.time() - t0, 1), "per_request": reqs,
            "prompt_tokens_total": sum(r["prompt"] for r in reqs), "output_tokens_total": sum(r["output"] for r in reqs),
            "peak_context": max([r["prompt"] for r in reqs] or [0]), "equiv_cost": equivalent_cost(reqs, price) if price else None}
