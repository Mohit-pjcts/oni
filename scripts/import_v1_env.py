"""Copy provider keys from v1's .env into v2's .env WITHOUT ever printing a value.

    .venv/bin/python scripts/import_v1_env.py [--v1 PATH] [--dry-run]

Prints only key NAMES and what happened to each. Rules:
* Copies a key only if v2's .env.example knows its name (so v1-only settings do not leak in).
* Never overwrites a value already set in v2's .env.
* Never copies ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / OPENAI_API_KEY / CODEX_API_KEY: Oni runs on the
  subscription, and a Console key in the environment is exactly what the billing guard exists to keep out.
* Skips empty values. Rewrites .env in place, keeping comments and order; new keys are appended.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

V2 = Path(__file__).resolve().parents[1]
NEVER = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY"}
LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def parse(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        m = LINE.match(raw)
        if m and not raw.lstrip().startswith("#"):
            out[m.group(1)] = m.group(2).strip()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v1", type=Path, default=V2.parent / "PA" / ".env")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not args.v1.exists():
        print(f"no v1 env at {args.v1}")
        return 1
    known = set(parse(V2 / ".env.example"))
    src, env_path = parse(args.v1), V2 / ".env"
    dst = parse(env_path) if env_path.exists() else {}
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    copied, added = [], []
    for name, value in src.items():
        if name in NEVER:
            print(f"  skipped   {name}  (billing key: not copied by design)")
        elif name not in known:
            print(f"  ignored   {name}  (v2 has no setting by that name)")
        elif not value.strip("\"'"):
            print(f"  empty     {name}  (empty in v1)")
        elif dst.get(name, "").strip("\"'"):
            print(f"  kept      {name}  (already set in v2)")
        else:
            copied.append(name)
            for i, raw in enumerate(lines):
                m = LINE.match(raw)
                if m and m.group(1) == name and not raw.lstrip().startswith("#"):
                    lines[i] = f"{name}={value}"
                    break
            else:
                added.append(f"{name}={value}")
            print(f"  copied    {name}")
    if copied and not args.dry_run:
        env_path.write_text("\n".join(lines + added) + "\n")
        env_path.chmod(0o600)
    print(f"{len(copied)} key(s) {'would be ' if args.dry_run else ''}copied.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
