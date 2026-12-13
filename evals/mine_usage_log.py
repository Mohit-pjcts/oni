"""Turn Oni's own Vault usage log into an eval question file (private, gitignored).

    python -m evals.mine_usage_log            # print live stats: how often the note read next was the top hit
    python -m evals.mine_usage_log --write    # also write evals/private/usage.json ([query, [notes read]] pairs)

Every ``search_vault`` followed by a ``read_vault_note`` of a result is a label: the model judged that note the
answer. Many labels for one query are merged (any of them counts). Queries whose read note was NOT in the results
are the interesting ones: the search missed and the model found the note another way. Output stays in
``evals/private/`` because queries are personal.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from oni.config import get_settings
from oni.vault.usage_log import UsageLog

OUT = Path(__file__).parent / "private" / "usage.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help=f"write {OUT.relative_to(Path.cwd()) if OUT.is_relative_to(Path.cwd()) else OUT}")
    a = ap.parse_args()
    log = UsageLog(get_settings().db_path("vault_usage.sqlite"))
    print(json.dumps(log.stats(), indent=2))
    merged: dict[str, list[str]] = {}
    for p in log.pairs():
        notes = merged.setdefault(p["query"], [])
        if p["read"] not in notes:
            notes.append(p["read"])
    print(f"{len(merged)} distinct labelled queries")
    if a.write:
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(json.dumps([[q, n if len(n) > 1 else n[0]] for q, n in merged.items()], indent=1, ensure_ascii=False))
        print("wrote", OUT)


if __name__ == "__main__":
    main()
