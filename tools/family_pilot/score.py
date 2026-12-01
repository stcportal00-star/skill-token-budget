"""Scoring for the pilot families: exact match for investigate, the unittest suite for fix. No model grades the model."""
import json
import re
import subprocess
import sys


def parse_json(text):
    for m in re.finditer(r"\{.*?\}", text or "", re.S):
        try:
            return json.loads(m.group(0))
        except ValueError:
            continue
    return None


def score_investigate(answer_text, expected):
    got = parse_json(answer_text)
    if not isinstance(got, dict):
        return {"ok": False, "parsed": False, "fraction": 0.0}
    mod = str(got.get("module", "")).strip().lower()
    mod = mod[:-3] if mod.endswith(".py") else mod  # "m07.py" and "m07" are the same answer
    hits = int(mod == expected["module"]) + int(str(got.get("value", "")).strip() == str(expected["value"]))
    return {"ok": hits == 2, "parsed": True, "fraction": hits / 2}


def score_fix(root, timeout=120):
    p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=root, capture_output=True, text=True, timeout=timeout)
    return {"ok": p.returncode == 0, "parsed": True, "fraction": 1.0 if p.returncode == 0 else 0.0}
