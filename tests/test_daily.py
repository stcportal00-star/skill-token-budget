import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import daily  # noqa: E402


def line(ts, rid, out=100, cr=9000, inp=10, cw=0, side=False, model="claude-sonnet-5-5"):
    return json.dumps({"type": "assistant", "timestamp": ts.astimezone().isoformat(), "requestId": rid, "sessionId": "S-secret",
                       "isSidechain": side, "message": {"model": model, "usage": {
                           "input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}})


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "projects", "p-private-name")
        os.makedirs(self.root)
        self.data = os.path.join(self.tmp, "data")
        daily.DATA = self.data
        daily.PUBLIC = os.path.join(self.tmp, "public")
        daily.tk.GOLD = os.path.join(self.tmp, "no-gold.jsonl")
        self.today = datetime.now().astimezone().date()

    def write_days(self, specs):
        rows = []
        for back, n, kw in specs:
            noon = datetime.combine(self.today - timedelta(days=back), datetime.min.time()).astimezone() + timedelta(hours=12)
            rows += [line(noon + timedelta(seconds=i), "r%d-%d" % (back, i), **kw) for i in range(n)]
        with open(os.path.join(self.root, "t.jsonl"), "w", encoding="utf8") as f:
            f.write("\n".join(rows) + "\n")

    def run_daily(self):
        return daily.main(["--root", os.path.join(self.tmp, "projects"), "--no-push", "--days", "6"])

    def test_benchmark_and_no_private_names(self):
        self.write_days([(b, 40, {}) for b in range(2, 7)] + [(1, 40, {"cr": 100, "out": 900})])
        self.assertEqual(self.run_daily(), 0)
        rev = json.load(open(os.path.join(self.data, "review.json"), encoding="utf8"))
        ids = {f["id"] for f in rev["findings"]}
        self.assertEqual(rev["benchmark"]["status"], "ok")
        self.assertIn("cache", ids)
        self.assertIn("output-up", ids)
        blob = "".join(open(p, encoding="utf8").read() for p in
                       [os.path.join(self.data, "history.json"), os.path.join(self.data, "review.json")])
        self.assertNotIn("S-secret", blob)
        self.assertNotIn("p-private-name", blob)

    def test_missing_history_is_reported_not_filled(self):
        self.write_days([(1, 5, {})])
        self.run_daily()
        rev = json.load(open(os.path.join(self.data, "review.json"), encoding="utf8"))
        self.assertEqual(rev["benchmark"]["status"], "MISSING")
        hist = json.load(open(os.path.join(self.data, "history.json"), encoding="utf8"))
        self.assertTrue(any(d["status"] == "MISSING" for d in hist["days"]))

    def test_day_without_usage_is_missing(self):
        self.write_days([(3, 5, {})])
        self.run_daily()
        rev = json.load(open(os.path.join(self.data, "review.json"), encoding="utf8"))
        self.assertEqual(rev["findings"][0]["id"], "no-data")


class ReviewRulesTest(unittest.TestCase):
    def bench(self, cost_pct, err_today, err_recent, fp_today=0.95, fp_recent=0.95, cu_pct=0.0):
        m = lambda today, rec, vs: {"today": today, "recent_median": rec, "baseline_median": rec, "vs_recent_pct": vs, "vs_baseline_pct": vs}  # noqa: E731
        return {"status": "ok", "metrics": {
            "cost_per_request_estimate": m(0.1, 0.1, cost_pct), "cache_hit_share": m(0.97, 0.97, 0.0),
            "output_per_request": m(500, 500, 0.0), "tool_error_rate": m(err_today, err_recent, 0.0),
            "first_pass_lower": m(fp_today, fp_recent, 0.0), "cost_per_uncorrected_task": m(3.0, 3.0, cu_pct)}}

    today = {"status": "ok", "date": "2026-11-20", "requests": 100, "unpriced_requests": 0, "sidechain_share": 0.1, "tasks_followed": 25}

    def ids(self, b):
        return {f["id"] for f in daily.review(self.today, b)}

    def test_false_saving_flagged_when_cost_falls_but_errors_rise(self):
        self.assertIn("false-saving", self.ids(self.bench(-30.0, 0.08, 0.03)))

    def test_real_saving_not_flagged_when_errors_flat(self):
        self.assertNotIn("false-saving", self.ids(self.bench(-30.0, 0.031, 0.03)))

    def test_first_pass_drop_makes_cost_cut_a_false_saving(self):
        self.today = dict(self.today, tasks_followed=80)
        ids = self.ids(self.bench(-30.0, 0.03, 0.03, fp_today=0.70, fp_recent=0.95))
        self.assertIn("first-pass-down", ids)
        self.assertIn("false-saving", ids)

    def test_small_sample_drop_is_noise_not_a_false_saving(self):
        self.today = dict(self.today, tasks_followed=12)
        ids = self.ids(self.bench(-30.0, 0.03, 0.03, fp_today=0.83, fp_recent=0.96))  # 12 tasks: the interval still reaches the median
        self.assertIn("first-pass-noise", ids)
        self.assertNotIn("false-saving", ids)

    def test_cost_per_task_rising_despite_cheaper_requests(self):
        self.assertIn("task-cost-up", self.ids(self.bench(-30.0, 0.03, 0.03, cu_pct=40.0)))

    def test_few_followed_tasks_raise_no_precision_finding(self):
        self.today = dict(self.today, tasks_followed=3)
        ids = self.ids(self.bench(-30.0, 0.03, 0.03, fp_today=0.3, fp_recent=0.95))
        self.assertIn("few-tasks", ids)
        self.assertNotIn("first-pass-down", ids)

    def test_precision_drop_and_missing_history(self):
        self.assertEqual(daily.precision_findings([]), [])
        h = [{"set_f1": 0.95, "n_tasks": 40}, {"set_f1": 0.70, "n_tasks": 40}]
        self.assertEqual(daily.precision_findings(h)[0]["id"], "precision-drop")


class AcceptanceTest(unittest.TestCase):
    def gold(self, before, after):
        g = {}
        for i, sc in enumerate(before):
            g["b%d" % i] = {"key": "b%d" % i, "score": sc, "day": "2026-11-20"}
        for i, sc in enumerate(after):
            g["a%d" % i] = {"key": "a%d" % i, "score": sc, "day": "2026-12-05"}
        return g

    def test_few_after_ratings_ask_for_more_and_claim_no_change(self):
        acc = daily.acceptance(self.gold([1.0] * 40, [0.5] * 5))
        ids = {f["id"] for f in daily.acceptance_findings(acc)}
        self.assertIn("rate-more", ids)
        self.assertNotIn("acceptance-down", ids)

    def test_clear_drop_after_enough_ratings_is_flagged(self):
        acc = daily.acceptance(self.gold([1.0] * 40, [0.5] * 40))
        ids = {f["id"] for f in daily.acceptance_findings(acc)}
        self.assertIn("acceptance-down", ids)

    def test_install_day_and_unknown_days_are_left_out(self):
        g = self.gold([1.0] * 3, [1.0] * 3)
        g["x"] = {"key": "x", "score": 0.0, "day": "unknown"}
        g["y"] = {"key": "y", "score": 0.0, "day": daily.INSTALL_DAY}
        acc = daily.acceptance(g)
        self.assertEqual(acc["unknown_day"], 1)
        self.assertEqual(acc["before"]["rated"], 3)
        self.assertEqual(acc["after"]["rated"], 3)

    def test_published_aggregate_has_no_keys_or_text(self):
        blob = json.dumps(daily.acceptance(self.gold([1.0] * 3, [0.75] * 3)))
        self.assertNotIn('"key"', blob)


def day(date, cost, tasks, requests=100, out=100000, cr=9000000, fresh=1000, cw=10000, status="ok"):
    return {"date": date, "status": status, "cost_usd_estimate": cost, "tasks": tasks, "requests": requests, "output": out,
            "cache_read": cr, "fresh_input": fresh, "cache_write": cw, "subagent_cost_share": 0.5}


class SummaryTests(unittest.TestCase):
    def days(self, n_before, n_after, before_out=1000.0, after_out=1000.0):
        out = []
        for i in range(n_before):
            out.append(day("2026-11-%02d" % (1 + i), 100 + i % 3, 10, out=int((before_out + (i % 3) * 20) * 100)))
        for i in range(n_after):
            out.append(day("2026-12-%02d" % (2 + i), 100 + i % 3, 10, out=int((after_out + (i % 3) * 20) * 100)))
        return out

    def acc(self, rated_after=0):
        return {"all": None, "before": None, "after": {"rated": rated_after, "mean_score": 0.8, "mean_ci95": [0.7, 0.9]} if rated_after else None}

    def metric(self, s, key):
        return next(m for m in s["metrics"] if m["key"] == key)

    def test_before_install_it_is_a_baseline_and_makes_no_claim(self):
        s = daily.build_summary(self.days(12, 0), self.acc())
        self.assertEqual(s["verdict"]["status"], "insufficient")
        self.assertIn("baseline, not a result", s["verdict"]["text"])
        self.assertEqual(s["baseline"]["days"], 12)

    def test_too_little_baseline_is_called_out(self):
        self.assertIn("Not enough baseline", daily.build_summary(self.days(3, 0), self.acc())["verdict"]["text"])

    def test_public_summary_has_no_dollars_and_no_day_rows(self):
        s = daily.build_summary(self.days(12, 3), self.acc())
        blob = json.dumps(s)
        self.assertNotIn("cost_usd", blob)
        self.assertNotIn("$", blob)
        for m in s["metrics"]:
            self.assertTrue(all(set(x) <= {"week", "days", "index"} for x in m["series"]))

    def test_noisy_baseline_is_declared_unusable_for_judging_30_percent(self):
        d = [day("2026-11-%02d" % (1 + i), c, 10) for i, c in enumerate([20, 400, 35, 900, 60, 15, 700, 40, 25, 500])]
        s = daily.build_summary(d, self.acc())
        m = self.metric(s, "cost_per_task")
        self.assertFalse(m["usable_to_judge_a_30pct_change"])
        self.assertGreater(m["smallest_change_detectable_in_14_days_pct"], 30)
        self.assertIn("Cost per task (estimate)", s["verdict"]["measurement_limits"])

    def test_stable_metric_is_usable(self):
        s = daily.build_summary(self.days(14, 0), self.acc())
        self.assertTrue(self.metric(s, "cache_hit_share")["usable_to_judge_a_30pct_change"])

    def test_clear_drop_in_output_per_request_is_reported_lower(self):
        s = daily.build_summary(self.days(14, 16, 1000.0, 600.0), self.acc())
        m = self.metric(s, "output_per_request")
        self.assertEqual(m["status"], "lower")
        self.assertLess(m["change_pct"], -30)
        self.assertEqual(s["verdict"]["status"], "measured")

    def test_noise_is_not_called_a_change(self):
        s = daily.build_summary(self.days(14, 16, 1000.0, 1000.0), self.acc())
        self.assertEqual(self.metric(s, "output_per_request")["status"], "no detectable change")

    def test_install_day_is_excluded_and_series_is_indexed_to_baseline(self):
        d = self.days(14, 0) + [day("2026-11-30", 999.0, 10, out=99999999)]
        s = daily.build_summary(d, self.acc())
        self.assertEqual(s["after"]["days"], 0)
        first = next(x for x in self.metric(s, "output_per_request")["series"] if x["index"])
        self.assertTrue(90 <= first["index"] <= 110)


def rows_for(day_idx, n, scale, rng):
    """n synthetic tasks: complexity strata mixed; cost = stratum base * scale * noise."""
    out = []
    for i in range(n):
        f, t, pl = (i % 4) * 2, i % 2, 20 + 100 * (i % 3)
        base = 1.0 + 3.0 * (i % 4) + 2.0 * (i % 2)
        out.append({"c": base * scale * (1 + 0.4 * rng.random()), "p": pl, "f": f, "t": t})
    return out


class ComplexityTests(unittest.TestCase):
    def days(self, n_before, n_after, scale_after, per_day=25):
        import random
        rng = random.Random(5)
        out = []
        for i in range(n_before):
            out.append({"date": "2026-11-%02d" % (1 + i), "status": "ok", "task_rows": rows_for(i, per_day, 1.0, rng)})
        for i in range(n_after):
            out.append({"date": "2026-12-%02d" % (2 + i), "status": "ok", "task_rows": rows_for(i, per_day, scale_after, rng)})
        return out

    def test_not_enough_baseline_makes_no_claim(self):
        r = daily.complexity_adjusted(self.days(4, 0, 1.0))
        self.assertEqual(r["status"], "insufficient")
        self.assertIn("Not enough baseline", r["text"])

    def test_baseline_only_reports_what_could_be_detected(self):
        r = daily.complexity_adjusted(self.days(20, 0, 1.0))
        self.assertEqual(r["status"], "insufficient")
        self.assertIn("No claim yet", r["text"])
        d = r["detectable_reduction_pct"]
        self.assertLessEqual(d["30_days"], d["14_days"])
        self.assertLessEqual(d["limit_with_this_baseline"], d["30_days"])

    def test_complexity_explains_variance_in_the_baseline(self):
        r = daily.complexity_adjusted(self.days(20, 0, 1.0))
        self.assertGreater(r["explained_share_out_of_sample"], 0.5)  # synthetic tasks are driven by complexity

    def test_real_reduction_is_detected_against_same_complexity_tasks(self):
        r = daily.complexity_adjusted(self.days(20, 12, 0.6))
        self.assertEqual(r["status"], "lower")
        self.assertLess(r["change_pct"], -30)
        self.assertLess(r["ci99_pct"][1], 0)

    def test_no_change_is_not_called_a_saving(self):
        r = daily.complexity_adjusted(self.days(20, 12, 1.0))
        self.assertEqual(r["status"], "no detectable change")

    def test_a_cheaper_mix_of_tasks_is_not_a_saving(self):
        # after-period tasks are all the CHEAP complexity class; same cost within class: the adjusted comparison must see no change
        import random
        rng = random.Random(9)
        d = self.days(20, 0, 1.0)
        for i in range(12):
            rows = [r for r in rows_for(i, 100, 1.0, rng) if r["f"] == 0 and r["t"] == 0][:25]
            while len(rows) < 25:
                rows.append(dict(rows[0]))
            d.append({"date": "2026-12-%02d" % (2 + i), "status": "ok", "task_rows": rows})
        r = daily.complexity_adjusted(d)
        self.assertEqual(r["status"], "no detectable change")

    def test_task_rows_contain_no_text(self):
        t = {"cost": 2.0, "text": "secret prompt about case C-1", "files": {"a.py", "b.py"}, "tests": [(1, True)]}
        row = daily.task_rows([t])[0]
        self.assertEqual(set(row), {"c", "p", "f", "t"})
        self.assertNotIn("secret", json.dumps(row))

    def test_summary_publishes_adjusted_block_and_addressable_without_dollars(self):
        d = self.days(14, 0, 1.0)
        for x in d:
            x.update({"tasks": 25, "requests": 100, "output": 100000, "cache_read": 9000000, "fresh_input": 1000, "cache_write": 10000,
                      "cost_usd_estimate": 100.0, "subagent_cost_share": 0.5})
        adj = daily.complexity_adjusted(d)
        addr = {"composition_share": {"cache_read": 0.45}, "levers_upper_bound_share": {"context_cap": 0.33}, "goal_pct": 30}
        s = daily.build_summary(d, {"all": None, "before": None, "after": None}, adj=adj, addr=addr)
        self.assertIn("complexity_adjusted", s)
        self.assertEqual(s["metrics"][0]["key"], "context_per_request")
        self.assertNotIn("$", json.dumps(s))
        self.assertNotIn("task_rows", json.dumps(s))


if __name__ == "__main__":
    unittest.main()
