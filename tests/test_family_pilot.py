import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools", "family_pilot"))
import gen  # noqa: E402
import pilot  # noqa: E402
import runner_ollama as RO  # noqa: E402
import score  # noqa: E402
import stats  # noqa: E402


class GeneratorTests(unittest.TestCase):
    def test_instances_are_deterministic_and_equal_in_size(self):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        gen.make_instances(a, "investigate", [1, 2, 3])
        gen.make_instances(b, "investigate", [1, 2, 3])
        self.assertEqual(open(os.path.join(a, "investigate-2", "m03.py")).read(), open(os.path.join(b, "investigate-2", "m03.py")).read())
        sizes = [gen.size_tokens(os.path.join(a, "investigate-%d" % s)) for s in (1, 2, 3)]
        self.assertLess(max(sizes) - min(sizes), 0.1 * max(sizes))
        fsizes = []
        gen.make_instances(a, "fix", [1, 2, 3])
        fsizes = [gen.size_tokens(os.path.join(a, "fix-%d" % s)) for s in (1, 2, 3)]
        self.assertLess(max(fsizes) - min(fsizes), 0.1 * max(fsizes))

    def test_question_contains_no_example_answer(self):
        d = tempfile.mkdtemp()
        inst = gen.make_investigate(os.path.join(d, "i"), 9)
        self.assertNotIn("123", inst["question"])
        self.assertNotIn("mNN", inst["question"])

    def test_filler_grows_every_instance_by_the_same_amount(self):
        d = tempfile.mkdtemp()
        small = [gen.size_tokens(gen.make_investigate(os.path.join(d, "s%d" % s), s)["root"]) for s in (1, 2)]
        big = [gen.size_tokens(gen.make_investigate(os.path.join(d, "b%d" % s), s, filler=40)["root"]) for s in (1, 2)]
        self.assertGreater(min(big), 2 * max(small))
        self.assertLess(abs(big[0] - big[1]), 0.1 * max(big))

    def test_planted_facts_make_the_expected_answer_correct(self):
        d = tempfile.mkdtemp()
        inst = gen.make_investigate(os.path.join(d, "i"), 5)
        mod = inst["expected"]["module"]
        self.assertIn("_total", open(os.path.join(d, "i", mod + ".py")).read())
        self.assertTrue(score.score_investigate(json.dumps(inst["expected"]), inst["expected"])["ok"])
        self.assertFalse(score.score_investigate('{"module": "m99", "value": 1}', inst["expected"])["ok"])
        alt = dict(inst["expected"], module=inst["expected"]["module"] + ".py")
        self.assertTrue(score.score_investigate(json.dumps(alt), inst["expected"])["ok"])  # a file extension is not a wrong answer
        self.assertFalse(score.score_investigate("no idea", inst["expected"])["parsed"])

    def test_fix_family_fails_before_and_passes_after_the_one_planted_bug_is_fixed(self):
        d = tempfile.mkdtemp()
        inst = gen.make_fix(os.path.join(d, "f"), 4)
        self.assertFalse(score.score_fix(inst["root"])["ok"])
        bug = inst["expected"]["bug_module"]
        p = os.path.join(inst["root"], "pkg", "mod%d.py" % bug)
        src = open(p).read()
        import re
        k = int(re.search(r"values\[:(\d+)\]", src).group(1))
        open(p, "w").write(src.replace("values[:%d]" % k, "values[:%d]" % (k + 1)))
        self.assertTrue(score.score_fix(inst["root"])["ok"])


