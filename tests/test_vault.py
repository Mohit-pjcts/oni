import re
import zlib
from datetime import datetime

import numpy as np
import pytest

from oni.vault import Vault, is_oni_authored
from oni.vault.core import HKT
from oni.vault.embed import NullEmbedder
from oni.vault.index import chunk_note, outline, read_section

ONI = "---\noni: true\ncreated: 2026-01-01\n---\n\n"
HUMAN = "---\ncreated: 2026-01-01\n---\n\n"

# synonym groups -> one dimension each, so "automobile" and "car" embed identically
GROUPS = [{"car", "automobile", "vehicle"}, {"exam", "test", "finals"}, {"dog", "puppy", "biscuit"}]


HASH_DIMS = 512


class LexiconEmbedder:
    """Synonym groups get a shared strong dimension; every other word lands in a hashed bucket,
    so texts that share no words and no synonyms are (almost surely) dissimilar."""

    loaded = True

    def encode(self, texts):
        out = np.zeros((len(texts), len(GROUPS) + HASH_DIMS), dtype=np.float32)
        for i, text in enumerate(texts):
            words = set(re.findall(r"[a-z0-9]+", text.lower()))
            for g, group in enumerate(GROUPS):
                if words & group:
                    out[i, g] = 3.0
            for w in words:
                out[i, len(GROUPS) + zlib.crc32(w.encode()) % HASH_DIMS] += 0.3
            out[i, len(GROUPS)] += 1e-3  # never a zero vector
        out /= np.linalg.norm(out, axis=1, keepdims=True)
        return out


def note(root, rel, body, oni=True):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text((ONI if oni else HUMAN) + body)
    return p


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    note(root, "Mohit — Agent Profile (read first).md", "# Profile\nLikes terse answers.\n")
    note(root, "Projects/Oni.md", "# Oni\nPersonal assistant.\n\n## Engine\nUses the Claude Agent SDK.\n\n## Voice\nElevenLabs voice.\n")
    note(root, "Life Admin/Garage.md", "# Garage\nThe automobile needs an oil change in March.\n")
    note(root, "Courses/MATH2014.md", "# MATH2014\nFinals on 15 December.\n", oni=False)
    note(root, "Inbox.md", "# Inbox\n\nQuick captures land here.\n\n- (empty — 7 Dec 2026)\n")
    note(root, "Write-back Log.md", "# Write-back Log\n\nAppend-only.\n\n- **2026-12-01 10:00 HKT**: older entry.\n")
    note(root, "_trash/Gone.md", "# Gone\nsecret-trash-content\n")
    note(root, "_conflicts/Clash.md", "# Clash\nsecret-conflict-content\n")
    return Vault(root, cache_path=tmp_path / "cache.npz", embedder=LexiconEmbedder())


def test_chunking_keeps_headings_and_outline():
    chunks = chunk_note("Oni", "Oni.md", "# Oni\nintro\n\n## Engine\nSDK details here\n")
    assert {c.heading for c in chunks} == {"Oni", "Engine"}
    assert [h for _, _, h in outline("# A\n```\n# not a heading\n```\n## B\n")] == ["A", "B"]
    assert read_section("# A\nx\n## B\ny\n# C\nz\n", "B").startswith("## B")


def test_search_returns_citable_paths_and_headings(vault):
    hits = vault.search("Claude Agent SDK")
    top = hits[0]
    assert top.path == "Projects/Oni.md" and top.heading == "Engine"
    assert "Projects/Oni.md › Engine" in vault.format_hits("Claude Agent SDK", hits)


def test_search_finds_a_paraphrase_through_dense_retrieval(vault):
    hits = vault.search("vehicle")  # note says "automobile": no shared word, shared meaning
    assert hits and hits[0].path == "Life Admin/Garage.md" and not hits[0].exact


def test_bm25_only_misses_that_paraphrase(vault):
    bm25_only = Vault(vault.root, embedder=NullEmbedder())
    assert not any(h.path == "Life Admin/Garage.md" for h in bm25_only.search("vehicle"))


def test_search_never_returns_reserved_folders_or_no_hit_garbage(vault):
    assert not [h for h in vault.search("secret-trash-content")]
    assert not [h for h in vault.search("secret-conflict-content")]
    assert vault.format_hits("zzzqqq", vault.search("zzzqqq")) == "No notes found matching 'zzzqqq'."


def test_exact_phrase_hit_is_marked_exact_and_snippet_has_the_phrase(vault):
    (hit,) = [h for h in vault.search("oil change") if h.path == "Life Admin/Garage.md"]
    assert hit.exact and "oil change" in hit.snippet


