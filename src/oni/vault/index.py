"""Chunk-level hybrid retrieval over a Vault (ported from v1's ``vault_index.py``).

Heading-aware chunks (every chunk keeps its note path and heading, so answers can cite the
file), BM25 plus dense retrieval fused with Reciprocal Rank Fusion, best chunk as the unit
returned. BM25 needs no model and is rebuilt when a stat-based signature of the vault changes;
chunk embeddings are cached by content hash. With embeddings missing, search answers BM25-only
and finishes embedding in a background thread. Both retrievers are local.

Differences from v1: state lives on a :class:`VaultIndex` instance (no module globals), the
root and embedder are injected, and v1's older title+500-chars semantic pass is dropped:
chunk-level hybrid covers it (see STEPS.md).
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from oni.vault.embed import Embedder, NullEmbedder
from oni.vault.rerank import NullReranker, Reranker

log = logging.getLogger(__name__)

RESERVED_DIR_NAMES = ("_conflicts", "_trash")

CHUNK_CHARS = 800
CHUNK_OVERLAP = 100
FULL_READ_CHARS = 20_000  # longer notes are cut on a plain read (with an outline)

_BM25_K1, _BM25_B = 1.5, 0.75
_RRF_K = 60
_BM25_WEIGHT, _DENSE_WEIGHT = 2.0, 1.0  # keyword-style queries dominate on a personal vault
_MIN_DENSE_SIMILARITY = 0.45  # measured: 0.3 let weak dense hits outvote exact keywords (STEPS 21)
_CANDIDATES = 20
_FRESHNESS_S = 2.0
_RERANK_N = 10  # candidates re-scored by the cross-encoder
_RERANK_MIN_TOKENS = 3  # shorter queries are keyword lookups, where the question-trained cross-encoder hurts (STEPS 23)
_RERANK_HYBRID_SHARE = 0.3  # final order = 70% cross-encoder rank + 30% hybrid rank (measured, STEPS 22)
_LOW_CONFIDENCE_SCORE = -6.0  # best cross-encoder score below this => nothing in the Vault clearly answers the query
_TITLE_WEIGHT = 0.0  # RRF weight of the note-title overlap ranking (0 = off)
_LOG_DEMOTION = 2.5  # places a dated log drops in the final order, so the note a fact lives in comes first (STEPS 73)
_LOG_WORDS = frozenset({"log", "logs", "diary", "daily"})  # unless the question asks for one
_MIN_COVERAGE = 0.0  # a note needs this idf-weighted share of the query's words in its best passage ...
_STRONG_DENSE = 1.1  # ... or a dense similarity at least this high, else it is dropped (1.1 = never rescues)
_LOG_NOTES = ("Write-back Log.md", "Inbox.md")
_SYNC_EMBED_LIMIT = 200

_STOPWORDS = frozenset(
    ["the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "was", "were", "be", "been", "it", "this", "that", "as", "at", "by", "from", "your", "you", "i", "my", "me", "we", "our", "they", "their", "he", "she", "his", "her", "not", "but", "if", "then", "so", "do", "does", "did", "have", "has", "had", "will", "would", "can", "could", "should", "about", "into", "over", "than", "which", "who", "what", "when", "where", "how", "also", "just", "more", "most", "some", "any", "all", "one", "two", "there", "here", "these", "those", "up", "out", "no", "yes"]
)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-']+")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_SPLIT_HEADING = re.compile(r"^(?=#{1,3} )", re.MULTILINE)
_FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def tokenize(text: str) -> list[str]:
    return [w for w in _TOKEN.findall(text.lower()) if w not in _STOPWORDS]


def in_reserved_dir(path: Path, root: Path) -> bool:
    """True if ``path`` is under ``_conflicts/`` or ``_trash/`` at the top of ``root``."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return bool(parts) and parts[0] in RESERVED_DIR_NAMES


def strip_frontmatter(content: str) -> str:
    return _FRONTMATTER.sub("", content, count=1)


