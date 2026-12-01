"""Synthetic task families for the cost-spread pilot. Deterministic from a seed; every instance in a family has the same structure and size.

  investigate   a 10-module package with planted facts; the question needs two lookups across modules (scored by exact match)
  fix           a 6-module package with a unittest suite and ONE planted off-by-one bug (scored by the tests passing)

Synthetic code only: nothing here comes from any real project. Instances are written under a sandbox folder OUTSIDE every repository.
"""
import json
import os
import random

WORDS = ["amber", "birch", "cobalt", "delta", "ember", "fjord", "garnet", "harbor", "indigo", "juniper", "kestrel", "lagoon", "mosaic", "nectar", "onyx",
         "pebble", "quartz", "raven", "saffron", "tundra", "umber", "velvet", "willow", "xenon", "yarrow", "zephyr"]


def names(r, n):
    return r.sample(WORDS, n)


def make_investigate(root, seed, filler=0):
    r = random.Random(seed)
    os.makedirs(root, exist_ok=True)
    mods = ["m%02d" % i for i in range(1, 11)]
    funcs = names(r, 10)
    keys = names(r, 10)
    table = {}
    for i, m in enumerate(mods):
        vals = {keys[(i + j) % 10].upper(): r.randint(100, 999) for j in range(6)}
        table[m] = vals
        lines = ['"""Settings and helpers for %s."""' % m, "", "CONFIG = {"]
        lines += ['    "%s": %d,' % (k, v) for k, v in vals.items()]
        lines += ["# %s" % ("notes about %s " % m) * 4 for _ in range(filler)]  # optional padding to grow the context (identical length for every instance)
        lines += ["}", "", "", "def %s_total(values):" % funcs[i], '    """Return the sum of the values."""', "    return sum(values)", "",
                  "", "def %s_label(name):" % funcs[i], '    """Return a display label for name."""', '    return "%s:" + name' % m, ""]
        with open(os.path.join(root, m + ".py"), "w", encoding="utf8", newline="\n") as f:
            f.write("\n".join(lines))
    target_func = r.randrange(10)
    target_mod = r.randrange(10)
    key = r.choice(list(table[mods[target_mod]]))
    q = ("In this folder, which module defines the function `%s_total`, and what is the value of %s in module %s? "
         'Answer with JSON only, using the keys "module" and "value".' % (funcs[target_func], key, mods[target_mod]))
    exp = {"module": mods[target_func], "value": table[mods[target_mod]][key]}
    with open(os.path.join(root, "TASK.txt"), "w", encoding="utf8", newline="\n") as f:
        f.write(q + "\n")
    return {"family": "investigate", "seed": seed, "question": q, "expected": exp, "root": root}


def make_fix(root, seed):
    r = random.Random(seed)
    pkg = os.path.join(root, "pkg")
    tests = os.path.join(root, "tests")
    os.makedirs(pkg, exist_ok=True)
    os.makedirs(tests, exist_ok=True)
    open(os.path.join(pkg, "__init__.py"), "w").close()
    open(os.path.join(tests, "__init__.py"), "w").close()
    bug_mod = r.randrange(6)
    tcases = []
    for i in range(6):
        name = WORDS[(seed + i * 3) % len(WORDS)]
        k = r.randint(2, 6)
        good = "    return sum(values[:%d])" % k
        bad = "    return sum(values[:%d])" % (k - 1)
        body = ['"""Module %s."""' % name, "", "", "def head_sum_%s(values):" % name, '    """Sum of the first %d values."""' % k,
                bad if i == bug_mod else good, "", "", "def clamp_%s(x, lo, hi):" % name, "    return max(lo, min(hi, x))", ""]
        with open(os.path.join(pkg, "mod%d.py" % i), "w", encoding="utf8", newline="\n") as f:
            f.write("\n".join(body))
        vals = [r.randint(1, 9) for _ in range(8)]
        tcases.append("    def test_head_sum_%s(self):\n        self.assertEqual(mod%d.head_sum_%s(%r), %d)\n" % (name, i, name, vals, sum(vals[:k])))
    t = ["import unittest", "from pkg import " + ", ".join("mod%d" % i for i in range(6)), "", "", "class T(unittest.TestCase):"] + tcases + ["", "", 'if __name__ == "__main__":', "    unittest.main()", ""]
    with open(os.path.join(tests, "test_pkg.py"), "w", encoding="utf8", newline="\n") as f:
        f.write("\n".join(t))
    q = "Run the tests in this folder (python -m unittest discover -s tests -t .), find the failing test, fix the bug in the package, and make all tests pass. Reply DONE when they pass."
    with open(os.path.join(root, "TASK.txt"), "w", encoding="utf8", newline="\n") as f:
        f.write(q + "\n")
    return {"family": "fix", "seed": seed, "question": q, "expected": {"bug_module": bug_mod}, "root": root}


def make_instances(base, family, seeds):
    mk = {"investigate": make_investigate, "fix": make_fix}[family]
    out = []
    for s in seeds:
        out.append(mk(os.path.join(base, "%s-%d" % (family, s)), s))
    with open(os.path.join(base, "manifest-%s.json" % family), "w", encoding="utf8") as f:
        json.dump(out, f, indent=1)
    return out


def size_tokens(root):
    """Rough token size of an instance (characters / 4): used to check instances of a family are equal in size."""
    n = 0
    for d, _, fs in os.walk(root):
        for fn in fs:
            if fn.endswith((".py", ".txt")):
                n += os.path.getsize(os.path.join(d, fn))
    return n // 4
