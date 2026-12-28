"""The tools with which Oni keeps and uses its own skills (:mod:`oni.skills`)."""

from __future__ import annotations

import re
from functools import cache

from mcp.server.mcpserver import MCPServer

from oni import skills
from oni.tools.context import ToolContext

_SECTION = re.compile(r"^## (Steps|Check|Known problems)\n+(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def _lower(part: str) -> str:
    """Headings one or two levels down, and nothing touched inside code, where a # is a comment."""
    pieces = re.split(r"(^`{3,}.*?^`{3,}[ \t]*$)", part, flags=re.MULTILINE | re.DOTALL)
    return "".join(p if n % 2 else re.sub(r"^#{1,2} ", "### ", p, flags=re.MULTILINE) for n, p in enumerate(pieces))


def body(name: str, when: str, steps: str, check: str, problems: str) -> str:
    """A skill as a Note. Headings inside the steps go one level down, so that the three sections stay the only ones."""
    parts = [("Steps", steps), ("Check", check), ("Known problems", problems)]
    text = "\n\n".join(f"## {title}\n" + _lower(part.strip()) for title, part in parts if part.strip())
    return f"# {name}\n\n**Use it when:** {when}\n\n{text}\n"


def register(server: MCPServer, ctx: ToolContext) -> None:
    vault = ctx.vault

    @cache
    def shelf() -> skills.Skills:  # opened at the first use: the dashboard registers the tools only to list them
        return skills.Skills(ctx.settings.db_path(skills.FILE), ctx.settings.vault_dir)

    @server.tool()
    def save_skill(name: str, when: str, steps: str, check: str = "", problems: str = "", tried: bool = False, scripts: list[str] | None = None) -> str:
        """Keep how to do a job, so that next time you do it straight away. Save the first time a job works for
        which you wrote a script, tried more than one way or needed several calls, when Mohit shows or explains how something is done, and after "learn how to ...". The same `name` again
        replaces a skill: do that when you found a better way or a step no longer works.
        `name`: a few plain words ("Export a Moodle quiz to PDF"). `when`: one sentence with the job in the words Mohit would use.
        `steps`: numbered, for yourself: exact tools, commands, addresses, paths and order, with what changes each time in
        <brackets>. `scripts`: full paths of script files that worked; they are kept whole, so do not type them again. Make them
        general first (what changes comes in as an argument). `check`: how to see that it worked. `problems`: what failed and
        what to do instead. `tried`: true only if you did exactly this and saw the result.
        Leave out what was special this once, private messages, and keys (say where a key is kept)."""
        name, when = " ".join(name.split()), " ".join(when.split())
        old = shelf().get(name)
        name = old.name if old else name
        path = skills.folder(ctx.settings.vault_dir) / f"{name}.md"
        before = path.read_text() if path.is_file() else None
        if before is not None:  # what is not given stays
            had = {title: text.strip() for title, text in _SECTION.findall(before)}
            check, problems = check or had.get("Check", ""), problems or had.get("Known problems", "")
        if not steps.strip():
            return "Error: a skill needs its `steps`."
        try:
            steps = skills.with_scripts(steps, scripts or [])
        except ValueError as exc:
            return f"Error: not saved, {exc}."
        text = body(name, when, steps, check, problems)
        if why := shelf().check(name, when, text):
            return f"Error: not saved, {why}."
        said = vault.put_skill(path, text, when, tried)
        if said.startswith("Error"):
            return said
        shelf().keep(name, when, tried, before)
        vault.log_change(f"{'changed' if before else 'wrote'} the skill [[{name}]]")
        return f"{said} Tell Mohit in one short line: {'updated' if before else 'saved'} as a skill, \"{name}\"."

    @server.tool()
    def open_skill(name: str, older: bool = False) -> str:
        """Read one of your own skills (they are listed in your instructions) before you do its job, then follow it.
        `older`: the text before its last change, when the new one is worse."""
        skill = shelf().get(name)
        if skill is None and shelf().sync():
            skill = shelf().get(name)
        if skill is None:
            names = ", ".join(s.name for s in shelf().active()) or "none yet"
            return f"Error: no skill '{name}'. There are: {names}."
        if older:
            return shelf().older(skill.name) or f"'{skill.name}' has never been changed."
        text = vault.read(str((skills.folder(ctx.settings.vault_dir) / f"{skill.name}.md").relative_to(ctx.settings.vault_dir)))
        if text.startswith("Error"):
            shelf().sync()
            return text
        note = "It was never tried: check each step, and call `skill_result` at the end." if not skill.tried else f"So far: {shelf().record(skill.name)}."
        return f"{note} If a step no longer fits, do the job another way and save the skill again.\n\n{skills.ready(skill.name, text, ctx.settings.data_dir)}"

    @server.tool()
    def skill_result(name: str, worked: bool, what: str = "") -> str:
        """Say that a skill did not work, or that an untested one did; that a tested one worked again is seen without you.
        `what`: in a few words, what went wrong. If you found the right way after
        all, call `save_skill` with the same name as well, so that the mistake is not made again."""
        skill = shelf().get(name)
        if skill is None:
            return f"Error: no skill '{name}'."
        shelf().used(skill.name, worked, " ".join(what.split()))
        if worked and not skill.tried:
            vault.skill_tried(skills.folder(ctx.settings.vault_dir) / f"{skill.name}.md")
        return "Noted." if worked else "Noted. Find what works and save the skill again under this name, or tell Mohit that it no longer works."