def card(content: str) -> tuple[list[str], str]:
    """A note's other names and its one-line summary, from the front matter (``aliases``, ``summary``)."""
    match = _FRONTMATTER.match(content)
    if match is None or ("aliases:" not in match[0] and "summary:" not in match[0]):
        return [], ""
    try:
        meta = yaml.safe_load(match[0].strip().strip("-")) or {}
    except yaml.YAMLError:
        return [], ""
    if not isinstance(meta, dict):
        return [], ""
    names = meta.get("aliases") or []
    names = [names] if isinstance(names, str) else names if isinstance(names, list) else []
    return [str(n) for n in names if n], " ".join(str(meta.get("summary") or "").split())


@dataclass(frozen=True)
class Chunk:
    title: str
    relpath: str
    heading: str  # level 1-3 heading the chunk sits under ("" before the first)
    start: int  # offsets into the note body (front matter removed)
    end: int
    position: int
    text: str  # what is indexed: title, heading, then the body slice

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:24]

    @property
    def snippet(self) -> str:
        """The chunk body without the title/heading prefix, whitespace-collapsed."""
        body = self.text[len(self.title) + 1 :]
        if self.heading and body.startswith(self.heading):
            body = body[len(self.heading) + 1 :]
        return " ".join(body.split())


def chunk_note(title: str, relpath: str, content: str) -> list[Chunk]:
    """Heading-aware windows of CHUNK_CHARS with CHUNK_OVERLAP; always at least one chunk."""
    body = strip_frontmatter(content)
    cuts = sorted({0, *(m.start() for m in _SPLIT_HEADING.finditer(body))})
    edges = [*cuts, len(body)]
    chunks: list[Chunk] = []
    names, summary = card(content)
    if names or summary:  # a passage of its own, so a nickname or the gist finds the note
        about = " ".join(filter(None, ["Also called " + ", ".join(names) + "." if names else "", summary]))
        chunks.append(Chunk(title, relpath, "", 0, 0, 0, f"{title}\n{about}"))
    step = CHUNK_CHARS - CHUNK_OVERLAP
    for s, e in pairwise(edges):
        part = body[s:e]
        first = part.lstrip().split("\n", 1)[0]
        heading = first.lstrip("#").strip() if first.startswith("#") else ""
        if not part.strip():
            continue
        for j in range(0, len(part), step):
            seg = part[j : j + CHUNK_CHARS]
            if len(seg.strip()) <= 40 and chunks and j:
                continue
            text = f"{title}\n{heading}\n{seg}" if heading else f"{title}\n{seg}"
            chunks.append(Chunk(title, relpath, heading, s + j, s + j + len(seg), len(chunks), text))
            if j + CHUNK_CHARS >= len(part):
                break
    if not chunks:
        chunks.append(Chunk(title, relpath, "", 0, 0, 0, title))
    return chunks


def outline(body: str) -> list[tuple[int, int, str]]:
    """(level, offset, heading) per markdown heading, ignoring lines inside code fences."""
    fences = [m.start() for m in re.finditer(r"^```", body, re.MULTILINE)]
    out = []
    for m in _HEADING.finditer(body):
        if sum(1 for f in fences if f < m.start()) % 2:
            continue
        out.append((len(m.group(1)), m.start(), m.group(2).strip()))
    return out


def read_section(body: str, section: str) -> str | None:
    """Text under the heading matching ``section`` (exact, else substring), to the next heading
    of the same or higher level. None if no heading matches."""
    heads = outline(body)
    want = section.strip().lower().lstrip("# ").strip()
    pick = next((h for h in heads if h[2].lower() == want), None) or next(
        (h for h in heads if want in h[2].lower()), None
    )
    if pick is None:
        return None
    level, start, _ = pick
    end = next((off for lvl, off, _ in heads if off > start and lvl <= level), len(body))
    return body[start:end].rstrip()


