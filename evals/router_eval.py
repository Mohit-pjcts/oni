"""Router accuracy on a private labelled set (evals/private/router_set.jsonl): the LOCAL stage only.

The model stage is stubbed to "none" so this costs nothing; it shows how often the router decides
locally, and how often a local decision is right. Run: ``python -m evals.router_eval``.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections import Counter
from pathlib import Path

from oni.config import get_settings
from oni.router import SpaceRouter
from oni.spaces import SpaceRegistry
from oni.threads import ThreadStore
from oni.vault.embed import MODEL_NAME, SentenceEmbedder

SET = Path(__file__).parent / "private" / "router_set.jsonl"


async def main() -> None:
    rows = [json.loads(line) for line in SET.read_text().splitlines() if line.strip()]
    tmp = Path(tempfile.mkdtemp())
    asked: list[str] = []

    async def stub(system: str, prompt: str) -> str:
        asked.append(prompt)
        return '{"space": "none", "new_space": null}'

    emb = SentenceEmbedder(MODEL_NAME, max_seq_length=256)
    emb.load()
    router = SpaceRouter(SpaceRegistry(get_settings().vault_dir), ThreadStore(tmp / "t.sqlite"), tmp / "r.sqlite",
                         embedder=emb, ask=stub)
    outcomes: Counter[str] = Counter()
    for row in rows:
        before = len(asked)
        route = await router.route(row["text"], None)
        stage = "model" if len(asked) > before else "local"
        ok = route.space == row["space"] if stage == "local" else None
        outcomes[f"{stage}:{'right' if ok else 'wrong' if ok is False else 'deferred'}"] += 1
        top = sorted(router.scores(row["text"]).items(), key=lambda kv: kv[1][0], reverse=True)[:2]
        mark = "  " if ok else "XX" if ok is False else "??"
        print(f"{mark} {row['space']:>16} -> {route.space:<16} {stage:<5} {[(k, round(v[0], 2)) for k, v in top]}  {row['text'][:60]}")
    print(dict(outcomes))


if __name__ == "__main__":
    asyncio.run(main())
