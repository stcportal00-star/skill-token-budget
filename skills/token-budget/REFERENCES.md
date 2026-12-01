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
