import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "token-budget", "scripts"))
import precision as P  # noqa: E402


class PrecisionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.suite_path = os.path.join(self.tmp, "suite.json")
        P.main(["make", "--seed", "1", "--out", self.suite_path])
        with open(self.suite_path, encoding="utf8") as f:
            self.suite = json.load(f)

    def oracle(self):
        return {t["id"]: json.dumps({"total": t["expected"]} if t["type"] == "arith" else {"ids": t["expected"]}) for t in self.suite["tasks"]}

    def test_reproducible_from_seed(self):
        other = os.path.join(self.tmp, "again.json")
        P.main(["make", "--seed", "1", "--out", other])
        with open(other, encoding="utf8") as f:
            self.assertEqual(json.load(f), self.suite)

    def test_oracle_scores_perfect_and_beats_null(self):
        _, agg = P.score_all(self.suite, self.oracle())
        self.assertEqual(agg["set_tasks"]["f1"], 1.0)
        self.assertEqual(agg["arith_accuracy"]["value"], 1.0)
        self.assertEqual(agg["parse_failure_rate"], 0)
        self.assertLess(agg["null_baseline_all_ids_f1"], 0.9)  # trivial "answer everything" must not look good

    def test_garbage_is_parse_failure_not_silent_zero(self):
        _, agg = P.score_all(self.suite, {t["id"]: "I do not know" for t in self.suite["tasks"]})
        self.assertEqual(agg["parse_failure_rate"], 1.0)
        self.assertEqual(agg["set_tasks"]["recall"], 0.0)

    def test_extra_and_missing_ids_lower_precision_and_recall(self):
        t = next(x for x in self.suite["tasks"] if x["type"] == "filter" and x["expected"])
        ans = {t["id"]: json.dumps({"ids": t["expected"][1:] + ["C-WRONG"]})}
        sc = P.score_task(t, ans[t["id"]])
        self.assertEqual((sc["tp"], sc["fp"], sc["fn"]), (len(t["expected"]) - 1, 1, 1))

    def test_needle_void_codes_are_excluded_from_expected(self):
        t = next(x for x in self.suite["tasks"] if x["type"] == "needle")
        import re
        void = re.findall(r"(REF-[0-9A-F]{6}) - void", t["prompt"])
        self.assertTrue(void)
        for v in void:
            self.assertNotIn(v, t["expected"])

    def test_run_refuses_without_confirmation(self):
        self.assertEqual(P.main(["run", "--suite", self.suite_path]), 2)

    def test_run_uses_model_adapter_and_sums_cost(self):
        fake = lambda prompt, model, budget: ('{"ids": []}', {"cost_usd": 0.01})  # noqa: E731
        with mock.patch.object(P, "ask", fake):
            out = os.path.join(self.tmp, "r.json")
            P.main(["run", "--suite", self.suite_path, "--yes-spend", "--max-budget-usd", "0.05", "--out", out])
        with open(out, encoding="utf8") as f:
            res = json.load(f)
        self.assertLessEqual(res["n_tasks"], 5)          # stops at the budget
        self.assertTrue(res["missing_answers"])           # the rest is MISSING, not scored as zero
        self.assertAlmostEqual(res["cost_usd_total"], 0.05, places=2)


if __name__ == "__main__":
    unittest.main()
