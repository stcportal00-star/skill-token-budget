"""Statistics for the pilot: spread of log cost within a family, run-order drift, pairs needed, and a stopping rule. Stdlib only."""
import math
import random
import statistics

EFFECT = math.log(1 / 0.7)  # a 30% cut on the log scale


def pairs_needed(sd, effect=EFFECT, z=2.8):
    """Paired design (one lever-on and one lever-off run per pair, different instances): n = (z * sd * sqrt(2) / effect)^2 with z = 1.96 + 0.84."""
    return (z * sd * math.sqrt(2) / effect) ** 2


def sd_ci(xs, reps=2000, seed=1):
    if len(xs) < 3:
        return None, None
    r = random.Random(seed)
    sds = sorted(statistics.stdev([r.choice(xs) for _ in xs]) for _ in range(reps))
    return sds[int(0.1 * reps)], sds[int(0.9 * reps) - 1]  # 80% interval


def drift_slope(xs):
    """Slope of log cost against run order (positive means later runs are dearer, e.g. a learning or warming effect). Returns (slope, share_of_variance)."""
    n = len(xs)
    if n < 4:
        return None, None
    mx, my = (n - 1) / 2, statistics.mean(xs)
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (x - my) for i, x in enumerate(xs))
    slope = sxy / sxx
    ss_tot = sum((x - my) ** 2 for x in xs)
    return slope, (slope * sxy) / ss_tot if ss_tot else 0.0


def summarise(runs, min_peak_context=None):
    """runs: list of dicts with family, order, equiv_cost (> 0), ok, requests. Returns per-family numbers."""
    out = {}
    for fam in sorted({r["family"] for r in runs}):
        rs = sorted([r for r in runs if r["family"] == fam and r.get("equiv_cost", 0) > 0], key=lambda r: r["order"])
        lc = [math.log(r["equiv_cost"]) for r in rs]
        if len(lc) < 2:
            out[fam] = {"n": len(lc), "note": "need at least 2 runs"}
            continue
        sd = statistics.stdev(lc)
        lo, hi = sd_ci(lc)
        slope, share = drift_slope(lc)
        out[fam] = {"n": len(lc), "sd_log_cost": round(sd, 2), "sd_80pct_interval": [round(lo, 2), round(hi, 2)] if lo is not None else None,
                    "pairs_needed_30pct": round(pairs_needed(sd)), "median_requests": statistics.median(r["requests"] for r in rs),
                    "pass_rate": round(sum(1 for r in rs if r["ok"]) / len(rs), 2),
                    "peak_context_median": statistics.median(r.get("peak_context", 0) for r in rs),
                    "context_exercised_share": (round(sum(1 for r in rs if r.get("peak_context", 0) >= min_peak_context) / len(rs), 2) if min_peak_context else None),
                    "family_valid_for_context_lever": (sum(1 for r in rs if r.get("peak_context", 0) >= min_peak_context) / len(rs) >= 0.7) if min_peak_context else None,
                    "drift_slope_per_run": round(slope, 3) if slope is not None else None, "drift_share_of_variance": round(share, 2) if share is not None else None}
    return out


def should_stop(sd_interval, budget_left, spent_per_run, max_relative_width=0.30, clearly_too_high=0.8):
    """Sequential rule: stop when the 80% interval of the spread is tight, when it is clearly above the usable level, or when the budget is gone."""
    if budget_left is not None and budget_left < spent_per_run:
        return True, "budget reached"
    if sd_interval and sd_interval[0] is not None:
        lo, hi = sd_interval
        mid = (lo + hi) / 2
        if lo > clearly_too_high:
            return True, "spread clearly above %.1f: a paired design is not worth it" % clearly_too_high
        if mid and (hi - lo) / mid <= max_relative_width:
            return True, "interval tight enough"
    return False, "keep going"