def test_resolve_by_title_or_path_and_blocks_traversal(vault, tmp_path):
    assert vault.resolve("Oni").name == "Oni.md"
    assert vault.resolve("Projects/Oni.md").name == "Oni.md"
    assert vault.resolve("Projects/Oni").name == "Oni.md"
    (tmp_path / "outside.md").write_text("x")
    assert vault.resolve("../outside.md") is None
    assert vault.resolve("_trash/Gone.md") is None and vault.resolve("Gone") is None


def test_read_section_query_and_missing(vault):
    assert "Claude Agent SDK" in vault.read("Oni", section="Engine")
    assert "Error: no heading" in vault.read("Oni", section="Nope")
    assert "Error: no note" in vault.read("Does Not Exist")
    out = vault.read("Oni", query="ElevenLabs voice")
    assert "ElevenLabs" in out and "Projects/Oni.md" in out


def test_long_human_note_is_cut_with_an_outline(vault):
    note(vault.root, "Big.md", "# Big\n" + ("filler line\n\n" * 3000) + "## Tail\nend\n", oni=False)
    out = vault.read("Big")
    assert "[CUT:" in out and "Tail" in out


def test_create_links_related_and_refuses_duplicates(vault):
    msg = vault.create("Garage Oil Plan", "ideas")
    assert "linked" in msg and "[[Garage]]" in (vault.root / "Garage Oil Plan.md").read_text()
    assert is_oni_authored((vault.root / "Garage Oil Plan.md").read_text())
    assert vault.create("Garage Oil Plan", "again").startswith("Error: a note titled")
    assert vault.create("   ", "x").startswith("Error")


def test_update_and_delete_refuse_notes_mohit_wrote(vault):
    assert vault.update("MATH2014", "new body").startswith("Error")
    assert vault.delete("MATH2014").startswith("Error")
    assert (vault.root / "Courses/MATH2014.md").exists()
    assert "Updated" in vault.update("Oni", "# Oni\nrewritten\n")
    assert "updated:" in (vault.root / "Projects/Oni.md").read_text()


def test_delete_moves_to_trash_and_drops_out_of_search(vault):
    assert "moved to _trash" in vault.delete("Garage")
    assert not (vault.root / "Life Admin/Garage.md").exists()
    assert (vault.root / "_trash/Life Admin/Garage.md").exists()
    assert not [h for h in vault.search("oil change")]


NOW = datetime(2026, 12, 14, 9, 30, tzinfo=HKT)


def test_writeback_to_inbox_is_dated_sourced_newest_first_and_logged(vault):
    msg = vault.writeback("Mohit prefers answers under five lines", "chat 2026-12-14")
    inbox = (vault.root / "Inbox.md").read_text()
    log = (vault.root / "Write-back Log.md").read_text()
    assert "Recorded in 'Inbox.md' and logged" in msg
    assert "(empty" not in inbox  # placeholder removed
    assert "Mohit prefers answers under five lines [chat 2026-12-14]" in inbox
    assert log.index("added to [[Inbox]]") < log.index("older entry")  # newest at the top
    assert log.count("added to [[Inbox]]") == 1  # exactly one log line


def test_writeback_to_a_canonical_oni_note_appends_under_updates(vault):
    vault.writeback("Voice agent will use client tools", "chat", note="Oni", now=NOW)
    text = (vault.root / "Projects/Oni.md").read_text()
    assert "## Updates" in text and "- 2026-12-14: Voice agent will use client tools [chat]" in text
    assert "updated: 2026-12-14" in text
    assert "2026-12-14 09:30 HKT" in (vault.root / "Write-back Log.md").read_text()


def test_writeback_never_writes_into_a_note_mohit_wrote(vault):
    before = (vault.root / "Courses/MATH2014.md").read_text()
    msg = vault.writeback("Exam moved to 16 December", "chat", note="MATH2014")
    assert "not Oni-authored, so it went to the Inbox" in msg
    assert (vault.root / "Courses/MATH2014.md").read_text() == before
    assert "Exam moved to 16 December" in (vault.root / "Inbox.md").read_text()


def test_writeback_unknown_note_falls_back_to_inbox_and_dedupes(vault):
    assert "went to the Inbox" in vault.writeback("Fact one", "chat", note="No Such Note")
    again = vault.writeback("fact ONE", "chat", note="No Such Note")
    assert again.startswith("Already recorded")
    assert (vault.root / "Write-back Log.md").read_text().count("Fact one") == 1


def test_writeback_creates_missing_inbox_and_log(tmp_path):
    v = Vault(tmp_path / "fresh", embedder=NullEmbedder())
    assert "Recorded" in v.writeback("First fact", "chat")
    assert (v.root / "Inbox.md").exists() and (v.root / "Write-back Log.md").exists()
    assert v.writeback("   ", "chat").startswith("Error")
