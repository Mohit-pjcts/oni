"""The Stream: one conversation with Oni, filed into Spaces (docs/plans/spaces.md).

Mohit types into one place. Each message is routed to a Space (or ``none``), recorded at once (so it
shows in the Stream while it waits) and queued on that Space. Spaces run in parallel, a Space runs its
messages one at a time, and at most ``MAX_CONCURRENT`` turns run at once overall.

Each Space has a hidden **session** (a ``kind="space"`` Thread). When a session's context has grown by
``ROLLOVER_TOKENS`` since its first call, it is closed after the turn: the Working Log is updated and
the next message starts a fresh session seeded with a small preamble (Space brief, Working Log "Now",
the last few exchanges). Older detail stays reachable through ``search_conversations`` and the Vault.

Every message's state is on disk (``queued``, ``running``, then how it ended), so a restart loses nothing silently:
:meth:`SpaceStream.recover` puts back what had not started and reports what was cut off. It never re-runs a message whose
turn had begun, because that turn may already have sent, bought or deleted something.

Everything that happens is published to watchers as plain dicts (the dashboard's ``/stream/events``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from oni import policy, working_log
from oni.config import Settings
from oni.engine.base import NEW, TurnRequest
from oni.events import MUST_ARRIVE, Acts, Event, tool_names
from oni.fanout import Watcher
from oni.notify import Notifier
from oni.spaces import NO_SPACE, Space, SpaceRegistry
from oni.threads import Message, Thread, ThreadStore
from oni.trace_store import TraceStore
from oni.turns import Busy, TurnManager, TurnRun
from oni.usage import UsageTracker

log = logging.getLogger(__name__)

MAX_CONCURRENT = 3
ROLLOVER_TOKENS = 20_000  # growth of a session's prompt since its first call (fixed system/tool overhead excluded)
PREAMBLE_TURNS = 4
PREAMBLE_TURN_CHARS = 900
REQUEUE_SECONDS = 1800  # a restart puts a queued message back only while it is this fresh
LIVE_TYPES = ("turn.delta", "turn.doing")  # shown while they happen, never stored or replayed
MUST_TYPES = frozenset({"job_approval", "job_resolved", *(f"turn.{t}" for t in MUST_ARRIVE)})
CHANNELS = ("dashboard", "talk", "cli", "phone", "scheduled")


@dataclass
class Route:
    """Where a message goes and why (shown on the chip)."""

    space: str
    how: str  # pinned | sticky | match | learned | model | none
    score: float = 0.0
    suggest: dict[str, Any] | None = None  # {"name", "description"}: offer "make a space?" once
    reopen: str | None = None  # an archived Space the message names: offer "reopen?"


Router = Callable[[str, str | None], Awaitable[Route]]


@dataclass
class Outcome:
    """How a message ended: ``done`` (its turn succeeded), ``failed``, ``stopped`` (Mohit stopped its turn), ``cancelled``
    (taken out of the queue before it began) or ``interrupted`` (cut off by a restart). ``acts`` says what the turn did: a
    turn can succeed without doing the job, when nobody approved the send."""

    status: str
    reason: str = ""
    acts: Acts = field(default_factory=Acts)


@dataclass
class Item:
    message_id: int
    text: str
    channel: str
    space: str
    prompt: str  # what the engine sees (may carry a voice hint); ``text`` is what the Stream shows
    model: str | None = None
    started: asyncio.Future[TurnRun | None] | None = None
    finished: asyncio.Future[Outcome] | None = None
    stopped: bool = False  # Mohit pressed Stop while it was this message's turn


async def pinned_or_none(text: str, pinned: str | None) -> Route:
    """Fallback router: a pinned Space or nothing (the real router lives in ``oni.router``)."""
    return Route(pinned, "pinned") if pinned else Route(NO_SPACE, "none")


class SpaceStream:
    def __init__(
        self, threads: ThreadStore, turns: TurnManager, spaces: SpaceRegistry, usage: UsageTracker,
        settings: Settings, router: Router = pinned_or_none, max_concurrent: int = MAX_CONCURRENT,
        rollover_tokens: int = ROLLOVER_TOKENS, ask: working_log.Ask | None = None,
        vault_log: Callable[[str], None] | None = None,
        learn: Callable[[str, str, str], None] | None = None,
        suggest: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
        notifier: Notifier | None = None,
        guess: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self.threads, self.turns, self.spaces, self.usage, self.settings = threads, turns, spaces, usage, settings
        self.router = router
        self.rollover_tokens = rollover_tokens
        self._ask = ask
        self._vault_log = vault_log  # Write-back Log line for plain-code changes (re-files)
        self.learn = learn  # router learning: (text, space, source) for pins and corrections
        self.suggest = suggest  # "make a space?" for an unfiled message (background, Haiku)
        self.guess = guess  # where a message still being written will probably go (local, remembers nothing)
        self.notifier = notifier  # tells Mohit when a restart cut something off
        self._sem = asyncio.Semaphore(max_concurrent)
        self._queues: dict[str, deque[Item]] = {}
        self._workers: dict[str, asyncio.Task] = {}
        self._running: dict[str, Item] = {}  # space -> the item whose turn is running
        self._watchers: set[Watcher[dict[str, Any]]] = set()
        self._session_space: dict[str, str] = {}
        self._relay: asyncio.Task | None = None
        self._log_tasks: set[asyncio.Task] = set()
        self._logging = asyncio.Lock()  # one Working Log at a time

    # ---- watchers -----------------------------------------------------------------------------

    def watch(self) -> Watcher[dict[str, Any]]:
        q: Watcher[dict[str, Any]] = Watcher(2000)
        self._watchers.add(q)
        return q

    def unwatch(self, q: Watcher[dict[str, Any]]) -> None:
        self._watchers.discard(q)

    def publish(self, type_: str, space: str | None, data: dict[str, Any] | None = None,
                message_id: int | None = None) -> None:
        event = {"type": type_, "space": space, "message_id": message_id, "data": data or {}, "ts": time.time()}
        for q in list(self._watchers):
            # A stalled dashboard never slows a turn, half-written words never push out what is stored, and nothing a card.
            q.offer(event, must=type_ in MUST_TYPES, half=type_ in LIVE_TYPES)

    def start(self) -> None:
        """Begin relaying engine events (tool calls, text, approvals) into the Stream."""
        if self._relay is None:
            self._relay = asyncio.create_task(self._relay_turn_events())

    async def close(self) -> None:
        """Stop working. Message states stay as they are on disk, exactly like after a crash: :meth:`recover` sorts them
        out at the next start."""
        tasks = [t for t in (self._relay, *self._workers.values(), *self._log_tasks) if t and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def recover(self, now: float | None = None) -> int:
        """Sort out what the last run of the server left unfinished. Call before accepting work (messages this process has
        taken since then are its own and are left alone). Returns how many messages were interrupted."""
        now = time.time() if now is None else now
        again: list[Item] = []
        interrupted, unreported = 0, 0
        with self.threads.transaction():  # with the notice: a crash in here must not leave Mohit untold
            for left in self.threads.unfinished():
                msg = left.message
                if self.is_queued(msg.id):  # ours: the running message also stays in its queue until it is over
                    continue
                if msg.state == "running" and self.threads.reply_of(msg.id):
                    self.threads.finish_message(msg.id, "done")  # it had finished; only the bookkeeping was lost
                elif msg.state == "queued" and msg.channel == "dashboard" and now - msg.created_at < REQUEUE_SECONDS:
                    again.append(Item(msg.id, msg.content, msg.channel, left.space, left.prompt, left.model))
                else:
                    self._interrupt(msg)
                    interrupted += 1
                    unreported += msg.channel != "scheduled"  # the task runner reports those
            if unreported:
                what = "a message" if unreported == 1 else f"{unreported} messages"
                self.threads.outbox.add(f"Oni restarted and did not finish {what}. Nothing was run again. The Stream says what "
                                        "each one had done.")
        for item in again:
            self._enqueue(item)
        if again or interrupted:
            log.warning("restart recovery: %d messages back in the queue, %d interrupted", len(again), interrupted)
        self._spawn(self.deliver())  # off the startup path: a send can take 30 s
        return interrupted

    def _interrupt(self, msg: Message) -> None:
        reply = cut_off_reply(msg.state == "running", self._acts(msg.turn_id).ran)
        self.threads.interrupt_message(msg, reply)
        session = self.threads.get(msg.thread_id)
        if session and session.session_id:  # the engine resumes its own memory of the session, which has none of this
            self.threads.add_carryover(session.id, f"Mohit: {msg.content}\n\nOni: {reply}")

    def _acts(self, turn_id: str | None) -> Acts:
        trace = self.turns.trace
        return trace.acts(turn_id) if trace and turn_id else Acts()

    async def deliver(self) -> None:
        """Ticker: send the restart notice, for as long as it takes (after a reboot Messages may not be up yet)."""
        if self.notifier:
            await self.threads.outbox.deliver(self.notifier)

    def outcome_of(self, message_id: int) -> Outcome | None:
        """How a message ended according to the disk, for one that a previous run of the server took. Call after
        :meth:`recover`. None if it is not known to have ended."""
        msg = self.threads.message(message_id)
        if msg is None or msg.state not in ("done", "failed", "stopped", "interrupted"):
            return None
        if msg.state == "stopped" and msg.turn_id is None:
            return Outcome("cancelled")
        trace = self.turns.trace
        reason = trace.error_of(msg.turn_id) if trace and msg.turn_id and msg.state == "failed" else ""
        return Outcome(msg.state, reason or "the reason was lost in a restart", self._acts(msg.turn_id))

    async def _relay_turn_events(self) -> None:
        q = self.turns.watch()
        try:
            while True:
                thread_id, event = await q.get()
                self._relay_one(thread_id, event)
        finally:
            self.turns.unwatch(q)

    def _relay_one(self, thread_id: str, event: Event) -> None:
        space = self._session_space.get(thread_id)
        if space is None:
            thread = self.threads.get(thread_id)
            if thread is None:
                return
            if thread.kind != "space":
                # A background job (brief, automation, memory pass) only surfaces when it needs Mohit.
                if event.type == "approval_request":
                    self.publish("job_approval", None, {**event.data, "job": thread.title, "thread_id": thread_id})
                elif event.type == "approval_resolved":
                    self.publish("job_resolved", None, {"id": event.data["id"]})
                return
            space = thread.project_id or NO_SPACE
            self._session_space[thread_id] = space
        item = self._running.get(space)
        # ``turn.delta``: the next words of the reply being written; the ``turn.text`` that follows replaces them.
        type_, data = ("turn.delta", {"text": event.data["text"]}) if event.type == "text_delta" else (f"turn.{event.type}", event.data)
        self.publish(type_, space, data, item.message_id if item else None)

    # ---- submitting ---------------------------------------------------------------------------

    async def submit(self, text: str, channel: str = "dashboard", pinned: str | None = None,
                     prompt: str | None = None, model: str | None = None,
                     started: asyncio.Future[TurnRun | None] | None = None,
                     finished: asyncio.Future[Outcome] | None = None) -> dict[str, Any]:
        """Route, record and queue one message. Returns at once; the turn runs in the background. ``started`` gets the run
        when the turn begins (None if it never does), ``finished`` gets the :class:`Outcome` when it is over."""
        text = text.strip()
        if not text:
            raise ValueError("empty message")
        if pinned and pinned != NO_SPACE and self.spaces.get(pinned) is None:
            raise KeyError(pinned)
        route = await self.router(text, pinned)
        if pinned and self.learn:
            self.learn(text, route.space, "pinned")
        space = route.space
        if space != NO_SPACE and (found := self.spaces.get(space)) is not None:
            space = found.id
        session = self.threads.session_for(space)
        item = Item(0, text, channel, space, prompt or text, model, started, finished)
        mid = item.message_id = self.threads.append(session.id, "user", text, channel=channel, state="queued",
                                                    run_prompt=item.prompt, run_model=model)
        position = self._enqueue(item)
        self.publish("message", space, {"role": "user", "content": text, "channel": channel, "route": route.how,
                                        "score": route.score, "position": position}, mid)
        if route.reopen:
            self.publish("suggest_reopen", space, {"space": route.reopen}, mid)
        if route.suggest:
            self.publish("suggest_space", space, route.suggest, mid)
        elif self.suggest and route.how == "none" and space == NO_SPACE:
            self._spawn(self._suggest(text, mid))
        return {"message_id": mid, "space": space, "route": route.how, "score": route.score,
                "position": position, "suggest": route.suggest, "reopen": route.reopen}

    async def submit_and_follow(self, text: str, channel: str, *, prompt: str | None = None,
                                model: str | None = None, pinned: str | None = None):
        """Follow this exact queued item, including when a chip correction changes its destination."""
        started = asyncio.get_running_loop().create_future()
        receipt = await self.submit(text, channel, prompt=prompt, model=model, pinned=pinned, started=started)
        yield Event("submitted", receipt)
        run = await asyncio.shield(started)
        if run is None:
            yield Event("error", {"kind": "cancelled", "message": "Message cancelled or unable to start"})
            return
        async for event in run.stream():
            yield event

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._log_tasks.add(task)
        task.add_done_callback(self._log_tasks.discard)

    async def _suggest(self, text: str, message_id: int) -> None:
        if self.usage.should_defer_background():
            return
        try:
            if proposal := await self.suggest(text):  # type: ignore[misc]
                self.publish("suggest_space", NO_SPACE, proposal, message_id)
        except Exception:
            log.exception("space suggestion failed")

    def _enqueue(self, item: Item) -> int:
        queue = self._queues.setdefault(item.space, deque())
        queue.append(item)
        worker = self._workers.get(item.space)
        if worker is None or worker.done():
            self._workers[item.space] = asyncio.create_task(self._work(item.space))
        return len(queue) - 1  # messages ahead of it in this Space (0 = runs next)

    def queued(self) -> dict[str, list[dict[str, Any]]]:
        return {space: [{"message_id": i.message_id, "text": i.text[:200], "running": self._running.get(space) is i}
                        for i in q] for space, q in self._queues.items() if q}

    def running(self) -> dict[str, dict[str, Any]]:
        """Space -> the running message (id, turn id once started)."""
        out = {}
        for space, item in self._running.items():
            msg = self.threads.message(item.message_id)
            out[space] = {"message_id": item.message_id, "turn_id": msg.turn_id if msg else None}
        return out

    def busy_spaces(self) -> list[str]:
        return [s for s, q in self._queues.items() if q]

    def requeue(self, message_id: int, space: str) -> bool:
        """Chip correction on a queued (not yet running) message: move it to another Space's queue."""
        for old, q in self._queues.items():
            for item in list(q):
                if item.message_id == message_id:
                    if self._running.get(old) is item:
                        return False  # running: the chip is locked; Stop, then re-send
                    q.remove(item)
                    item.space = space
                    self.threads.move_messages([message_id], self.threads.session_for(space).id)
                    self._enqueue(item)
                    self.publish("refiled", space, {"from": old, "queued": True}, message_id)
                    return True
        return False

    def running_message(self, message_id: int) -> bool:
        return any(i.message_id == message_id for i in self._running.values())

    def is_queued(self, message_id: int) -> bool:
        return any(i.message_id == message_id for q in self._queues.values() for i in q)

    def correct(self, message_id: int, space: str) -> dict[str, Any]:
        """The chip was changed: queued moves, running refuses, finished re-files. Teaches the router."""
        if space != NO_SPACE:
            if (found := self.spaces.get(space)) is None:
                raise KeyError(space)
            space = found.id
        msg = self.threads.message(message_id)
        if msg is None or msg.role != "user":
            raise KeyError(message_id)
        if self.running_message(message_id):
            raise RuntimeError("running")
        if self.learn:
            self.learn(msg.content, space, "correction")
        if self.is_queued(message_id):
            self.requeue(message_id, space)
            return {"message_id": message_id, "space": space, "queued": True, "files": []}
        return self.refile(message_id, space)

    def refile(self, message_id: int, space: str) -> dict[str, Any]:
        """Move a finished exchange to another Space without re-running it (spaces plan decision 14)."""
        msg = self.threads.message(message_id)
        if msg is None:
            raise KeyError(message_id)
        source = self.threads.get(msg.thread_id)
        old = (source.project_id if source else None) or NO_SPACE
        if old == space:
            return {"message_id": message_id, "space": space, "queued": False, "files": []}
        reply = self.threads.reply_of(message_id)
        target = self.threads.session_for(space)
        self.threads.move_messages([message_id] + ([reply.id] if reply else []), target.id)
        self.threads.add_carryover(target.id, f"Mohit: {msg.content}\n\nOni: {reply.content if reply else '(no reply)'}")
        end = (reply.created_at if reply else msg.created_at) + 5
        files = self._move_turn_files(old, space, msg.created_at - 1, end)
        if files and self._vault_log:
            names = ", ".join(Path(f).name for f in files[:6]) + (" …" if len(files) > 6 else "")
            self._vault_log(f"re-filed a conversation from {old} to {space}; moved its files to the new Oni/ folder: {names}.")
        self.publish("refiled", space, {"from": old, "queued": False, "files": files}, message_id)
        return {"message_id": message_id, "space": space, "queued": False, "files": files}

    def _move_turn_files(self, old: str, new: str, start: float, end: float) -> list[str]:
        """Files the turn *created* in the old Space's Oni/ folder (birth time inside the turn), moved by plain code."""
        src = self._output_dir(old)
        dst = self._output_dir(new)
        if src is None or dst is None or not src.is_dir():
            return []
        moved: list[str] = []
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            st = path.stat()
            born = getattr(st, "st_birthtime", st.st_mtime)
            if not (start <= born <= end):
                continue
            target = dst / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            n = 1
            while target.exists():
                target = target.with_name(f"{target.stem.rsplit('~', 1)[0]}~{n}{target.suffix}")
                n += 1
            shutil.move(str(path), target)
            moved.append(str(target))
        return moved

    def _output_dir(self, space: str) -> Path | None:
        if space == NO_SPACE:
            return self.settings.data_dir / "scratch"
        found = self.spaces.get(space)
        return found.output_dir if found else None

    def cancel_queued(self, message_id: int) -> bool:
        for space, q in self._queues.items():
            for item in list(q):
                if item.message_id == message_id and self._running.get(space) is not item:
                    q.remove(item)
                    self.threads.finish_message(message_id, "stopped")  # so a restart cannot bring it back
                    self._resolve(item, Outcome("cancelled", "cancelled before it started"))
                    self.publish("cancelled", space, {}, message_id)
                    return True
        return False

    @staticmethod
    def _resolve(item: Item, outcome: Outcome) -> None:
        """Release whoever follows this item."""
        if item.started and not item.started.done():
            item.started.set_result(None)
        if item.finished and not item.finished.done():
            item.finished.set_result(outcome)

    async def stop(self, space: str) -> bool:
        """Stop the Space's running turn (queued messages stay queued)."""
        if (item := self._running.get(space)) is not None:
            item.stopped = True  # its turn may be waiting for the one before it to be over
        session = self.threads.open_session(space)
        return session is not None and await self.turns.stop(session.id)

    # ---- running ------------------------------------------------------------------------------

    async def _work(self, space: str) -> None:
        queue = self._queues[space]
        while queue:
            async with self._sem:
                if not queue:  # cancelled or moved while waiting for a global slot
                    break
                item = queue[0]
                self._running[space] = item
                outcome: Outcome | None = None
                try:
                    outcome = await self._run(item)
                except Exception as exc:
                    log.exception("stream turn failed in %s", space)
                    outcome = Outcome("failed", f"it could not run: {exc}")
                    with contextlib.suppress(Exception):  # the database may be the thing that failed
                        self.threads.finish_message(item.message_id, "failed")
                    self.publish("turn.error", space, {"message": "the turn failed to start", "kind": "engine"},
                                 item.message_id)
                finally:
                    if outcome:
                        self._resolve(item, outcome)
                    elif item.started and not item.started.done():  # shutting down: ``finished`` stays open, since
                        item.started.set_result(None)  # nobody may record this message as over
                    self._running.pop(space, None)
                    with contextlib.suppress(ValueError):
                        queue.remove(item)

    def _context(self, space: str) -> tuple[Space | None, str | None]:
        found = self.spaces.get(space)
        if found is None:
            return None, None
        out = found.output_dir
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError:
            log.warning("cannot create %s; using scratch", out)
            return found, None
        return found, str(out)

    def preamble(self, space: str, session: Thread, exclude: int | None = None) -> str:
        """Context for an engine that has no session to resume (~3k tokens at most)."""
        found = self.spaces.get(space)
        parts: list[str] = []
        if found:
            parts.append(
                f"You are in the Space **{found.id}**: {found.description or 'no description'}.\n"
                f"- Home note in the Vault: `{found.note}`. Working Log: `{found.working_log}`.\n"
                f"- Mohit's files for it: `{found.files}`. Your working folder (save anything you make here): "
                f"`{found.output_dir}`."
            )
            if now := working_log.read_now(self.settings.vault_dir, found):
                parts.append(f"Working Log, Now:\n{now}")
        else:
            log_note = working_log.general(self.settings.vault_dir)
            parts.append(f"This message is not filed under any Space. General conversation has a Working Log too: `{log_note.working_log}`.")
            if now := working_log.read_now(self.settings.vault_dir, log_note):
                parts.append(f"Working Log, Now:\n{now}")
        recent = [m for m in self.threads.recent_exchanges(space, PREAMBLE_TURNS) if m.id != exclude]
        if any(m.id != exclude for m in self.threads.messages(session.id)):
            recent = []  # the engine gets this session's own transcript, which says more
        if recent:
            lines = [f"{'Mohit' if m.role == 'user' else 'Oni'}: {m.content[:PREAMBLE_TURN_CHARS]}" for m in recent]
            parts.append("The latest messages in this Space (earlier ones: `search_conversations`, the Vault):\n"
                         + "\n\n".join(lines))
        return "\n\n".join(parts)

    async def warm(self, space: str, draft: str = "") -> bool:
        """Mohit is about to write: let the engine get ready for that message. ``draft`` is what is in the box when no Space
        was chosen for it, and says better than ``space`` where the message will go. Changes nothing anyone can see."""
        if not hasattr(self.turns.engine, "warm"):
            return False
        if draft.strip() and self.guess:
            space = await self.guess(draft)
        found = self.spaces.get(space)
        space = found.id if found else NO_SPACE
        if space in self._running or (found and not found.output_dir.is_dir()):  # its first message makes that folder, not a guess
            return False
        _, cwd = self._context(space)
        session = self.threads.open_session(space)
        return await self.turns.engine.warm(TurnRequest(session.id if session else NEW, "", space=found.id if found else None, cwd=cwd))

    async def _run(self, item: Item) -> Outcome:
        session = self.threads.session_for(item.space)
        msg = self.threads.message(item.message_id)
        if msg is None:
            return Outcome("cancelled", "deleted before it started")
        if msg.thread_id != session.id:  # the session rolled over (or the message was re-filed) while it waited
            self.threads.move_messages([item.message_id], session.id)
        self._session_space[session.id] = item.space
        policy.OUTPUT_DIRS[:] = output_dirs(self.spaces)  # every Space's Oni/ folder counts like scratch
        found, cwd = self._context(item.space)
        turn_id = TraceStore.new_turn_id()
        request = TurnRequest(
            session.id, item.prompt, model=item.model, space=found.id if found else None, cwd=cwd,
            preamble=self.preamble(item.space, session, exclude=item.message_id),  # for whichever engine has no session to resume
            channel=item.channel, user_recorded=True, user_message_id=item.message_id, turn_id=turn_id,
        )
        self.threads.start_message(item.message_id, turn_id)  # before the turn, so a crash can never repeat it
        while True:
            try:
                run = self.turns.start(request)
                break
            except Busy:  # only a Stream worker runs a Space session, so this is a brief overlap at most
                await asyncio.sleep(0.5)
                if item.stopped:
                    self.threads.finish_message(item.message_id, "stopped")
                    self.publish("cancelled", item.space, {}, item.message_id)
                    return Outcome("cancelled", "stopped before it started")
        if item.started and not item.started.done():
            item.started.set_result(run)
        self.publish("running", item.space, {"session": session.id, "turn_id": request.turn_id}, item.message_id)
        async for _ in run.stream():
            pass
        status, reason = run.outcome()
        self.threads.finish_message(item.message_id, status)
        if run.task is not None:  # the run counts as finished at its result event; wait for the engine's cleanup too
            await asyncio.gather(run.task, return_exceptions=True)
        reply = self.threads.reply_of(item.message_id)
        self.publish("reply", item.space, {"role": "assistant", "content": reply.content if reply else "",
                                           "reply_id": reply.id if reply else None,
                                           "engine": reply.engine if reply else None}, item.message_id)
        try:
            self._maybe_rollover(item.space, session.id)
        except Exception:  # housekeeping: it cannot turn a finished message into a failed one
            log.exception("rollover of %s failed", item.space)
        return Outcome(status, reason, run.acts())

    def _maybe_rollover(self, space: str, session_id: str) -> None:
        session = self.threads.get(session_id)
        if session is None or session.closed_at:
            return
        if session.context_tokens - session.base_tokens < self.rollover_tokens:
            return
        self.threads.close_session(session.id)
        self.publish("rollover", space, {"session": session.id, "tokens": session.context_tokens})
        self._spawn_log(space, session)

    # ---- Working Log ---------------------------------------------------------------------------

    def _spawn_log(self, space: str, session: Thread) -> None:
        if found := working_log.owner(self.spaces, space):
            self._spawn(self._log_one(space, found, session))

    async def _log_one(self, space: str, found: Space, session: Thread) -> None:
        async with self._logging:  # after a catch-up of older sessions, so theirs never replaces this newer Now
            if await self._write_log(found, session):
                self.publish("working_log", space, {"note": found.working_log})

    async def _write_log(self, space: Space, session: Thread) -> bool:
        if self.usage.should_defer_background():
            return False  # the idle check picks it up later (logged_at is still behind)
        try:
            kwargs = {"ask": self._ask} if self._ask else {}
            return await working_log.write(self.settings.vault_dir, space, self.threads, self.threads.get(session.id) or session, **kwargs)
        except Exception:
            log.exception("working log for %s failed", space.id)
            return False

    async def log_idle_sessions(self) -> None:
        """Ticker: log sessions idle for two hours, and closed sessions the log has not covered yet."""
        written: dict[str, str] = {}
        async with self._logging:
            for session in self.threads.sessions():  # oldest first
                if self.usage.should_defer_background():
                    break
                space = session.project_id or NO_SPACE
                if space in self._running:
                    continue
                behind = (session.logged_at or 0) < session.updated_at
                if ((session.closed_at and behind) or (not session.closed_at and working_log.due_idle(session))) and (
                        found := working_log.owner(self.spaces, space)) and await self._write_log(found, session):
                    written[space] = found.working_log
        for space, note in written.items():  # said once, however many sessions were behind
            self.publish("working_log", space, {"note": note})

    async def close_space(self, space: str) -> None:
        """Archiving: close the open session and log it."""
        session = self.threads.open_session(space)
        if session:
            self.threads.close_session(session.id)
            if found := self.spaces.get(space):
                await self._log_one(space, found, session)


def cut_off_reply(began: bool, tools: list[str]) -> str:
    """What the Stream says under a message a restart cut off. Written by code: no model knows what happened."""
    if not began:
        return "Oni restarted before I started on this, so nothing was done. Send it again if you still want it."
    if tools:
        did = f"Before that I had already called: {tool_names(tools)}. Check whether those went through before you send it again."
    else:
        did = "I have no record of any tool call before that. Send it again if you still want it."
    return f"Oni restarted while I was working on this, so I did not finish it and I have not run it again. {did}"


def output_dirs(spaces: SpaceRegistry) -> list[Path]:
    return [s.output_dir for s in spaces.list()]
