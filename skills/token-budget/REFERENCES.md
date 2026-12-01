# Sources (fetched 2026-11-30 by a research pass; tags: OFFICIAL = Anthropic doc, VENDOR = Anthropic number without method, NOT VERIFIED)

- Prompt caching: default TTL 5 min, hit refreshes it. 5m write 1.25x, 1h write 2x, read 0.1x (0.05x on Sonnet/Opus 5.5). Min cacheable prefix 512 tokens on 5.x. Break-even 1 read (5m) / 2 reads (1h). OFFICIAL. https://platform.claude.com/docs/en/build-with-claude/prompt-caching , https://platform.claude.com/docs/en/about-claude/pricing
- Claude Code cache behaviour: model switch, fast-mode toggle, MCP tool changes without tool search, `/compact` and upgrades miss the cache; editing CLAUDE.md, skills, plan mode keep it. TTL defaults depend on plan (1h subscription main conversation; 5m API key and subagents); overridable by `CLAUDE_CODE_PROMPT_CACHE_TTL`. OFFICIAL. https://code.claude.com/docs/en/prompt-caching
- Output tokens cost 5x input on current models; thinking bills as output. OFFICIAL. https://code.claude.com/docs/en/costs
- `/compact` invalidates the conversation cache; run between tasks. OFFICIAL.
- API context editing (`clear_tool_uses_20250919`, `compact_20260112`): clearing breaks cache, use `clear_at_least`. OFFICIAL. https://platform.claude.com/docs/en/build-with-claude/context-editing . The blog figures (29%, 39%, 84%) have no method: VENDOR / NOT VERIFIED. https://claude.com/blog/context-management
- Subagents keep verbose output out of the main context; their own requests still count. A subagent's first request cannot read the parent's cache. Agent teams can use ~7x tokens. OFFICIAL. costs page above.
- Skills load on invocation; keep CLAUDE.md under ~200 lines. OFFICIAL. https://code.claude.com/docs/en/claude-directory . No savings percentage published: NOT VERIFIED.
- Model routing: guidance only, no independent benchmark found: NOT VERIFIED.
- Tool-output truncation by hook (`tail`, `grep`): qualitative "tens of thousands to hundreds". OFFICIAL, costs page.
- Batch API: 50% off, asynchronous, not usable inside the interactive Claude Code loop. OFFICIAL, pricing page.
- Measurement: transcripts at `~/.claude/projects/<project>/<session>.jsonl`, subagents in `<session>/subagents/`, deleted after `cleanupPeriodDays` (default 30). Usage fields `input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `cache_creation.ephemeral_1h_input_tokens`. The per-line jsonl schema is not officially documented; this repo's parser was checked against one real local transcript (assistant lines carry `message.usage`, `requestId`, `sessionId`, `isSidechain`, `timestamp`) and may break if the format changes. OFFICIAL for field names; schema NOT VERIFIED beyond that check.
- `/usage` and OpenTelemetry (`claude_code.token.usage`, `claude_code.cost.usage`). OFFICIAL. https://code.claude.com/docs/en/monitoring-usage
- ccusage (third-party, not affiliated) reports daily/session/5-hour blocks with `--json`. https://github.com/ryoppippi/ccusage
- The 4.7+ tokenizer yields ~30% more tokens for the same text: compare periods on the same model family.

## Subagent regulation (added)
- Hook events, blocking rules, `updatedInput`, `additionalContext`, subagent frontmatter (`model`, `maxTurns`, `tools`, `skills`): https://code.claude.com/docs/en/hooks.md and https://code.claude.com/docs/en/sub-agents.md (OFFICIAL, summarised by a research subagent on 2026-11-30, not re-read by hand; the docs give no worked example of rewriting `model` on an Agent call, so `downshift_model` is NOT VERIFIED end to end: test it once before relying on it).
- SubagentStart cannot block a spawn (stderr goes to the user only); SubagentStop exit 2 keeps the agent running. No documented token-count field exists in hook input, so spend is read from transcripts (NOT VERIFIED: transcript format is undocumented, observed on real files: `agentId` on each line, sibling `agent-<id>.meta.json` with `agentType`, `spawnDepth`, `finished`).
- `settings.json` precedence between user and project hooks: hooks merge across levels; full precedence NOT VERIFIED.

## Precision benchmarks (added)
- Design is declared, not sourced: synthetic seeded tasks (filter, needle with decoys, arithmetic) scored by set precision/recall/F1 and exact match, with a trivial all-ids baseline as falsification. Thresholds (F1 drop 0.1, error-rate rise 25% and 1.5 points, saving 10%) are declared heuristics.
- `claude -p --output-format json --no-session-persistence --tools "" --max-budget-usd` flags exist in the installed CLI help (checked 2026-11-30); the JSON result fields read (`result`, `total_cost_usd`, `usage`) are NOT VERIFIED by a live call.
- Transcript fields used for proxies (`tool_result.is_error`, `toolUseResult.interrupted`): observed in real files, undocumented.

## Per-task precision (added)
- Task segmentation and outcome labels are DECLARED, not sourced: a task = one real user message to the next; labels come from a multilingual keyword lexicon (EN/ES/IT) on the next message, a repair-verb opening (reopened), and the interrupt marker. Real-data check (2026-11-30): in a random sample of 30 follow-ups, nearly all were new instructions or approvals and several began with "fix", so the strict cue misses re-opens; hence the range. Label error rate NOT measured: run `tasks.py audit --grade`.
- Wilson score interval: standard formula; the daily rule uses 99% to limit false alarms.
- Message text is read locally for the keyword check and never stored or published.

## Rated acceptance (added 2026-11-30)
- Scale and NA rule are the owner's own rubric (declared). First sample: 24 follow-ups, 18 rated: 10 at 1, 2 at .75, 4 at .5, 2 at .25, 6 NA. 8 of the 24 could not be traced to a unique task and carry an unknown date; they count in the pooled distribution but not in before/after.
- Keyword screen measured against these ratings: 1 flagged and truly rejected, 4 missed (recall 0.2, n=11 traceable items). A reading of the sample by the assistant disagreed with the owner on at least one item (#10), so assistant labelling is not a substitute for the owner's rating.
- Sample size guidance (about 30 per period to see a change, about 100 for a +/-10 point interval on a proportion) is the standard normal-approximation arithmetic, not a sourced rule; check it with the printed intervals.

## Benchmark method sources (added 2026-11-30)
See `BENCHMARKS.md` at the repository root for the sourced method (Anthropic skill best practices, skill-creator, Demystifying evals, Miller error bars, tau-bench, Ziegler et al., judge-calibration guides), the status of each benchmark, and the declared decision rules.
