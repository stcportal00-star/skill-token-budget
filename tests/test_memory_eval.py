import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "token-budget", "scripts"))
import memory_eval as M  # noqa: E402


def msgs():
    return [("user", "please fix src/app/main.py and see https://example.com/doc ticket C-0042"),
            ("assistant", "I changed src/app/main.py and committed abc1234def"),
            ("tool", "Edit src/app/main.py"),
            ("user", "also check C-0042 again"),
            ("assistant", "done, commit abc1234def pushed, see PR #17")]


class MemoryEvalTest(unittest.TestCase):
    def test_entities_found(self):
        e = M.entities("see src/app/main.py, ticket C-0042, commit abc1234def, PR #17 and https://example.com/doc")
        for x in ("src/app/main.py", "c-0042", "abc1234def", "#17", "https://example.com/doc"):
            self.assertIn(x, e)

    def test_secrets_are_scrubbed_and_not_entities(self):
        s = "key sk-abcdefghijklmnopqrstuvwxyz123456 and ghp_abcdefghijklmnopqrstuvwxyz0123"
        out = M.scrub(s)
        self.assertNotIn("sk-abc", out)
        self.assertNotIn("ghp_", out)
        self.assertEqual(M.entities(out), set())

    def test_recall_and_fabrication(self):
        good = "Fixed src/app/main.py for C-0042, commit abc1234def, PR #17, see https://example.com/doc"
        s = M.score(good, msgs())
        self.assertEqual(s["recall"], 1.0)
        self.assertEqual(s["fabricated"], 0)
        bad = "Changed src/other/file.py for C-9999"  # invented ids and a path that never appeared
        sb = M.score(bad, msgs())
        self.assertEqual(sb["recall"], 0.0)
        self.assertGreaterEqual(sb["fabricated"], 2)

    def test_no_entities_means_missing_not_zero(self):
        self.assertIsNone(M.score("a summary", [("user", "hello there"), ("assistant", "hi")])["recall"])

    def test_digest_is_bounded_and_scrubbed(self):
        long = [("user", "m%d sk-abcdefghijklmnopqrstuvwxyz123456" % i) for i in range(5000)]
        d = M.digest(long, max_chars=5000)
        self.assertLessEqual(len(d), 5000)
        self.assertNotIn("sk-abc", d)

    def test_baselines_have_requested_length(self):
        last, first = M.baselines([("assistant", "a b c d e f g h"), ("user", "1 2 3 4 5 6")], 4)
        self.assertEqual(last.split(), ["e", "f", "g", "h"])
        self.assertEqual(first.split(), ["1", "2", "3", "4"])

    def test_run_with_fake_summariser_writes_private_files_and_aggregates_only(self):
        d = tempfile.mkdtemp()
        proj = os.path.join(d, "projects", "p")
        os.makedirs(proj)
        lines = []
        for i in range(10):
            lines.append({"type": "user", "timestamp": "2026-11-20T10:%02d:00+00:00" % i, "sessionId": "S", "message": {"content": "task %d on src/a%d.py" % (i, i)}})
            lines.append({"type": "assistant", "timestamp": "2026-11-20T10:%02d:30+00:00" % i, "sessionId": "S", "message": {"content": [{"type": "text", "text": "edited src/a%d.py" % i}]}})
        with open(os.path.join(proj, "S.jsonl"), "w", encoding="utf8") as f:
            f.write("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n")
        M.PRIVATE = os.path.join(d, "private")
        out = os.path.join(d, "agg.json")
        # cmd_run is exercised with an injected summariser: the default one would call the local Ollama

        class A:  # minimal args object
            since = "2026-11-01"; root = os.path.join(d, "projects"); n = 1; seed = 1; min_user_msgs = 8; exclude = None
            words = 100; model = "fake"; num_ctx = 1000; out_json = out
        self.assertEqual(M.cmd_run(A, summarise=lambda text, words: "Did src/a1.py and src/a2.py"), 0)
        agg = json.load(open(out, encoding="utf8"))
        self.assertEqual(agg["sessions_ok"], 1)
        self.assertNotIn("src/a1.py", json.dumps(agg))
        self.assertTrue(any(f.endswith(".md") for r_, _, fs in os.walk(M.PRIVATE) for f in fs))



class FactsBudgetTests(unittest.TestCase):
    def test_recall_at_budget_is_monotonic_and_bounded(self):
        key = {"a.py", "b.py", "c.py", "d.py"}
        ordered = ["a.py", "b.py", "c.py", "d.py"]
        r = [M.recall_at_budget(ordered, key, w) for w in (0, 1, 2, 4, 10)]
        self.assertEqual(r, [0.0, 0.25, 0.5, 1.0, 1.0])
        self.assertIsNone(M.recall_at_budget([], set(), 5))

    def test_ranking_puts_user_and_recent_entities_first(self):
        m = [("user", "fix src/a.py"), ("assistant", "touched src/b.py"), ("assistant", "touched src/b.py"), ("assistant", "done src/b.py"),
             ("assistant", "done src/b.py and src/c.py")]
        ordered = M.ranked_entities(m)
        self.assertIn("src/a.py", ordered)
        self.assertLess(ordered.index("src/b.py"), ordered.index("src/c.py"))


if __name__ == "__main__":
    unittest.main()
