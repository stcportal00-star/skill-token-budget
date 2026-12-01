import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "token-budget", "scripts"))
import usage_report as ur  # noqa: E402


def line(rid, out, model="claude-sonnet-5-5", ts="2026-11-10T10:00:00Z"):
    return json.dumps({"type": "assistant", "requestId": rid, "sessionId": "s1", "timestamp": ts,
                       "message": {"model": model, "usage": {"input_tokens": 10, "output_tokens": out,
                       "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 100,
                       "cache_creation": {"ephemeral_1h_input_tokens": 100}}}})


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        with open(os.path.join(self.d, "a.jsonl"), "w") as f:
            f.write(line("r1", 5) + "\n" + line("r1", 50) + "\n" + line("r2", 7, model="mystery") + "\n")

    def test_dedupe_keeps_largest(self):
        reqs = ur.iter_requests(self.d)
        self.assertEqual(len(reqs), 2)
        self.assertEqual(sorted(r["out"] for r in reqs), [7, 50])

    def test_cost_formula_and_missing(self):
        p = ur.load_prices()
        r = {"model": "claude-sonnet-5-5", "in": 1_000_000, "out": 1_000_000, "cr": 1_000_000, "cw": 1_000_000, "cw1h": 1_000_000}
        self.assertAlmostEqual(ur.cost(r, p), 2 + 10 + 0.1 + 4)  # in + out + read + 1h write
        self.assertIsNone(ur.cost({"model": "mystery", "in": 1, "out": 1, "cr": 0, "cw": 0, "cw1h": 0}, p))

    def test_summary_flags_unpriced(self):
        s = ur.summarize(ur.iter_requests(self.d), ur.load_prices())
        self.assertEqual(s["totals"]["unpriced_requests"], 1)
        self.assertIn("mystery", s["models_without_price_cost_MISSING"])

    def test_window_filter(self):
        from datetime import datetime, timezone
        self.assertEqual(len(ur.iter_requests(self.d, since=datetime(2026, 12, 1, tzinfo=timezone.utc))), 0)


if __name__ == "__main__":
    unittest.main()
