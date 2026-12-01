#!/usr/bin/env python3
"""Build docs/downloads/token-budget.zip. Usage: python tools/build.py [--owner GITHUB_USER]
With --owner, OWNER placeholders in docs/, README and SKILL.md are replaced (in place)."""
import argparse
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "token-budget")
TEXT = [os.path.join(ROOT, "docs", "index.html"), os.path.join(ROOT, "README.md"),
        os.path.join(SKILL, "SKILL.md"), os.path.join(SKILL, "REFERENCES.md")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--owner")
    a = ap.parse_args()
    if a.owner:
        for p in TEXT:
            s = open(p, encoding="utf8").read()
            open(p, "w", encoding="utf8", newline="\n").write(s.replace("OWNER", a.owner))
    out = os.path.join(ROOT, "docs", "downloads")
    os.makedirs(out, exist_ok=True)
    zp = os.path.join(out, "token-budget.zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for d, _, fs in os.walk(SKILL):
            if "__pycache__" in d:
                continue
            for f in fs:
                full = os.path.join(d, f)
                z.write(full, os.path.join("token-budget", os.path.relpath(full, SKILL)))
    print("wrote", zp)


if __name__ == "__main__":
    main()
