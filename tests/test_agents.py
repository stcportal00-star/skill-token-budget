import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "token-budget", "scripts"))
import agents  # noqa: E402

TS = "2026-11-20T10:00:00+00:00"


def row(agent, rid, out=1000, cr=0, inp=1000):
    return json.dumps({"type": "assistant", "timestamp": TS, "requestId": rid, "sessionId": "SESS", "isSidechain": True,
                       "agentId": agent, "message": {"model": "claude-sonnet-5-5", "usage": {
                           "input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr, "cache_creation_input_tokens": 0}}})


class AgentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proj = os.path.join(self.tmp, "projects", "proj")
        self.sub = os.path.join(self.proj, "SESS", "subagents")
        os.makedirs(self.sub)
        open(os.path.join(self.proj, "SESS.jsonl"), "w").close()
        self.policy = os.path.join(self.tmp, "policy.json")

    def add_agent(self, aid, atype, n, finished=True):
        with open(os.path.join(self.sub, "agent-%s.jsonl" % aid), "w", encoding="utf8") as f:
            f.write("\n".join(row(aid, "%s-%d" % (aid, i)) for i in range(n)) + "\n")
        with open(os.path.join(self.sub, "agent-%s.meta.json" % aid), "w", encoding="utf8") as f:
            json.dump({"agentType": atype, "spawnDepth": 1, "finished": finished, "description": "PRIVATE TEXT"}, f)

    def pol(self, **kw):
        with open(self.policy, "w", encoding="utf8") as f:
            json.dump(kw, f)

    def hook(self, ev):
        buf = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(ev))), redirect_stdout(buf):
            agents.main(["--root", os.path.join(self.tmp, "projects"), "hook", "--policy", self.policy])
        return json.loads(buf.getvalue())

    def pre(self, **ti):
        return {"hook_event_name": "PreToolUse", "tool_name": "Agent", "session_id": "SESS",
                "transcript_path": os.path.join(self.proj, "SESS.jsonl"), "tool_input": dict({"subagent_type": "Explore"}, **ti)}

    def test_runs_grouped_by_type_with_cost(self):
        self.add_agent("a1", "Explore", 3)
        runs = agents.session_runs(os.path.join(self.proj, "SESS"), agents.ur.load_prices(None))
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["type"], "Explore")
        self.assertEqual(runs[0]["requests"], 3)
        self.assertAlmostEqual(runs[0]["cost"], 3 * (1000 * 2 + 1000 * 10) / 1e6, places=6)

    def test_warn_mode_never_blocks(self):
        for i in range(3):
            self.add_agent("a%d" % i, "Explore", 1)
        self.pol(mode="warn", max_runs_per_session=2)
        out = self.hook(self.pre())["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", out)
        self.assertIn("WARNING", out["additionalContext"])

    def test_block_mode_denies_over_limit(self):
        for i in range(3):
            self.add_agent("a%d" % i, "Explore", 1)
        self.pol(mode="block", max_runs_per_session=2)
        out = self.hook(self.pre())["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("limit 2", out["permissionDecisionReason"])

    def test_within_budget_allows_with_note(self):
        self.pol(mode="block", max_runs_per_session=5)
        out = self.hook(self.pre())["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", out)
        self.assertIn("0 runs", out["additionalContext"])

    def test_downshift_model_is_opt_in_and_keeps_input(self):
        self.pol(downshift_model={"Explore": "haiku"})
        out = self.hook(self.pre(prompt="p"))["hookSpecificOutput"]
        self.assertEqual(out["updatedInput"], {"subagent_type": "Explore", "prompt": "p", "model": "haiku"})
        out2 = self.hook(self.pre(prompt="p", model="opus"))["hookSpecificOutput"]
        self.assertNotIn("updatedInput", out2)

    def test_subagent_start_gives_budget_and_self_command(self):
        self.pol(max_cost_per_run_usd={"Explore": 1.5})
        out = self.hook({"hook_event_name": "SubagentStart", "session_id": "SESS", "agent_id": "a9", "agent_type": "Explore"})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("$1.50", ctx)
        self.assertIn("self --session SESS --agent a9", ctx)

    def test_self_reports_spend_and_advice(self):
        self.add_agent("a1", "Explore", 100)  # about $1.20
        self.pol(max_cost_per_run_usd={"Explore": 1.0})
        buf = io.StringIO()
        with redirect_stdout(buf):
            agents.main(["--root", os.path.join(self.tmp, "projects"), "self", "--session", "SESS", "--agent", "a1", "--policy", self.policy])
        res = json.loads(buf.getvalue())
        self.assertIn("OVER", res["advice"])

    def test_self_missing_is_reported(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = agents.main(["--root", os.path.join(self.tmp, "projects"), "self", "--session", "SESS", "--agent", "nope"])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(buf.getvalue())["status"], "MISSING")

    def test_hook_fails_open_on_garbage(self):
        buf = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("not json")), redirect_stdout(buf), mock.patch("sys.stderr", io.StringIO()):
            rc = agents.main(["hook", "--policy", self.policy])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), {})

    def test_policy_derived_needs_enough_runs(self):
        runs = [{"type": "X", "cost": float(i), "session": "s%d" % i} for i in range(12)] + [{"type": "Y", "cost": 1.0, "session": "s0"}]
        pol = agents.derive_policy(runs)
        self.assertEqual(pol["max_cost_per_run_usd"]["Y"], "MISSING")
        self.assertIsInstance(pol["max_cost_per_run_usd"]["X"], float)
        self.assertEqual(pol["mode"], "warn")


if __name__ == "__main__":
    unittest.main()
