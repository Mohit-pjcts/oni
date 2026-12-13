---
status: accepted
---

# Oni v2 runs on the Claude Agent SDK and the claude.ai subscription, not LangGraph and the Console key

v1 ran a LangGraph supervisor with five specialists on `ChatAnthropic`, billed per token to a
Console key. v2 drives the Claude Code engine through `claude-agent-sdk` on Mohit's subscription
(`apiKeySource: none` verified live; the engine child env has `ANTHROPIC_API_KEY` and
`ANTHROPIC_AUTH_TOKEN` blanked, because either would force Console billing).

**Why:** the subscription is a flat cost, the engine brings Claude Code's built-in tools
(Bash, Read, Write, Edit, web), and one main agent with a few real subagents removes v1's
routing-blindness bug class (a capability the supervisor prompt forgot to name was never used).

**Cost of the choice:** the Agent SDK's own terms for a self-hosted personal app are not
explicitly settled (support article 15036540 says plan use is allowed for personal agents;
the legal page says product developers should use API keys). Anthropic changed this repeatedly
in 2026. ADR 0007 keeps an exit. Also accepted: the SDK's turn latency is multi-second, so
realtime voice uses a fast front end (see PLAN decision 11); and usage is a rolling window
(five-hour/seven-day), not a dollar figure, so Langfuse `$` figures stop meaning anything.
Hong Kong is not on Anthropic's supported-regions list; not designed around.
