"""Recall benchmark for Vault search (PLAN A3). Read-only; never writes the Vault.

    .venv/bin/python -m evals.vault_recall [--vault DIR] [--queries FILE.json] [--limit N]

Two question sources:
* generated: keyword queries built from each note's own body BEYOND its first 500 characters (four distinctive
  words from one sentence), ground truth = that note. Deterministic (seeded).
* ``--queries``: a JSON list of ``[query, expected note path or title]`` pairs, e.g. your hand-written
  paraphrases, exact-code lookups and no-hit questions (``[query, null]`` = nothing should match). Keep the
  private file under ``evals/private/`` (gitignored).

Reports recall@1/3/5 on note identity, the wrong-note rate, whether results carry a heading (citation quality)
and the no-hit false-positive rate. Uses the configured embedder (local MiniLM if installed, else BM25 only);
no model API is called.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

from oni.config import get_settings
from oni.vault import Vault
from oni.vault.factory import build_search_vault

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]+")
_STOP = {"the", "and", "that", "with", "this", "from", "have", "will", "were", "been", "their", "which", "about", "would", "there"}


def generated_queries(vault: Vault, limit: int | None, seed: int = 7) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out: list[tuple[str, str]] = []
    for path in vault.iter_notes():
        try:
            body = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if len(body) < 900:
            continue
        sentences = [s for s in re.split(r"(?<=[.!?\n])\s+", body[500:]) if len(_WORD.findall(s)) >= 7]
        rng.shuffle(sentences)
        for sentence in sentences[:2]:
            words = [w for w in _WORD.findall(sentence) if len(w) > 3 and w.lower() not in _STOP]
            if len(words) >= 4:
                out.append((" ".join(rng.sample(words, 4)), vault.rel(path)))
    return out[:limit] if limit else out


def _matches(expected: str | list[str], hit_path: str) -> bool:
    """``expected`` is one note (path or title) or a list of acceptable notes."""
    if isinstance(expected, list):
        return any(_matches(e, hit_path) for e in expected)
    e = expected.removesuffix(".md").lower()
    return hit_path.removesuffix(".md").lower() == e or Path(hit_path).stem.lower() == Path(e).stem.lower()


def evaluate(vault: Vault, pairs: list[tuple[str, str | list[str] | None]]) -> dict:
    ranked = [(q, e, vault.search(q)) for q, e in pairs]
    positives = [(q, e, h) for q, e, h in ranked if e]
    negatives = [(q, h) for q, e, h in ranked if not e]
    at = {1: 0, 3: 0, 5: 0}
    wrong_top = headings = 0
    for _, expected, results in positives:
        paths = [h.path for h in results]
        for k in at:
            at[k] += any(_matches(expected, p) for p in paths[:k])
        if paths and not _matches(expected, paths[0]):
            wrong_top += 1
        headings += bool(results and results[0].heading)
    total = len(positives) or 1
    return {
        "questions": len(positives),
        **{f"recall@{k}": round(v / total, 3) for k, v in at.items()},
        "wrong_note_at_top": round(wrong_top / total, 3),
        "top_hit_has_heading": round(headings / total, 3),
        "no_hit_questions": len(negatives),
        "no_hit_false_positive_rate": round(sum(1 for _, h in negatives if any(getattr(x, "confident", True) for x in h)) / (len(negatives) or 1), 3),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", type=Path, default=None)
    ap.add_argument("--queries", type=Path)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only-queries", action="store_true", help="skip the generated queries; ask only the --queries file")
    ap.add_argument("--show-misses", action="store_true", help="print each missed question with the top 3 notes returned")
    args = ap.parse_args(argv)
    s = get_settings()
    root = args.vault or s.vault_dir
    if not root.exists():
        print(f"no vault at {root}; nothing to measure")
        return 0
    vault = build_search_vault(root, s.db_path)
    vault.index.warm_sync()  # without this a cold cache silently measures BM25 only
    from oni.vault.embed import NullEmbedder
    mode = "BM25 only (install .[semantic])" if isinstance(vault.index.embedder, NullEmbedder) else f"semantic ({vault.index.embedder.slug}) + BM25" + (" + rerank" if hasattr(vault.index.reranker, "load") else "")
    print(f"retrieval: {mode}")
    pairs: list[tuple[str, str | None]] = [] if args.only_queries else list(generated_queries(vault, args.limit))
    if args.queries:
        pairs += [(q, e) for q, e in json.loads(args.queries.read_text())]
    if not pairs:
        print("no questions to ask (vault has no long notes and no --queries given)")
        return 0
    print(json.dumps(evaluate(vault, pairs), indent=2))
    if args.show_misses:
        for q, e in pairs:
            top = [h.path for h in vault.search(q)][:3]
            if (e and not any(_matches(e, p) for p in top[:1])) or (not e and any(getattr(h, "confident", True) for h in vault.search(q))):
                print(f"\n{'MISS' if e else 'NO-HIT RETURNED RESULTS'}: {q}\n  expected: {e}\n  got: {top}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
