import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "token-budget", "scripts"))
import tasks as T  # noqa: E402

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
_n = [0]


def at(sec):
    return (T0 + timedelta(seconds=sec)).isoformat()


def human(sec, text):
    return {"type": "user", "timestamp": at(sec), "sessionId": "S", "message": {"content": text}}


def asst(sec, rid, blocks=None):
    return {"type": "assistant", "timestamp": at(sec), "sessionId": "S", "requestId": rid, "message": {
        "model": "claude-sonnet-5-5", "content": blocks or [],
        "usage": {"input_tokens": 1000, "output_tokens": 1000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}}


def tool(sec, name, inp):
    _n[0] += 1
    uid = "t%d" % _n[0]
    return uid, asst(sec, "r%d" % _n[0], [{"type": "tool_use", "id": uid, "name": name, "input": inp}])


def result(sec, uid, err=False):
    return {"type": "user", "timestamp": at(sec), "sessionId": "S",
            "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "is_error": err, "content": "x"}]}, "toolUseResult": {}}


class TasksTest(unittest.TestCase):
    def build(self, lines):
        d = tempfile.mkdtemp()
        proj = os.path.join(d, "projects", "p")
        os.makedirs(proj)
        with open(os.path.join(proj, "S.jsonl"), "w", encoding="utf8") as f:
            f.write("\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n")
        return os.path.join(d, "projects")

    def run_collect(self, lines):
        root = self.build(lines)
        since = T0 - timedelta(days=1)
        return sorted(T.collect(root, since, None), key=lambda t: t["start"])

    def test_labels_costs_and_verification(self):
        u1, c1 = tool(2, "Edit", {"file_path": "a.py"})
        u2, c2 = tool(4, "Bash", {"command": "python -m pytest -q"})
        lines = [human(0, "please change a.py"), c1, result(3, u1), c2, result(5, u2), asst(6, "rA"),
                 human(10, "No, that's wrong, it should be b"),
                 asst(11, "rB"),
                 human(20, "fix the second part"),
                 asst(21, "rC"),
                 human(30, "thanks, now do the report"),
                 asst(31, "rD")]
        ts = self.run_collect(lines)
        self.assertEqual([t["followup"] for t in ts], ["corrected", "continued" if False else "reopened", "continued", "none"])
        self.assertTrue(ts[0]["verified"])
        self.assertEqual(ts[0]["edits"], 1)
        self.assertGreater(ts[0]["cost"], 0)
        s = T.summarize(ts)
        self.assertEqual((s["followed"], s["corrected"], s["reopened"]), (3, 1, 1))
        self.assertAlmostEqual(s["no_correction_lower"], 1 / 3)
        self.assertAlmostEqual(s["no_correction_upper"], 2 / 3)

    def test_machine_messages_and_tool_results_are_not_tasks(self):
        lines = [human(0, "do it"), asst(1, "r1"),
                 human(5, "<system-reminder>hand-back from a subagent</system-reminder>"),
                 human(6, "[SYSTEM NOTIFICATION] ..."), human(7, "This session is being continued from a previous conversation"),
                 human(9, "ok next")]
        ts = self.run_collect(lines)
        self.assertEqual(len(ts), 2)

    def test_retry_after_failure_and_failed_test_not_verified(self):
        u1, c1 = tool(2, "Edit", {"file_path": "a.py"})
        u2, c2 = tool(3, "Bash", {"command": "pytest"})
        u3, c3 = tool(4, "Bash", {"command": "pytest"})
        lines = [human(0, "task"), c1, result(2.5, u1), c2, result(3.5, u2, err=True), c3, result(4.5, u3, err=True), human(9, "go on")]
        t = self.run_collect(lines)[0]
        self.assertEqual(t["retries"], 1)
        self.assertEqual(t["tool_errors"], 2)
        self.assertIs(t["verified"], False)

    def test_wilson_interval_is_wide_for_small_n(self):
        lo, hi = T.wilson(3, 3)
        self.assertLess(lo, 0.5)
        self.assertEqual(hi, 1.0)
        self.assertEqual(T.wilson(0, 0), (None, None))

    def test_cues_in_three_languages(self):
        for txt in ["No, that is wrong", "no funciona todavía", "non funziona ancora", "te pedí otra cosa", "sbagliato, riprova", "[Request interrupted by user]"]:
            self.assertTrue(T.is_correction(T.INTERRUPT if txt.startswith("[Req") else txt), txt)
        for txt in ["Yes, merge it", "what's left on this?", "now add the page"]:
            self.assertFalse(T.is_correction(txt), txt)


class RatingsTest(unittest.TestCase):
    def rows(self, scores, day="2026-11-20"):
        return [{"key": "k%d" % i, "score": sc, "day": day} for i, sc in enumerate(scores)]

    def test_degrees_excludes_na_and_reports_levels(self):
        d = T.degrees(self.rows([1.0] * 10 + [0.75] * 2 + [0.5] * 4 + [0.25] * 2 + ["NA"] * 6))
        self.assertEqual((d["rated"], d["na"]), (18, 6))
        self.assertAlmostEqual(d["mean_score"], 14.0 / 18)
        self.assertAlmostEqual(d["full_acceptance_rate"], 10 / 18)
        self.assertAlmostEqual(d["mostly_rejected_rate"], 2 / 18)
        self.assertEqual(d["distribution"]["0.5"], 4)
        self.assertLess(d["mean_ci95"][0], d["mean_score"])

    def test_degrees_all_na_is_missing_not_zero(self):
        d = T.degrees(self.rows(["NA", "NA"]))
        self.assertIsNone(d["mean_score"])
        self.assertEqual(d["rated"], 0)

    def test_score_parsing_rejects_off_scale_values(self):
        self.assertEqual(T.parse_score(".75"), 0.75)
        self.assertEqual(T.parse_score("na"), "NA")
        with self.assertRaises(ValueError):
            T.parse_score(0.6)

    def test_intervals_resample_sessions_not_tasks(self):
        # two sessions, perfectly correlated inside each: 20 tasks but only 2 independent clusters
        rows = [{"key": "A|%d" % i, "score": 1.0, "day": "2026-11-20"} for i in range(10)] +                [{"key": "B|%d" % i, "score": 0.5, "day": "2026-11-20"} for i in range(10)]
        lo, hi, n = T.cluster_boot(rows)
        self.assertEqual(n, 2)
        self.assertGreater(hi - lo, 0.3)  # a task-level interval would be about +/-0.1 wide
        self.assertEqual(T.degrees(rows)["clusters"], 2)

    def test_unkeyed_ratings_are_their_own_clusters(self):
        rows = [{"key": "s7-legacy|%d" % i, "score": 1.0, "day": "unknown", "unkeyed": True} for i in range(5)]
        self.assertEqual(T.cluster_boot(rows)[2], 5)

    def test_gold_roundtrip_and_overwrite(self):
        path = os.path.join(tempfile.mkdtemp(), "g.jsonl")
        T.save_gold([{"key": "a", "score": 1.0}, {"key": "b", "score": "NA"}], path)
        T.save_gold([{"key": "a", "score": 0.5}], path)
        g = T.load_gold(path)
        self.assertEqual(g["a"]["score"], 0.5)
        self.assertEqual(g["b"]["score"], "NA")
        self.assertNotIn("text", json.dumps(g))


if __name__ == "__main__":
    unittest.main()
