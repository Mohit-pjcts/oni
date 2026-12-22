import numpy as np

from oni.vault import Vault
from oni.vault import index as ix
from oni.vault.embed import NullEmbedder
from oni.vault.rerank import NullReranker, default_reranker


class FakeReranker:
    """Scores a passage by how many of a fixed list of 'answer' words it contains."""

    loaded = True

    def __init__(self, answer_words, base=-10.0, boom=False):
        self.answer_words, self.base, self.boom, self.calls = answer_words, base, boom, 0

    def score(self, query, passages):
        self.calls += 1
        if self.boom:
            raise RuntimeError("model exploded")
        return np.array([self.base + 8 * sum(w in p.lower() for w in self.answer_words) for p in passages], dtype=np.float32)


def vault(tmp_path, reranker):
    (tmp_path / "Offer.md").write_text("# Offer\n\nI accepted the internship and the pay is 9,400 per month.\n")
    (tmp_path / "Search.md").write_text("# Search\n\nInternship search log: internship postings internship deadlines internship tracker.\n")
    (tmp_path / "Other.md").write_text("# Other\n\nSomething about an internship in passing.\n")
    return Vault(tmp_path, embedder=NullEmbedder(), reranker=reranker)


def test_reranker_promotes_the_passage_that_actually_answers(tmp_path):
    q = "internship postings deadlines tracker"  # 4 content words, so the reranker applies; keywords favour Search.md
    plain = vault(tmp_path, NullReranker())
    assert plain.search(q)[0].path == "Search.md"  # keyword density wins without a reranker
    ranked = vault(tmp_path, FakeReranker(["accepted", "9,400"]))
    assert ranked.search(q)[0].path == "Offer.md"


def test_low_scores_flag_low_confidence_but_never_drop_results(tmp_path):
    q = "pay accepted internship"  # not a verbatim phrase in any note, so only the ranker can find it
    v = vault(tmp_path, FakeReranker(["zzz-never-present"], base=-9.0))
    hits = v.search(q)
    assert hits and all(not h.confident for h in hits)
    assert v.format_hits(q, hits).startswith("LOW CONFIDENCE")
    v2 = vault(tmp_path, FakeReranker(["internship"], base=-9.0))  # best score -1: above the threshold
    good = v2.search(q)
    assert good and any(h.confident for h in good) and v2.format_hits(q, good).startswith("Cite these paths")


def test_reranker_failure_keeps_the_hybrid_order(tmp_path):
    q = "internship accepted monthly pay"
    good = vault(tmp_path, NullReranker()).search(q)
    bad = vault(tmp_path, FakeReranker([], boom=True)).search(q)
    assert [h.path for h in bad] == [h.path for h in good]


def test_a_verbatim_phrase_match_is_always_confident(tmp_path):
    v = vault(tmp_path, FakeReranker(["zzz"], base=-9.0))
    hits = v.search("9,400 per month")
    assert [h.path for h in hits] == ["Offer.md"] and hits[0].exact and hits[0].confident


def test_rerank_only_touches_the_top_candidates_and_null_reranker_is_never_called(tmp_path, monkeypatch):
    monkeypatch.setattr(ix, "_RERANK_N", 2)
    fake = FakeReranker(["internship"], base=-4.0)
    v = vault(tmp_path, fake)
    v.search("internship accepted monthly pay")
    assert fake.calls == 1


def test_default_reranker_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("ONI_VAULT_RERANK", "off")
    assert isinstance(default_reranker(), NullReranker)


def test_warm_in_background_preloads_models(tmp_path):
    class Loadable(FakeReranker):
        loaded_flag = False

        def load(self):
            self.loaded_flag = True

    r = Loadable([])
    v = vault(tmp_path, r)
    v.index.warm_in_background()
    import time
    for _ in range(50):
        if r.loaded_flag:
            break
        time.sleep(0.02)
    assert r.loaded_flag


def test_short_keyword_queries_skip_the_cross_encoder_but_questions_use_it(tmp_path):
    fake = FakeReranker(["accepted"], base=-3.0)
    v = vault(tmp_path, fake)
    v.search("internship")  # one content word: a lookup, not a question
    v.search("COMP9110 Moodle")  # two
    assert fake.calls == 0
    v.search("which internship offer pay did I accept")
    assert fake.calls == 1


def test_a_log_yields_to_the_note_the_fact_lives_in_unless_a_log_is_asked_for(tmp_path):
    (tmp_path / "Daily Logs").mkdir()
    (tmp_path / "Daily Logs/2026-11.md").write_text("# November\n\nBike shipping cost quoted, bike seen, shipping cost again.\n")
    (tmp_path / "Bikes.md").write_text("# Bikes\n\nThe shipping cost for a bike is 900.\n")
    v = Vault(tmp_path, embedder=NullEmbedder(), reranker=FakeReranker(["november"]))
    assert v.search("shipping cost bike abroad")[0].path == "Bikes.md"
    assert v.search("daily log shipping cost bike")[0].path == "Daily Logs/2026-11.md"


def test_the_reranker_sees_whose_passage_it_is(tmp_path):
    (tmp_path / "Ann.md").write_text("---\naliases: [Annie]\nsummary: A climber.\n---\n# Family\n\nComes from the coast town.\n")
    seen = []

    class Spy(FakeReranker):
        def score(self, query, passages):
            seen.extend(passages)
            return super().score(query, passages)

    Vault(tmp_path, embedder=NullEmbedder(), reranker=Spy([])).search("which coast town family")
    assert seen == ["Ann\nAlso called Annie. A climber.\nFamily\n# Family\n\nComes from the coast town.\n"]
