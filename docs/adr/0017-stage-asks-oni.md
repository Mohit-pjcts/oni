# 0017. Stage asks Oni

Accepted 2026-12-24. Stage had two paid API keys of its own: TypeSafe's classifier and Claude. When the credit ran out, Stage stopped,
although Mohit's plans had room. Mohit: "Make stage live in oni, no api calls it asks oni", and it must not get dumber, slower or more
expensive.

Stage now sends each question to Oni (`POST /stage/ask`), and Mohit's plans answer, Codex when Claude cannot. Considered:

- **Oni's own conversation as the one that thinks.** One mind, but it carries the whole chat, and a screen would take many seconds.
- **A Claude process per question.** Clean, but 1.5 s instead of the API's 1.1 s.
- **Processes that are kept, and wiped before the next question.** Chosen: as quick as the API, and nothing is carried over.

What made it as good as the API is in `oni.stage_mind`: the CLI must add nothing to the question, Haiku must not think unseen, and
the answer has room for a short count where one is needed.

The cost: Stage needs Oni for anything that code or memory does not know. Its questions use the same 5-hour window as the chat. And the
settings that keep the CLI from adding things belong to the CLI, so an update can undo them: measure again after one.
