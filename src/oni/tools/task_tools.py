"""Tools for "do this at a certain time": Oni schedules a task and it runs by itself, even after a restart.

Ungated like the board and Calendar: scheduling is a local, reversible note-to-self. The ACTION a task performs is
not exempt: when it fires it runs as a normal Stream turn, so sends and other gated actions still ask for a click.
"""

from __future__ import annotations

from datetime import datetime

from mcp.server.mcpserver import MCPServer

from oni.media import current_space
from oni.scheduled_tasks import REPEATS, TaskError, TaskStore, parse_when
from oni.scheduler import HKT
from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    def store() -> TaskStore:
        return TaskStore(ctx.settings.db_path("scheduled_tasks.sqlite"))

    @server.tool()
    def schedule_task(prompt: str, at: str = "", in_minutes: float | None = None, repeat: str = "") -> str:
        """Schedule something for Oni to DO later, at a set time ("call Rishabh at 1am", "every weekday at 8, check my inbox").
        Use this, never Claude Code's own CronCreate/ScheduleWakeup: those die with the session and never fire. `prompt` is the
        complete instruction to carry out when the time comes (say who, which app, every detail, since nothing else is remembered).
        `at` is Hong Kong time, `YYYY-MM-DDTHH:MM` or just `HH:MM` (the next time that clock reads it); or give `in_minutes`.
        `repeat` is '' (once), 'daily', 'weekdays' or 'weekly'. It runs in this Space; sends and other gated actions still ask
        for his click when it fires. Not for Calendar events (`schedule_add`) or phone-side reminders (`reminders_create`)."""
        try:
            now = datetime.now(HKT)
            task = store().add(prompt, parse_when(at, in_minutes, now), repeat, current_space(), now.timestamp())
        except TaskError as e:
            return f"Error: {e}"
        again = f", repeating {task.repeat}" if task.repeat else ""
        return f"Scheduled [{task.id}] for {task.when()} HKT{again}: {task.prompt}"

    @server.tool()
    def list_scheduled_tasks() -> str:
        """List Oni's pending scheduled tasks (soonest first) and the last few that ran or were missed or cancelled."""
        s = store()
        pend, recent = s.pending(), s.recent(5)
        lines = [f"[{t.id}] {t.when()} HKT{' · ' + t.repeat if t.repeat else ''} · {t.prompt}" for t in pend]
        out = "Pending:\n" + "\n".join(lines) if lines else "Nothing is scheduled."
        if recent:
            out += "\n\nRecent:\n" + "\n".join(f"[{t.id}] {t.status} · {t.when()} · {t.prompt[:80]}" + (f" ({t.note})" if t.note else "")
                                              for t in recent)
        return out

    @server.tool()
    def cancel_scheduled_task(task_id: str) -> str:
        """Cancel a pending scheduled task by the id shown in `list_scheduled_tasks` or `schedule_task`."""
        task = store().cancel(task_id)
        return f"Cancelled [{task.id}] {task.when()}: {task.prompt}" if task else f"Error: no pending task {task_id!r}."


__all__ = ["register", "REPEATS"]
