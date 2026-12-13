import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("import_hf_token", Path(__file__).resolve().parents[1] / "scripts" / "import_hf_token.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

TOKEN = "hf_" + "b" * 34


def run(monkeypatch, tmp_path, argv, env_text=""):
    (tmp_path / ".env").write_text(env_text)
    monkeypatch.setattr(mod, "V2", tmp_path)
    monkeypatch.setattr(mod, "BARE_FILES", ())
    for n in mod.NAMES:
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setattr("sys.argv", ["import_hf_token", *argv])
    return mod.main()


def test_copies_from_bare_token_file_without_printing_it(monkeypatch, tmp_path, capsys):
    src = tmp_path / "tok"
    src.write_text(TOKEN + "\n")
    assert run(monkeypatch, tmp_path, ["--from", str(src)], "A=1\nHF_TOKEN=\n") == 0
    assert TOKEN not in capsys.readouterr().out
    assert (tmp_path / ".env").read_text() == f"A=1\nHF_TOKEN={TOKEN}\n"
    assert oct((tmp_path / ".env").stat().st_mode & 0o777) == "0o600"


def test_reads_any_accepted_variable_name_from_an_env_file(monkeypatch, tmp_path):
    src = tmp_path / "other.env"
    src.write_text(f"X=1\nHUGGING_FACE_HUB_TOKEN={TOKEN}\n")
    assert run(monkeypatch, tmp_path, ["--from", str(src)]) == 0
    assert f"HF_TOKEN={TOKEN}" in (tmp_path / ".env").read_text()


def test_never_overwrites_an_existing_token_or_accepts_a_wrong_shape(monkeypatch, tmp_path, capsys):
    src = tmp_path / "tok"
    src.write_text(TOKEN)
    existing = "hf_" + "c" * 34
    assert run(monkeypatch, tmp_path, ["--from", str(src)], f"HF_TOKEN={existing}\n") == 0
    assert (tmp_path / ".env").read_text() == f"HF_TOKEN={existing}\n"
    src.write_text("not-a-token")
    assert run(monkeypatch, tmp_path, ["--from", str(src)]) == 1
    assert "not shaped like" in capsys.readouterr().out


def test_nothing_found_explains_what_to_do(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(mod, "from_file", lambda p: None)
    assert run(monkeypatch, tmp_path, []) == 1
    assert "huggingface.co/settings/tokens" in capsys.readouterr().out
