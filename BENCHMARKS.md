# How this skill is benchmarked

Evidence tags: **A** primary page read in full by a research subagent on 2026-11-30 (not re-read by hand); **B** search-result summary of a secondary source; **C** my own reasoning; NOT VERIFIED = not checked.

## What the sources say

| Source | Used for | Tag |
|---|---|---|
| Anthropic, *Skill authoring best practices*, https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices | Build evaluations first. Measure the baseline **without** the skill, write minimal instructions, iterate against the baseline. At least three scenarios. Test with Haiku, Sonnet and Opus. No metrics, run counts or trigger method given. | A |
| Anthropic, `skill-creator`, https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md | Each test case runs with the skill and without (or against the old version). Save tokens and duration per run. Report pass rate, time and tokens as mean ± stddev and the delta. Flag assertions that always pass and evals with high variance. Trigger test: 20 queries (8–10 should trigger, 8–10 near-miss should not), 60/40 train/held-out split, 3 runs per query, pick by the held-out score. | A |
| Anthropic, *Demystifying evals for AI agents*, https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents | Code, model and human graders; use deterministic ones where possible. pass@k (at least one success in k) vs pass^k (all k succeed; 75% per trial gives 42% at k=3). Capability evals start low, regression evals stay near 100%. Start with 20–50 tasks from real failures. Read transcripts. Calibrate model graders against humans. | A |
| Miller, *Adding Error Bars to Evals*, https://arxiv.org/abs/2411.00640 | Report standard error and 95% CI; for binary scores SE = sqrt(p(1-p)/n). Cluster related questions: naive intervals were over 3x too narrow in one example. Prefer paired comparisons. Sample size n = (z_a/2 + z_b)^2 (...) / delta^2; the paper's example needs about 969 questions for a 3-point paired difference and advises 1,000+ for new evals. | A (appendices B/C not read verbatim) |
| Yao et al., *tau-bench*, https://arxiv.org/abs/2406.12045 | Origin of pass^k as a consistency metric; reliability drops sharply with k. | B |
| Ziegler et al., *Productivity Assessment of Neural Code Completion*, https://arxiv.org/abs/2205.06537 | Acceptance rate of suggestions was the best telemetry predictor of perceived productivity; persistence (accepted output unchanged after 30–600 s) goes further. Acceptance is not everything: developers sometimes valued flawed suggestions. | B |
| Practitioner guides on judge calibration (Arize https://arize.com/?p=30225, OneUptime https://oneuptime.com/blog/post/2026-08-31-calibrate-llm-judge-cohens-kappa) | Report raw agreement plus a chance-adjusted metric (weighted kappa for ordered labels); no universal kappa cut-off; keep a held-out split; bootstrap intervals for small sets. | B |

Two sources disagree in scale, not in logic: 20–50 tasks is enough to see large effects early; about 1,000 are needed to see 3-point differences. Both are for question-set evals; real-work sampling has its own noise.

## Benchmarks for this skill

| # | Benchmark | Definition | Source | Status |
|---|---|---|---|---|
| 1 | Cost | tokens and estimated cost per request, and per task that was not corrected (`tasks.py`, `usage_report.py`) | skill-creator (tokens, time per run) | **Built, measured daily** |
| 2 | Acceptance by degree | owner rates a random sample of follow-ups 1 / .75 / .5 / .25 / 0 / NA; report distribution, mean, rates | Demystifying (human graders), Ziegler (acceptance) | **Built; 18 rated, none after the skill yet** |
| 3 | Intervals | bootstrap over **sessions**, not tasks; report n and number of clusters | Miller (clustered SE) | **Built 2026-11-30** (was task-level before: too narrow) |
| 4 | Rework / persistence proxy | re-edited files, retries, tool errors, tests passing after the last edit | Ziegler (persistence) | **Built, proxy only** |
| 5 | Regression suite | 46 unit tests (code graders) incl. privacy and false-alarm tests | Demystifying (regression evals) | **Built** |
| 6 | Capability, known answer | `precision.py`: synthetic tasks with exact answers, trivial-answerer baseline | Demystifying (code graders) | **Built, never run live (costs tokens)** |
| 7 | With vs without the skill | the same tasks run with and without, paired by task; tokens, time, pass rate, mean ± sd | Best practices, skill-creator | **Missing** |
| 8 | Trigger accuracy | 20 queries, 60/40 split, 3 runs each | skill-creator | **Missing** |
| 9 | Reliability pass^k | repeat each task k times, count all-success | Demystifying, tau-bench | **Missing** |
| 10 | Rater reliability | re-rate a random 10 items after two weeks; weighted kappa and raw agreement (single rater, so test-retest) | judge-calibration guides | **Missing** |
| 11 | Cross-model | run 7 on Haiku, Sonnet, Opus | Best practices checklist | **Missing** |
| 12 | Session-summary memory, phase 1 | free offline measurement on past transcripts: key entities per session, words needed to hold them, recall of naive summaries at 150/350/700 words | **Built; 7 sessions measured** (about 430 key entities per session, 95% CI 180 to 680; at 350 words a perfect list holds about 76% of them, last-words and first-words excerpts about 5% and 1%); the local-LLM version is built but impractical on this CPU (about 9 prompt tokens/s) and NOT completed |

Honest note: the skill was written before items 7 and 8 existed. The sources say to establish the baseline without the skill first. Today's before/after in real work is observational and confounded (task mix, model, my own changes). Items 7–9 need repeated model runs and therefore spend; they are not run without the owner's explicit yes.

## Decision rules (declared)

- A change is claimed only when the 95% session-clustered interval of the difference excludes zero. Otherwise: "no detectable change yet", with n and number of sessions.
- Power, from the first 18 ratings (SD of scores 0.28, declared from that sample): detecting a change of 0.15 points in mean score with 80% power needs about **56 rated tasks per period**; 0.10 needs about **126**; 0.20 about **31**. Clustering raises these. These use the standard two-sample formula n = 2(z_a/2 + z_b)^2 sd^2 / delta^2 (C).
- A cost cut counts as a saving only if acceptance (2) and the proxies (4) do not worsen beyond their intervals.
- Keyword labels never decide anything alone: measured recall against the owner's ratings was about 0.2 on 11 traceable items.

## What the owner's daily data can and cannot show (measured 2026-12-01, 19 baseline days)
The question "does the skill cut cost?" was put to the published benchmark and the answer is **not answerable with the metrics first chosen**. Day-to-day variability in the baseline (before the skill went live), and the smallest change each metric could detect in 14 days after the install (80% power, 95% interval, days as the unit, normal approximation, declared):

| Metric | Day-to-day variability (CV) | Smallest change detectable in 14 days |
|---|---|---|
| Cost per task (estimate) | 1.38 | about 136% |
| Cost per request (estimate) | 1.12 | about 110% |
| Subagent share of cost | 0.92 | about 91% |
| Input context per request | 0.34 | about 33% |
| Output tokens per request | 0.31 | about 30% |
| Cache hit share | 0.10 | about 10% |

Reading: a 30% saving in cost per task or per request cannot be seen in two weeks, and is not reliably seen in 60 or 90 days either (about 100% at 60 days on the same arithmetic), because a few heavy workflow days dominate (the median cost per task is about half the mean). Only mechanism metrics are steady enough, and a mechanism moving is not a saving. The skill was installed on 2026-11-30, so there are **0 days after install**: the published numbers are a baseline, not a result.
**Consequences (declared):** (1) the public page publishes indexes against the baseline, weekly, with no dollars and no per-day rows (detail stays in `~/.claude/token-budget/data`); (2) every metric carries its own detectability so nobody reads noise as a result; (3) cost per request is no longer shown as a headline; (4) a verdict is withheld until at least 14 days exist after the install day; (5) to judge a real 30% saving, use a **controlled comparison on the same tasks** (a fixed set of recurring tasks run with and without the levers; costs tokens, so only with the owner's explicit yes) or a much longer window with the mix of work as a covariate (not built).

## Cheaper ways to test (added 2026-12-01, measured on 402 baseline tasks over 18 days)
1. **Addressable savings from history (free, offline, `scripts/addressable.py`).** Upper bound per lever as a share of total estimated cost: keep context under 150k tokens 33% (100k: 45%, 200k: 25%), avoid cache breaks 13%, shorter replies (20% less output) 5%, cheaper model for read-only subagents 0% (0 of 176 subagent runs used only read tools). Cost composition: cache reads 44%, cache writes 33%, output 23%, fresh input 0%. Only the context lever can reach 30% alone. These are token-accounting upper bounds at list prices; levers overlap; quality is not modelled; they are not predictions.
2. **Complexity-adjusted comparison on the work done anyway (free).** Different tasks of similar complexity are compared: cost of a task against the baseline mean for tasks with the same files edited, tests run and prompt size (leave-one-day-out for baseline tasks). It explains about 32% of the spread in task cost out of sample (residual spread 1.43 on the log scale against 1.73 raw). With the present baseline a reduction of about 52% could be seen after 14 days, 46% after 30, and **no reduction smaller than about 38% however long we wait**, because the baseline is small and cannot grow (transcripts are deleted after about 30 days). So a 30% cut cannot be confirmed from natural work; 40% to 50% could. A synthetic test confirms the method does not mistake a cheaper mix of tasks for a saving.
3. **A cheap controlled test on matched tasks (optional, spends tokens, only with the owner's yes).** Different small tasks of equal difficulty by construction, paired and randomised, with early stopping. Pairing on observable complexity alone removes little (about 215 pairs for a 30% cut); a family of near-identical-structure tasks is far cheaper (about 31 pairs **if** the spread within a family is about 0.5 on the log scale, an assumption that has not been measured). Measure that spread on a few cheap instances before committing.
