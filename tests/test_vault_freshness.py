import time

from oni.vault import Vault
from oni.vault import index as ix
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


# -- usage log (which note did a search lead to) -------------------------------------------------
def test_usage_log_pairs_a_read_with_the_search_before_it(tmp_path):
    from oni.vault.usage_log import UsageLog

    t = [1000.0]
    log = UsageLog(tmp_path / "u.sqlite", clock=lambda: t[0])
    log.record_search("sohan", None, ["People/Sohan.md", "Sohan — CV.md"], True)
    t[0] += 5
    log.record_read("Sohan — CV.md")  # 2nd result
    log.record_search("moodle", ["course links"], ["A.md"], False)
    t[0] += 5
    log.record_read("B.md")  # not in the results
    log.record_read("Mohit — Agent Profile (read first).md")  # housekeeping read: not a label
    t[0] += 2000
    log.record_read("C.md")  # too late to belong to any search
    pairs = log.pairs()
    assert [(p["query"], p["read"], p["rank"]) for p in pairs] == [("sohan", "Sohan — CV.md", 2), ("moodle", "B.md", None)]
    s = log.stats()
    assert s["searches"] == 2 and s["read_was_top_1"] == 0.0 and s["read_was_top_3"] == 0.5 and s["read_not_in_results"] == 0.5


async def test_search_and_read_tools_log_and_a_broken_log_never_breaks_search(tmp_path):
    from oni.tools.server import build_server
    from oni.vault.usage_log import UsageLog

    from .test_tools import call, make_ctx

    ctx, _ = make_ctx(tmp_path)
    ctx.vault.create("Colours", "Mohit's favourite colour is teal.")
    ctx.usage = UsageLog(tmp_path / "u.sqlite")
    server = build_server(ctx)
    assert "Colours" in await call(server, "search_vault", query="favourite colour teal")
    await call(server, "read_vault_note", note="Colours")
    [pair] = ctx.usage.pairs()
    assert pair["query"] == "favourite colour teal" and pair["read"].endswith("Colours.md") and pair["rank"] == 1

    ctx.usage._db = None  # sabotage: every log write now raises inside the logger
    assert "Colours" in await call(server, "search_vault", query="favourite colour teal")  # search still works
