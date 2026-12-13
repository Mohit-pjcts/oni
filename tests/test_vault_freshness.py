import time

from oni.vault import Vault, index as ix
from oni.vault.embed import NullEmbedder


def test_oni_writes_are_searchable_immediately(tmp_path):
    v = Vault(tmp_path, embedder=NullEmbedder())
    v.create("Garage", "The torque wrench lives on the bench.")
    assert any("Garage" in h.path for h in v.search("torque wrench"))
    v.update("Garage", "The ratchet lives in the red drawer.")
    assert any("Garage" in h.path for h in v.search("ratchet red drawer"))
    assert not v.search("torque wrench")
    v.delete("Garage")
    assert not v.search("ratchet red drawer")


def test_edits_made_elsewhere_show_up_within_the_freshness_window(tmp_path, monkeypatch):
    monkeypatch.setattr(ix, "_FRESHNESS_S", 0.2)
    v = Vault(tmp_path, embedder=NullEmbedder())
    (tmp_path / "A.md").write_text("# A\n\nfirst note about kayaks\n")
    assert v.search("kayaks")
    (tmp_path / "B.md").write_text("# B\n\nsecond note about trombones\n")
    time.sleep(0.3)
    assert v.search("trombones")


def test_search_does_not_rewalk_the_disk_on_every_query(tmp_path, monkeypatch):
    v = Vault(tmp_path, embedder=NullEmbedder())
    (tmp_path / "A.md").write_text("# A\n\nkayaks and canoes\n")
    v.search("kayaks")
    calls = []
    real = v.index._notes
    monkeypatch.setattr(v.index, "_notes", lambda: calls.append(1) or real())
    for _ in range(5):
        v.search("kayaks")
    assert calls == []


def test_search_many_merges_phrasings_and_boosts_agreement(tmp_path):
    v = Vault(tmp_path, embedder=NullEmbedder())
    (tmp_path / "Offer.md").write_text("# Offer\n\nThe internship offer pays 12,800 a month and starts on 16 Dec.\n")
    (tmp_path / "Chat.md").write_text("# Chat\n\nWe talked about the weather and an internship briefly.\n")
    assert not v.search("which job did I say yes to")  # different words: a single phrasing misses
    hits = v.search_many(["which job did I say yes to", "internship offer", "12,800"])
    assert hits[0].path == "Offer.md"
    assert v.search_many([]) == [] and v.search_many(["  ", ""]) == []
    assert v.search_many(["internship offer"]) == v.search("internship offer")
