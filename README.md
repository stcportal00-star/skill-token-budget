# token-budget

A Claude Code skill that cuts token cost **toward a goal you set**, and proves it with your own past usage.

You say: "cut as much as possible, tests must still pass" (a number like 30% is a floor, not a ceiling). The skill measures a baseline from your local transcripts, picks levers that match the measured cause (context growth, cache misses, output length, tool rounds, model choice), and re-measures.

- **Download**: `docs/downloads/token-budget.zip` (or the project page in `docs/`).
- **Install**: unzip into `~/.claude/skills/`.
- **Measure past usage**: `python scripts/usage_report.py report --since YYYY-MM-DD --json baseline.json` (local, read-only, counts only).
- **Feedback**: please open an issue with the template ("Feedback"): your goal, whether it was met, your numbers, what was missing. No transcript text.

## Honest limits
- Cost is an estimate from list prices in `prices.json` (declared; verify). Subscription users do not pay these amounts.
- The parser reads Claude Code's local jsonl format, which is not officially documented. It was checked against one real transcript.
- Transcripts older than ~30 days are deleted by default.
- Sources and which claims are unverified: `skills/token-budget/REFERENCES.md`.

## Develop
```
python -m unittest discover tests
python tools/build.py            # builds the zip; --owner NAME fills links
```
Licence: MIT (see `LICENSE`).
