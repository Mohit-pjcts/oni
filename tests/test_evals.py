from evals.vault_recall import evaluate, generated_queries, half
from oni.vault import Vault
from oni.vault.embed import NullEmbedder


def make(tmp_path):
    (tmp_path / "Projects").mkdir()
    body = ("---\noni: true\n---\n\n# Garage\n\n## Status\n" + "Filler sentence about nothing in particular at all today. " * 12
            + "\n\n## Parts\nThe motorcycle needs a new chain sprocket, part ZX-4417, ordered from the Kowloon workshop.\n"
              "Another long sentence mentioning the torque wrench calibration schedule for the garage bench.\n")
    (tmp_path / "Projects" / "Garage.md").write_text(body)
    (tmp_path / "Other.md").write_text("---\noni: true\n---\n\n# Other\n\nShort note about tea.\n")
    return Vault(tmp_path, embedder=NullEmbedder())


def test_evaluate_reports_recall_wrong_notes_and_no_hit(tmp_path):
    v = make(tmp_path)
    report = evaluate(v, [("chain sprocket ZX-4417", "Projects/Garage.md"), ("chain sprocket", "Other"), ("quantum chromodynamics lattice", None)])
    assert report["questions"] == 2 and report["recall@1"] == 0.5 and report["wrong_note_at_top"] == 0.5
    assert report["no_hit_false_positive_rate"] == 0.0 and report["top_hit_has_heading"] > 0


def test_generated_queries_are_deterministic_and_find_their_note(tmp_path):
    v = make(tmp_path)
    a, b = generated_queries(v, None), generated_queries(v, None)
    assert a == b and a and all(path == "Projects/Garage.md" for _, path in a)


def test_the_halves_are_fixed_apart_and_complete():
    pairs = [(f"question {i}", "Note") for i in range(9)]
    tune, judge = half(pairs, "tune"), half(pairs, "judge")
    assert sorted(tune + judge) == pairs and len(tune) == 5
    assert half(pairs[::-1], "tune") == tune  # the order of the file changes nothing
