import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "token-budget", "scripts"))
import addressable as A  # noqa: E402

PRICES = {"big": {"in": 4.0, "out": 20.0, "cache_read_x": 0.05, "write_5m_x": 1.25, "write_1h_x": 2.0},
          "small": {"in": 0.1, "out": 0.5, "cache_read_x": 0.1, "write_5m_x": 1.25, "write_1h_x": 2.0}}
T0 = datetime(2026, 11, 20, tzinfo=timezone.utc)


def req(i, ctx_read=0, cw=0, out=0, inp=0, agent=None, model="big", session="S"):
    return {"ts": T0 + timedelta(minutes=i), "model": model, "session": session, "sidechain": bool(agent), "agent": agent, "path": "p",
            "in": inp, "out": out, "cr": ctx_read, "cw": cw, "cw1h": 0}


class AddressableTests(unittest.TestCase):
    def test_composition_sums_to_one_and_reflects_prices(self):
        a = A.analyse([req(0, ctx_read=1_000_000, out=10_000)], PRICES)
        self.assertAlmostEqual(sum(a["composition_share"].values()), 1.0)
        # read: 1M * 4 * 0.05 = 0.2 ; output: 10k * 20 / 1M = 0.2
        self.assertAlmostEqual(a["composition_share"]["cache_read"], 0.5, places=3)

    def test_context_cap_only_prices_the_excess(self):
        under = A.analyse([req(0, ctx_read=100_000)], PRICES, context_cap=150_000)
        over = A.analyse([req(0, ctx_read=300_000)], PRICES, context_cap=150_000)
        self.assertEqual(under["levers"]["context_cap"]["usd_estimate"], 0)
        self.assertAlmostEqual(over["levers"]["context_cap"]["share_of_total_cost"], 0.5, places=3)  # half of the context is above the cap

    def test_cache_break_is_detected_and_normal_growth_is_not(self):
        normal = [req(0, ctx_read=100_000, cw=5_000), req(1, ctx_read=105_000, cw=5_000)]
        broken = [req(0, ctx_read=100_000, cw=5_000), req(1, ctx_read=10_000, cw=100_000)]
        self.assertEqual(A.analyse(normal, PRICES)["levers"]["cache_breaks"]["usd_estimate"], 0)
        self.assertGreater(A.analyse(broken, PRICES)["levers"]["cache_breaks"]["usd_estimate"], 0)

    def test_output_cut_is_a_fraction_of_output_cost_only(self):
        a = A.analyse([req(0, out=100_000, ctx_read=0)], PRICES, output_cut=20.0)
        self.assertAlmostEqual(a["levers"]["output_cut"]["share_of_total_cost"], 0.2, places=3)

    def test_readonly_routing_reprices_on_the_cheapest_model(self):
        reqs = [req(0, ctx_read=500_000, out=5_000, agent="a1")]
        none = A.analyse(reqs, PRICES, {"a1": False})
        some = A.analyse(reqs, PRICES, {"a1": True})
        self.assertEqual(none["levers"]["readonly_routing"]["usd_estimate"], 0)
        self.assertGreater(some["levers"]["readonly_routing"]["share_of_total_cost"], 0.9)

    def test_unpriced_models_are_counted_not_guessed(self):
        a = A.analyse([req(0, ctx_read=1000, model="mystery")], PRICES)
        self.assertEqual(a["unpriced_requests"], 1)
        self.assertEqual(a["usd_total_estimate"], 0)

    def test_public_view_has_percentages_only_and_names_levers_that_reach_the_goal(self):
        a = A.analyse([req(0, ctx_read=600_000, out=1000)], PRICES, context_cap=150_000)
        v = A.public_view(a, goal_pct=30.0)
        self.assertNotIn("usd", str(v).lower())
        self.assertIn("context_cap", v["levers_that_could_reach_goal_alone"])


if __name__ == "__main__":
    unittest.main()
