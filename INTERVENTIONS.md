# Intervention log

Every change that could move the benchmarks, with its date, so before/after windows are drawn from this file and never guessed afterwards. Add a line for each new change (skill version, hooks, memory, model, prompt or workflow changes). The go-live day itself is excluded from comparisons.

| Date | Change | Behaviour of the owner's sessions changed? |
|---|---|---|
| 2026-11-30 | token-budget skill installed in `~/.claude/skills` (measure, diagnose, apply levers, re-measure) | Yes, from this day |
| 2026-11-30 | Daily measurement task `\TokenBudget\Daily` registered (07:00, first run 2026-12-01) | No (measures only) |
| 2026-11-30 | Subagent regulation scripts and opt-in hooks shipped; **hooks not installed** | No |
| 2026-11-30 | Owner started rating follow-ups (private gold file) | No |
| 2026-12-01 | Session-summary quality, phase 1 in two parts: (a) free offline facts-budget measurement on past transcripts (done, 7 sessions); (b) local-LLM summaries (started, stopped: about 9 prompt tokens per second on this CPU, a 6k-token digest would take about 11 minutes) | No |
| 2026-12-01 | Public benchmark data reduced to a weekly index summary with measurement limits; detail moved to a private folder; page slimmed. Cost metrics found too noisy to judge a 30% change (see BENCHMARKS.md) | No |
| not yet | Memory go-live (summaries loaded into new sessions) | Would be Yes: the "after" window starts the day after this is logged |

Baseline window for the memory comparison: 2026-10-30 to 2026-11-25 (19 days with data); later days are mixed with the skill install and are labelled as such.
