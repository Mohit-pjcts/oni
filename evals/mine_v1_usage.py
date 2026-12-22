"""Mine REAL Vault usage from v1's conversation store (read-only) into evals/private/ question files.

    cd <v1 repo> && <v1 venv>/bin/python <this file> OUT.json

Walks v1's LangGraph checkpoint ``writes``, keeps every ``*vault*``/``*note*`` tool call per thread, in order.
A ``search_vault(query)`` followed by ``read_vault_note(title)`` is a (query, note Claude actually used) pair, a
real-usage label with no hand-writing. Vague one-word queries and notes that no longer exist must be filtered
by hand before use (see STEPS 23). Output stays in gitignored ``evals/private/``: it is personal chat history.
Needs v1's venv because the checkpoints are msgpack-encoded by langgraph. Opens the DB with mode=ro."""
import collections
import json
import sqlite3
import sys

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

serde = JsonPlusSerializer()
con = sqlite3.connect("file:conversation_memory.sqlite?mode=ro", uri=True)
calls = collections.OrderedDict(); names = collections.Counter(); seen=set(); unreadable = 0
for thread_id, idx, typ, blob in con.execute("select thread_id, idx, type, value from writes where channel='messages' order by thread_id, checkpoint_id, task_id, idx"):
    try: msgs = serde.loads_typed((typ, blob))
    except Exception:  # noqa: BLE001 - one undecodable v1 row (any error) must not lose the rest; the count is printed
        unreadable += 1
        continue
    for m in (msgs if isinstance(msgs, list) else [msgs]):
        for tc in (getattr(m, "tool_calls", None) or []):
            names[tc["name"]] += 1
            key = (thread_id, tc.get("id"))
            if key in seen: continue
            seen.add(key)
            if any(w in tc["name"] for w in ("vault", "note")):
                calls.setdefault(thread_id, []).append({"name": tc["name"], "args": tc["args"]})
print({k: v for k, v in names.most_common(40) if any(w in k for w in ("vault", "note", "search", "memory"))})
with open(sys.argv[1], "w", encoding="utf-8") as out:
    json.dump(calls, out, ensure_ascii=False)
print(sum(len(v) for v in calls.values()), "vault tool calls in", len(calls), "threads;", unreadable, "unreadable rows skipped")