@dataclass
class _Snapshot:
    chunks: list[Chunk]
    bodies: dict[str, str]
    by_note: dict[str, list[int]]
    postings: dict[str, tuple[np.ndarray, np.ndarray]]
    lengths: np.ndarray
    avg_length: float
    signature: tuple[Any, ...]
    matrix: np.ndarray | None = None
    titles: Any = None  # lazily built: (note -> title tokens, token -> idf)
    lock: threading.Lock = field(default_factory=threading.Lock)


class VaultIndex:
    """BM25 + dense hybrid index over one vault directory."""

    def __init__(self, root: Path, cache_path: Path | None = None, embedder: Embedder | None = None,
                 reranker: Reranker | None = None):
        self.root = root
        self.cache_path = cache_path
        self.embedder: Embedder = embedder or NullEmbedder()
        self.reranker: Reranker = reranker or NullReranker()
        self._state: _Snapshot | None = None
        self._lock = threading.RLock()
        self._emb_cache: dict[str, np.ndarray] | None = None
        self._warm_thread: threading.Thread | None = None
        self._checked_at = 0.0

    # ---------------------------------------------------------------- snapshot

    def _notes(self) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(p for p in self.root.rglob("*.md") if not in_reserved_dir(p, self.root))

    def _signature(self, paths: list[Path]) -> tuple[Any, ...]:
        sig = []
        for p in paths:
            try:
                st = p.stat()
            except OSError:
                continue
            sig.append((str(p.relative_to(self.root)), st.st_mtime_ns, st.st_size))
        return tuple(sig)

    def _build(self, paths: list[Path], signature: tuple[Any, ...]) -> _Snapshot:
        chunks: list[Chunk] = []
        bodies: dict[str, str] = {}
        for p in paths:
            try:
                content = p.read_text()
            except (OSError, UnicodeDecodeError):
                continue
            rel = str(p.relative_to(self.root))
            bodies[rel] = strip_frontmatter(content)
            chunks.extend(chunk_note(p.stem, rel, content))
        by_note: dict[str, list[int]] = {}
        tf_by_term: dict[str, list[tuple[int, int]]] = {}
        lengths = np.zeros(len(chunks), dtype=np.float32)
        for i, c in enumerate(chunks):
            by_note.setdefault(c.relpath, []).append(i)
            counts = Counter(tokenize(c.text))
            lengths[i] = sum(counts.values())
            for term, n in counts.items():
                tf_by_term.setdefault(term, []).append((i, n))
        postings = {
            term: (np.array([i for i, _ in rows], dtype=np.int32), np.array([n for _, n in rows], dtype=np.float32))
            for term, rows in tf_by_term.items()
        }
        avg = float(lengths.mean()) if len(chunks) else 1.0
        return _Snapshot(chunks, bodies, by_note, postings, lengths, avg or 1.0, signature)

    def invalidate(self) -> None:
        """Force the next snapshot() to re-check the disk (called after Oni's own writes)."""
        self._checked_at = 0.0

    def snapshot(self) -> _Snapshot:
        """Current index, rebuilt only when a note was added, edited, renamed or removed.

        The disk is re-checked at most every ``_FRESHNESS_S`` seconds (walking and stat-ing hundreds of
        files per query was ~40% of search time); Oni's own writes invalidate it immediately, and edits made
        elsewhere (Obsidian, git) show up within that window."""
        now = time.monotonic()
        if self._state is not None and now - self._checked_at < _FRESHNESS_S:
            return self._state
        self._checked_at = now
        paths = self._notes()
        signature = self._signature(paths)
        with self._lock:
            if self._state is None or self._state.signature != signature:
                self._state = self._build(paths, signature)
            return self._state

    # -------------------------------------------------------------- embeddings

    def _load_cache(self) -> dict[str, np.ndarray]:
        if self._emb_cache is not None:
            return self._emb_cache
        cache: dict[str, np.ndarray] = {}
        if self.cache_path and self.cache_path.is_file():
            try:
                data = np.load(self.cache_path, allow_pickle=False)
                cache = {str(k): e for k, e in zip(data["keys"], data["embeddings"], strict=True)}
            except Exception:  # noqa: BLE001 - a cache is an optimisation, never a dependency
                cache = {}
        self._emb_cache = cache
        return cache

    def _save_cache(self, live: set[str]) -> None:
        if not self.cache_path:
            return
        cache = self._load_cache()
        for stale in set(cache) - live:
            del cache[stale]
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            keys = np.array(list(cache))
            emb = np.array([cache[k] for k in keys], dtype=np.float32) if cache else np.zeros((0, 1), np.float32)
            np.savez(self.cache_path, keys=keys, embeddings=emb)
        except OSError:
            pass

    def _embed_missing(self, snap: _Snapshot) -> None:
        with snap.lock:
            cache = self._load_cache()
            missing: dict[str, str] = {}
            for c in snap.chunks:
                if c.hash not in cache:
                    missing.setdefault(c.hash, c.text)
            if missing:
                keys = list(missing)
                vectors = self.embedder.encode([missing[k] for k in keys])
                for k, v in zip(keys, vectors, strict=True):
                    cache[k] = v
                self._save_cache({c.hash for c in snap.chunks})
            snap.matrix = np.stack([cache[c.hash] for c in snap.chunks]) if snap.chunks else None

    def _dense_matrix(self, snap: _Snapshot) -> np.ndarray | None:
        if isinstance(self.embedder, NullEmbedder):
            return None
        if snap.matrix is not None:
            return snap.matrix
        cache = self._load_cache()
        n_missing = len({c.hash for c in snap.chunks if c.hash not in cache})
        if n_missing == 0 or (n_missing <= _SYNC_EMBED_LIMIT and self.embedder.loaded):
            try:
                self._embed_missing(snap)
            except Exception:
                log.exception("vault chunk embedding failed")
                return None
            return snap.matrix
        self.warm_in_background()
        return None

    def _warm(self) -> None:
        try:
            self._embed_missing(self.snapshot())
        except Exception:
            log.exception("vault index warm-up failed")

    def warm_sync(self) -> None:
        """Embed every missing chunk now, blocking (evals and one-off scripts; servers use warm_in_background)."""
        if not isinstance(self.embedder, NullEmbedder):
            self._embed_missing(self.snapshot())

    def warm_in_background(self) -> None:
        """Embed missing chunks off the request path (call once at startup)."""
        for model in (self.reranker, self.embedder):
            if hasattr(model, "load"):
                threading.Thread(target=model.load, name="vault-model-load", daemon=True).start()
        if isinstance(self.embedder, NullEmbedder):
            return
        with self._lock:
            if self._warm_thread is not None and self._warm_thread.is_alive():
                return
            self._warm_thread = threading.Thread(target=self._warm, name="vault-index-warm", daemon=True)
            self._warm_thread.start()

    # --------------------------------------------------------------- retrieval

    def bm25(self, snap: _Snapshot, query: str) -> np.ndarray:
        n = len(snap.chunks)
        scores = np.zeros(n, dtype=np.float32)
        for term in set(tokenize(query)):
            posting = snap.postings.get(term)
            if posting is None:
                continue
            idx, tf = posting
            idf = math.log(1 + (n - len(idx) + 0.5) / (len(idx) + 0.5))
            norm = _BM25_K1 * (1 - _BM25_B + _BM25_B * snap.lengths[idx] / snap.avg_length)
            scores[idx] += idf * tf * (_BM25_K1 + 1) / (tf + norm)
        return scores

    def dense(self, snap: _Snapshot, query: str) -> np.ndarray | None:
        matrix = self._dense_matrix(snap)
        if matrix is None:
            return None
        try:
            encode_query = getattr(self.embedder, "encode_query", self.embedder.encode)
            return matrix @ encode_query([query])[0]
        except Exception:
            log.exception("vault query embedding failed")
            return None

    @staticmethod
    def _note_ranking(snap: _Snapshot, scores: np.ndarray, floor: float, limit: int) -> list[tuple[str, int]]:
        best: dict[str, int] = {}
        for i in np.argsort(-scores)[: limit * 6]:
            if scores[i] <= floor:
                break
            rel = snap.chunks[i].relpath
            if rel not in best:
                best[rel] = int(i)
            if len(best) >= limit:
                break
        return list(best.items())

    @staticmethod
    def _is_log(rel: str) -> bool:
        return (rel.removeprefix("System/") in _LOG_NOTES or rel.removeprefix("Journal/").startswith("Daily Logs/")
                or rel.endswith("Working Log.md"))

    def _title_ranking(self, snap: _Snapshot, query: str) -> list[tuple[str, int]]:
        """Notes whose TITLE words appear in the query, best covered title first (idf-weighted)."""
        qt = set(tokenize(query))
        if not qt:
            return []
        if snap.titles is None:
            toks = {rel: set(tokenize(snap.chunks[ids[0]].title)) for rel, ids in snap.by_note.items() if ids}
            df = Counter(t for ts in toks.values() for t in ts)
            snap.titles = (toks, {t: math.log(1 + len(toks) / c) for t, c in df.items()})
        toks, idf = snap.titles
        scored = []
        for rel, ts in toks.items():
            hit = qt & ts
            if hit:
                scored.append((sum(idf[t] for t in hit) / sum(idf[t] for t in ts), rel))
        scored.sort(reverse=True)
        return [(rel, snap.by_note[rel][0]) for _, rel in scored[:_CANDIDATES]]

    def _coverage(self, snap: _Snapshot, qt: set[str], chunk_i: int) -> float:
        """idf-weighted share of the query's distinct words present in one chunk (absent words count in full)."""
        n = len(snap.chunks)
        total = got = 0.0
        for t in qt:
            posting = snap.postings.get(t)
            df = 0 if posting is None else len(posting[0])
            w = math.log(1 + (n - df + 0.5) / (df + 0.5))
            total += w
            if posting is not None and chunk_i in set(posting[0].tolist()):
                got += w
        return got / total if total else 0.0

    def search(self, query: str, *, top_k: int = 8) -> list[tuple[Chunk, float]]:
        """Notes best matching ``query`` (see ``search_scored``, which also says how confident the match is)."""
        return self.search_scored(query, top_k=top_k)[0]

    def search_scored(self, query: str, *, top_k: int = 8) -> tuple[list[tuple[Chunk, float]], bool]:
        """Like ``search`` but returns ``(results, confident)``. ``confident`` is False when a reranker ran and
        even its best passage scored as irrelevant: the results are then only the nearest notes. Never empties
        the list: dropping them cost real answers in measurement (STEPS 22), so the caller flags instead.

        Notes best matching ``query``, each with its best chunk (BM25 + dense via RRF).

        Dense candidates must clear a similarity floor and BM25 candidates must share a query
        term, so an unrelated query returns nothing instead of the least-bad notes."""
        snap = self.snapshot()
        if not snap.chunks or not query.strip():
            return [], True
        lists = [(_BM25_WEIGHT, self._note_ranking(snap, self.bm25(snap, query), 0.0, _CANDIDATES))]
        dense = self.dense(snap, query)
        if dense is not None:
            lists.append((_DENSE_WEIGHT, self._note_ranking(snap, dense, _MIN_DENSE_SIMILARITY, _CANDIDATES)))
        if _TITLE_WEIGHT:
            lists.append((_TITLE_WEIGHT, self._title_ranking(snap, query)))
        fused: dict[str, float] = {}
        best_chunk: dict[str, int] = {}
        for weight, ranking in lists:
            for rank, (rel, chunk_i) in enumerate(ranking, 1):
                fused[rel] = fused.get(rel, 0.0) + weight / (_RRF_K + rank)
                best_chunk.setdefault(rel, chunk_i)  # BM25's pick wins when both found the note
        ordered = sorted(fused, key=lambda r: -fused[r])
        if _MIN_COVERAGE > 0:
            qt = set(tokenize(query))
            ordered = [r for r in ordered
                       if self._coverage(snap, qt, best_chunk[r]) >= _MIN_COVERAGE
                       or (dense is not None and float(dense[best_chunk[r]]) >= _STRONG_DENSE)]
        confident = True
        if (not isinstance(self.reranker, NullReranker) and ordered
                and len(tokenize(query)) >= _RERANK_MIN_TOKENS):
            head, confident = self._rerank(query, snap, ordered[:_RERANK_N], best_chunk)
            ordered = head + ordered[_RERANK_N:]
        return [(snap.chunks[best_chunk[r]], fused[r]) for r in ordered[:top_k]], confident

    def _rerank(self, query: str, snap: _Snapshot, notes: list[str], best_chunk: dict[str, int]) -> tuple[list[str], bool]:
        """Re-order the candidate notes with the cross-encoder; also whether the best one scored as relevant."""
        try:
            scores = self.reranker.score(query, [self._with_card(snap, r, best_chunk[r]) for r in notes])
        except Exception:
            log.exception("vault rerank failed; keeping the hybrid order")
            return notes, True
        ce_rank = np.argsort(np.argsort(-scores))
        blend = _RERANK_HYBRID_SHARE * np.arange(len(notes)) + (1 - _RERANK_HYBRID_SHARE) * ce_rank
        order = np.argsort(blend, kind="stable")
        if not _LOG_WORDS & set(tokenize(query)):
            place = [p + (_LOG_DEMOTION if self._is_log(notes[i]) else 0.0) for p, i in enumerate(order)]
            order = order[np.argsort(place, kind="stable")]
        return [notes[i] for i in order], float(scores.max()) >= _LOW_CONFIDENCE_SCORE

    @staticmethod
    def _with_card(snap: _Snapshot, rel: str, chunk_i: int) -> str:
        """A passage with its note's names and summary in front, so the cross-encoder knows whose passage it is."""
        chunk, first = snap.chunks[chunk_i], snap.chunks[snap.by_note[rel][0]]
        if first.end or first is chunk or "\n" not in first.text:  # no card, or the card itself matched
            return chunk.text
        return first.text + chunk.text[len(chunk.title):]

    def read_relevant(self, relpath: str, query: str, *, top_chunks: int = 3, neighbours: int = 1) -> str | None:
        """The ``top_chunks`` chunks of one note best matching ``query``, widened by neighbours and
        merged in position order. None if the note is not indexed."""
        snap = self.snapshot()
        ids = snap.by_note.get(relpath)
        if not ids:
            return None
        bm = self.bm25(snap, query)[ids]
        dense = self.dense(snap, query)
        fused = np.zeros(len(ids))
        for weight, scores, floor in (
            (_BM25_WEIGHT, bm, 0.0),
            (_DENSE_WEIGHT, None if dense is None else dense[ids], _MIN_DENSE_SIMILARITY),
        ):
            if scores is None:
                continue
            for rank, k in enumerate(np.argsort(-scores), 1):
                if scores[k] > floor:
                    fused[k] += weight / (_RRF_K + rank)
        order = [int(k) for k in np.argsort(-fused) if fused[k] > 0][:top_chunks]
        if not order:
            return ""
        keep: set[int] = set()
        for k in order:
            keep.update(range(max(0, k - neighbours), min(len(ids), k + neighbours + 1)))
        body = snap.bodies[relpath]
        spans: list[list[int]] = []
        for k in sorted(keep):
            c = snap.chunks[ids[k]]
            if spans and c.start <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], c.end)
            else:
                spans.append([c.start, c.end])
        return "\n\n[…]\n\n".join(body[s:e].strip() for s, e in spans)
