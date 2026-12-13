"""Codex as a tool (PLAN decision 12): image generation/editing, a second coding agent, review.

Runs the installed ``codex`` CLI on Mohit's ChatGPT login (``codex exec --json``). Live-verified
shapes (STEPS §6): the first JSONL event is ``thread.started`` with a ``thread_id``; generated
images land in ``~/.codex/generated_images/<thread_id>/*.png``; the final answer is the last
``item.completed`` of type ``agent_message``. ``OPENAI_API_KEY`` is removed from the child env so
Codex can never bill an API key. Usage counts against the ChatGPT plan, not dollars, so these
tools are not ledger-metered, but they are still gated on tainted turns (policy.TAINTED_ASK_ONI).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from oni.config import get_settings
from oni.tools.context import ToolContext

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_TIMEOUT_S = 300
TASK_TIMEOUT_S = 1800
STRIP_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY")


@dataclass
class CodexResult:
    returncode: int
    events: list[dict]
    stderr: str = ""

    @property
    def thread_id(self) -> str | None:
        return next((e.get("thread_id") for e in self.events if e.get("type") == "thread.started"), None)

    @property
    def final_message(self) -> str:
        msgs = [e["item"]["text"] for e in self.events
                if e.get("type") == "item.completed" and e.get("item", {}).get("type") == "agent_message"]
        return msgs[-1] if msgs else ""


Runner = Callable[[list[str], Path, int], Awaitable[CodexResult]]


def parse_jsonl(text: str) -> list[dict]:
    """Keep only the JSON event lines (Codex also logs plain-text warnings to the same stream)."""
    events = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


async def run_codex(args: list[str], cwd: Path, timeout: int) -> CodexResult:
    exe = shutil.which("codex")
    if not exe:
        return CodexResult(127, [], "the `codex` CLI is not installed")
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    proc = await asyncio.create_subprocess_exec(
        exe, *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return CodexResult(124, [], f"codex timed out after {timeout}s")
    return CodexResult(proc.returncode or 0, parse_jsonl(out.decode("utf-8", "replace")), err.decode("utf-8", "replace")[-500:])


def generated_images(thread_id: str, codex_home: Path | None = None) -> list[Path]:
    home = codex_home or Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    folder = home / "generated_images" / thread_id
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS)


def register(server: MCPServer, ctx: ToolContext) -> None:
    runner: Runner = ctx.extras.get("codex_runner", run_codex)
    codex_home: Path | None = ctx.extras.get("codex_home")
    scratch = get_settings().data_dir / "scratch"

    def _scratch() -> Path:
        scratch.mkdir(parents=True, exist_ok=True)
        return scratch

    @server.tool()
    async def codex_image(prompt: str, reference_images: list[str] | None = None, name: str = "") -> str:
        """Generate or edit an image with Codex (ChatGPT image generation). Describe the image
        fully in `prompt`; to edit or restyle, pass file paths in `reference_images`. The result is
        saved to the Media Library and its path is returned. Uses Mohit's ChatGPT plan, not money;
        takes 20-90 seconds."""
        refs = []
        for r in reference_images or []:
            p = Path(r).expanduser()
            if not p.is_file():
                return f"Error: reference image not found: {r}"
            refs += ["-i", str(p)]
        task = (
            "Use your image generation tool to create the image below. Do not write code or draw it "
            "with a script. Reply with one short sentence when it is done.\n\nImage: " + prompt
        )
        args = ["exec", "--json", "--skip-git-repo-check", "-s", "workspace-write", "-C", str(_scratch()), *refs, task]
        res = await runner(args, _scratch(), IMAGE_TIMEOUT_S)
        if res.returncode != 0 and not res.events:
            return f"Error: Codex failed ({res.returncode}): {res.stderr or 'no output'}"
        files = generated_images(res.thread_id, codex_home) if res.thread_id else []
        if not files:
            return f"Error: Codex produced no image. It said: {res.final_message or '(nothing)'}"
        saved = [ctx.media.adopt("image", name or prompt, f, prompt=prompt, engine="codex",
                                 thread_id=res.thread_id, cost_usd=0.0, references=reference_images or [])
                 for f in files]
        return "Saved to the Media Library:\n" + "\n".join(str(s.path) for s in saved)

    @server.tool()
    async def codex_run(task: str, directory: str = "", write: bool = False) -> str:
        """Hand a coding task to Codex as a second opinion or second pair of hands (Claude Code is the
        primary coder). `directory` is the repo to work in (default: scratch). By default it can only
        READ; set write=true to let it edit files in that directory. Returns Codex's final report."""
        cwd = Path(directory).expanduser() if directory else _scratch()
        if not cwd.is_dir():
            return f"Error: directory not found: {directory}"
        sandbox = "workspace-write" if write else "read-only"
        args = ["exec", "--json", "--skip-git-repo-check", "-s", sandbox, "-C", str(cwd), task]
        res = await runner(args, cwd, TASK_TIMEOUT_S)
        if not res.final_message:
            return f"Error: Codex returned nothing ({res.returncode}): {res.stderr or 'no output'}"
        return res.final_message

    @server.tool()
    async def codex_review(directory: str, base: str = "", instructions: str = "") -> str:
        """Ask Codex to review code changes in a git repository: uncommitted changes by default, or
        everything since `base` (a branch name). A second opinion that complements Claude's own review.
        Read-only."""
        cwd = Path(directory).expanduser()
        if not (cwd / ".git").exists():
            return f"Error: {directory} is not a git repository."
        args = ["exec", "--json", "-C", str(cwd), "-s", "read-only", "review", *(["--base", base] if base else ["--uncommitted"])]
        if instructions:
            args.append(instructions)
        res = await runner(args, cwd, TASK_TIMEOUT_S)
        if not res.final_message:
            return f"Error: Codex review returned nothing ({res.returncode}): {res.stderr or 'no output'}"
        return res.final_message