class RunnerTests(unittest.TestCase):
    def test_sandbox_blocks_path_escape(self):
        d = tempfile.mkdtemp()
        self.assertIn("tool error", RO.run_tool(d, "read_file", {"path": "../outside.txt"}))

    def test_agent_loop_with_a_fake_model_records_tokens_and_equivalent_cost(self):
        d = tempfile.mkdtemp()
        inst = gen.make_investigate(os.path.join(d, "i"), 3)
        script = [{"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "list_dir", "arguments": {"path": "."}}}]}, "prompt_eval_count": 500, "eval_count": 20},
                  {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "m01.py"}}}]}, "prompt_eval_count": 700, "eval_count": 25},
                  {"message": {"role": "assistant", "content": json.dumps(inst["expected"])}, "prompt_eval_count": 1500, "eval_count": 30}]
        it = iter(script)
        res = RO.run_agent("fake", inst["root"], inst["question"], chat=lambda m, msgs: next(it))
        self.assertEqual((res["requests"], res["tool_calls"]), (3, 2))
        self.assertEqual(res["peak_context"], 1500)
        self.assertGreater(res["equiv_cost"], 0)
        self.assertTrue(score.score_investigate(res["answer"], inst["expected"])["ok"])

    def test_equivalent_cost_reads_the_previous_context_cheaply(self):
        price = {"in": 2.0, "out": 10.0, "cache_read_x": 0.05, "write_5m_x": 1.25}
        cached = RO.equivalent_cost([{"prompt": 1000, "output": 0}, {"prompt": 2000, "output": 0}], price)
        uncached = (1000 * 2.0 * 1.25 + 2000 * 2.0 * 1.25) / 1e6
        self.assertLess(cached, uncached)

    def test_pilot_refuses_a_sandbox_inside_the_repo(self):
        repo = os.path.abspath(os.path.join(HERE, ".."))
        with self.assertRaises(SystemExit):
            pilot.main(["--sandbox", os.path.join(repo, "tmp-sandbox"), "--out", os.path.join(tempfile.mkdtemp(), "o.json")])

    def test_pilot_driver_with_fake_runner_scores_and_summarises(self):
        d = tempfile.mkdtemp()
        inst = gen.make_investigate(os.path.join(d, "i"), 8)

        def fake(model, root, task):
            return {"requests": 3, "tool_calls": 2, "answer": json.dumps(inst["expected"]), "seconds": 1, "per_request": [], "prompt_tokens_total": 100,
                    "output_tokens_total": 10, "peak_context": 50, "equiv_cost": 0.01}
        r = pilot.run_one(inst, "fake", runner=fake)
        self.assertTrue(r["ok"])
        self.assertEqual(r["family"], "investigate")


class StatsTests(unittest.TestCase):
    def test_pairs_needed_matches_the_hand_calculation(self):
        self.assertAlmostEqual(stats.pairs_needed(0.5), (2.8 * 0.5 * math.sqrt(2) / math.log(1 / 0.7)) ** 2)
        self.assertGreater(stats.pairs_needed(0.8), stats.pairs_needed(0.5))
        self.assertLess(stats.pairs_needed(0.3), 12)

    def test_summary_spread_and_drift(self):
        runs = [{"family": "a", "order": i, "equiv_cost": c, "ok": True, "requests": 5} for i, c in enumerate([1.0, 1.2, 0.9, 1.1, 1.0, 1.3])]
        s = stats.summarise(runs)["a"]
        self.assertEqual(s["n"], 6)
        self.assertLess(s["sd_log_cost"], 0.3)
        self.assertLessEqual(s["sd_80pct_interval"][0], s["sd_log_cost"] + 0.05)
        runs2 = [{"family": "b", "order": i, "equiv_cost": 1.0 * (1.3 ** i), "ok": True, "requests": 5} for i in range(6)]
        s2 = stats.summarise(runs2)["b"]
        self.assertGreater(s2["drift_slope_per_run"], 0.2)
        self.assertGreater(s2["drift_share_of_variance"], 0.9)

    def test_stopping_rule(self):
        self.assertTrue(stats.should_stop((0.9, 1.2), 100, 1)[0])  # clearly too high
        self.assertTrue(stats.should_stop((0.45, 0.50), 100, 1)[0])  # tight
        self.assertFalse(stats.should_stop((0.2, 0.9), 100, 1)[0])
        self.assertEqual(stats.should_stop((0.2, 0.9), 0.5, 1)[1], "budget reached")

    def test_family_is_invalid_for_the_context_lever_when_context_stays_small(self):
        runs = [{"family": "a", "order": i, "equiv_cost": 1.0 + 0.1 * i, "ok": True, "requests": 5, "peak_context": 2000} for i in range(5)]
        s = stats.summarise(runs, min_peak_context=8000)["a"]
        self.assertFalse(s["family_valid_for_context_lever"])
        self.assertEqual(s["context_exercised_share"], 0.0)
        big = [dict(r, peak_context=20000) for r in runs]
        self.assertTrue(stats.summarise(big, min_peak_context=8000)["a"]["family_valid_for_context_lever"])

    def test_too_few_runs_are_reported_not_summarised(self):
        s = stats.summarise([{"family": "a", "order": 0, "equiv_cost": 1.0, "ok": True, "requests": 2}])["a"]
        self.assertIn("note", s)


if __name__ == "__main__":
    unittest.main()
