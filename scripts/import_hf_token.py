"""Copy a Hugging Face token into v2's .env WITHOUT ever printing it.

    .venv/bin/python scripts/import_hf_token.py [--from PATH] [--dry-run]

Looks, in order, at: --from PATH (a .env-style file or a bare token file), the HF_TOKEN / HUGGING_FACE_HUB_TOKEN /
HUGGINGFACE_TOKEN variable in v1's .env, the HF_TOKEN environment variable, then the `huggingface-cli login` token
files. Prints only WHERE it found one (a path or variable name), never the value. Refuses to overwrite a token
already set in v2's .env, and refuses a value that is not shaped like an hf_ token. Keeps .env at mode 600.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

V2 = Path(__file__).resolve().parents[1]
NAMES = ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN")
LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
SHAPE = re.compile(r"^hf_[A-Za-z0-9]{20,}$")
BARE_FILES = (Path.home() / ".cache/huggingface/token", Path.home() / ".huggingface/token")


def from_file(path: Path) -> str | None:
    """A token from a .env-style file (any of NAMES) or a file holding only the token."""
    if not path.is_file():
        return None
    text = path.read_text().strip()
    for raw in text.splitlines():
        m = LINE.match(raw)
        if m and m.group(1) in NAMES and not raw.lstrip().startswith("#"):
            return m.group(2).strip().strip("\"'") or None
    return text if "\n" not in text and "=" not in text else None


def find(explicit: Path | None) -> tuple[str, str] | None:
    """(where, token) for the first usable source, or None."""
    sources: list[tuple[str, str | None]] = []
    if explicit:
        sources.append((str(explicit), from_file(explicit)))
    sources.append(("v1 .env", from_file(V2.parent / "PA" / ".env")))
    sources.append(("environment", next((os.environ[n] for n in NAMES if os.environ.get(n)), None)))
    sources += [(str(p), from_file(p)) for p in BARE_FILES]
    for where, token in sources:
        if token:
            return where, token.strip()
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    env_path = V2 / ".env"
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    for raw in lines:
        m = LINE.match(raw)
        if m and m.group(1) == "HF_TOKEN" and m.group(2).strip().strip("\"'"):
            print("kept     HF_TOKEN already set in v2's .env")
            return 0
    found = find(args.src)
    if not found:
        print("no Hugging Face token found in v1's .env, the environment, or the huggingface-cli token files.")
        print("create a READ token at huggingface.co/settings/tokens, then run:  .venv/bin/python scripts/import_hf_token.py --from <file holding it>")
        print("or paste it after HF_TOKEN= in oni/.env yourself.")
        return 1
    where, token = found
    if not SHAPE.match(token):
        print(f"found something in {where} but it is not shaped like an hf_ token; not copied.")
        return 1
    if args.dry_run:
        print(f"would copy HF_TOKEN from {where}")
        return 0
    for i, raw in enumerate(lines):
        m = LINE.match(raw)
        if m and m.group(1) == "HF_TOKEN":
            lines[i] = f"HF_TOKEN={token}"
            break
    else:
        lines.append(f"HF_TOKEN={token}")
    env_path.write_text("\n".join(lines) + "\n")
    env_path.chmod(0o600)
    print(f"copied   HF_TOKEN from {where}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
