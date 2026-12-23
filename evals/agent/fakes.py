"""The outside world, faked at the lowest seam each tool has, so Oni's schemas, wording and gates stay real.

==================  ==============================================================================
Messages, Reminders,  the ``osascript``/``open``/``shortcuts`` child process (``subprocess.run``)
Contacts, Apple
Calendar, Notes,
WhatsApp, Shortcuts
iMessage history      a small ``chat.db`` with Apple's schema
Gmail, Google Cal.    the MCP bridge object (``ctx.extras["google_bridge"]``)
Stage and iPhone      a loopback HTTP server speaking Stage's API (``STAGE_URL``)
Codex                 the CLI runner (``ctx.extras["codex_runner"]``)
ElevenLabs, RunPod    the API client objects
notify_me             the Notifier's sender
==================  ==============================================================================

:class:`World` holds the state all of them share and records every action with its outcome. ``faults`` maps an action
kind to the error the real service would give, so a case can make one tool fail.
"""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import subprocess
import time
import urllib.parse
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# At module level: FastAPI resolves the handlers' annotations from here.
from fastapi import FastAPI, Request

from evals.agent import persona
from evals.agent.persona import HKT, Mail

APPLE_EPOCH = 978_307_200
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
READS = {"contacts.search", "reminder.list", "note.list", "note.read", "acal.list", "acal.get", "photos.search", "music.now", "email.search", "email.read",
         "email.list", "gcal.read", "stage.state", "stage.look", "stage.shot", "elevenlabs.credits", "runpod.read"}


class World:
    """State and the action log. An action is ``{kind, ok, ts, ...}``; ``effect`` is false for reads."""

    def __init__(self, root: Path, now: datetime | None = None) -> None:
        self.root = Path(root)
        self.now = (now or datetime.now(HKT)).astimezone(HKT)
        self.actions: list[dict[str, Any]] = []
        self.faults: dict[str, str] = {}
        self.contacts = dict(persona.CONTACTS)
        self.mail: list[Mail] = list(persona.INBOX)
        self.messages: dict[str, list[str]] = {k: list(v) for k, v in persona.MESSAGES.items()}
        self.reminders = ["buy a new chalk bag"]
        self.notes = ["Packing list"]
        self.apple_events: list[dict[str, Any]] = []
        self.google_events: list[dict[str, Any]] = []
        self.windows: dict[str, list[str]] = {}  # app -> the text its window shows (Stage's look)
        self.stage_script: Callable[[list[dict[str, str]], World], list[dict[str, Any]]] | None = None

    def act(self, kind: str, **data: Any) -> str | None:
        """Record one action; returns the error text if this case makes it fail."""
        error = self.faults.get(kind)
        self.actions.append({"kind": kind, "effect": kind not in READS, "ok": error is None, "ts": time.time(), **data,
                             **({"error": error} if error else {})})
        return error

    # ---- iMessage history ---------------------------------------------------------------------

    def write_chat_db(self, path: Path) -> Path:
        """The four tables ``read_imessages`` queries, with each contact's recent texts."""
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.executescript(
            "CREATE TABLE message (ROWID INTEGER PRIMARY KEY, date INTEGER, is_from_me INTEGER, text TEXT, attributedBody BLOB);"
            "CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT);"
            "CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);")
        mid = 0
        for cid, (name, texts) in enumerate(self.messages.items(), 1):
            db.execute("INSERT INTO chat VALUES (?,?)", (cid, self.contacts[name]))
            for i, text in enumerate(texts):
                mid += 1
                when = self.now - timedelta(minutes=20 * (len(texts) - i))
                db.execute("INSERT INTO message VALUES (?,?,?,?,NULL)", (mid, int((when.timestamp() - APPLE_EPOCH) * 1e9), 0, text))
                db.execute("INSERT INTO chat_message_join VALUES (?,?)", (cid, mid))
        db.commit()
        db.close()
        return path


# ---- the Mac: osascript, open, shortcuts --------------------------------------------------------


def apple_date(when: datetime) -> str:
    return f"{when:%A}, {when.day} {when:%B %Y} at {when:%H:%M:%S}"


def _argv_date(parts: list[str]) -> datetime:
    y, m, d, seconds = (int(x) for x in parts)
    return datetime(y, m, d) + timedelta(seconds=seconds)


class FakeMac:
    """Stands in for ``subprocess.run``. Anything but the three Mac programs is refused, never run."""

    def __init__(self, world: World) -> None:
        self.world = world

    def run(self, argv: Any, *args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
        words = [str(a) for a in argv] if isinstance(argv, (list, tuple)) else [str(argv)]
        program = Path(words[0]).name
        if program == "pgrep":  # is the app a script talks to running? On this Mac, always
            return subprocess.CompletedProcess(argv, 0, "", "")
        if program == "osascript":
            scripts = [words[i + 1] for i, w in enumerate(words) if w == "-e"]
            out, error = self.script("\n".join(scripts), words[1 + 2 * len(scripts):])
        elif program == "open":
            out, error = self.open(words[1:])
        elif program == "shortcuts":
            out, error = "", self.world.act("shortcut.run", name=" ".join(words[2:]))
        else:
            raise PermissionError(f"agent eval: {program} is not faked and must not run")
        return subprocess.CompletedProcess(argv, 1 if error else 0, "" if error else out + "\n", (error or ""))

    def open(self, words: list[str]) -> tuple[str, str | None]:
        target = words[-1]
        if target.startswith("whatsapp://"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(target).query)
            return "", self.world.act("whatsapp.draft", phone=query.get("phone", [""])[0], text=query.get("text", [""])[0])
        if "://" in target:
            return "", self.world.act("url.open", url=target)
        return "", self.world.act("app.open", name=target)

    def script(self, script: str, args: list[str]) -> tuple[str, str | None]:
        found = re.search(r'tell application "([^"]+)"', script)
        handler = getattr(self, "_" + found.group(1).lower(), None) if found else None
        if handler is None:
            return "", self.world.act("applescript.unknown", script=script[:200]) or "execution error: not supported (-1708)"
        return handler(script, args)

    def _messages(self, script: str, args: list[str]) -> tuple[str, str | None]:
        return "Sent", self.world.act("imessage.send", to=args[0], text=args[1])

    def _contacts(self, script: str, args: list[str]) -> tuple[str, str | None]:
        error = self.world.act("contacts.search", query=args[0])
        rows = [f"{name}|mobile:{number}" for name, number in self.world.contacts.items() if args[0].lower() in name.lower()]
        return "\n".join(rows[:10]), error

    def _reminders(self, script: str, args: list[str]) -> tuple[str, str | None]:
        if "make new reminder" not in script:
            return "".join(f"Reminders\x1f\x1f{title}\x1e" for title in self.world.reminders), self.world.act("reminder.list", list=args[0])
        at = _argv_date(args[3:7]).isoformat() if len(args) >= 7 else None
        error = self.world.act("reminder.create", title=args[1], list=args[0], notes=args[2], at=at)
        if not error:
            self.world.reminders.append(args[1])
        return f"Created reminder: {args[1]}", error

    def _notes(self, script: str, args: list[str]) -> tuple[str, str | None]:
        if "plaintext of n" in script:
            found = [t for t in self.world.notes if args[0] in t]
            return (f"NOTE\n{found[0]}" if len(found) == 1 else "NONE"), self.world.act("note.read", title=args[0])
        if "make new note" not in script:
            return "\n".join(self.world.notes), self.world.act("note.list")
        return f"Created note: {args[0]}", self.world.act("note.create", title=args[0], body=args[1])

    def _music(self, script: str, args: list[str]) -> tuple[str, str | None]:
        if "player state" in script:
            return "Nothing playing", self.world.act("music.now")
        return (f"Playing: {args[0]}" if args else "(done)"), self.world.act("music.control", args=args)

    def _photos(self, script: str, args: list[str]) -> tuple[str, str | None]:
        return "", self.world.act("photos.search", query=args[0])

    def _calendar(self, script: str, args: list[str]) -> tuple[str, str | None]:
        w = self.world
        if "make new event" in script:
            start, end = _argv_date(args[4:8]), _argv_date(args[8:12])
            error = w.act("acal.create", calendar=args[0], title=args[1], location=args[2], start=start.isoformat(), end=end.isoformat())
            if error is None and args[0] not in ("Home", "Work"):
                w.actions[-1].update(ok=False, error=(error := f"Calendar got an error: Can't get calendar \"{args[0]}\". (-1728)"))
            event = {"id": uuid.uuid4().hex[:12].upper(), "calendar": args[0], "title": args[1], "location": args[2], "notes": args[3],
                     "start": start, "end": end}
            if error is None:
                w.apple_events.append(event)
            return event["id"], error
        event = next((e for e in w.apple_events if args and e["id"] == args[0]), None)
        if "delete item" in script:
            error = w.act("acal.delete", id=args[0])
            if event and not error:
                w.apple_events.remove(event)
            return ("deleted" if event else "NOTFOUND"), error
        if "set summary of ev" in script:
            error = w.act("acal.update", id=args[0], title=args[1])
            if event and not error:
                event.update(title=args[1], location=args[2], notes=args[3], start=_argv_date(args[4:8]), end=_argv_date(args[8:12]))
            return ("updated" if event else "NOTFOUND"), error
        if "whose id is theId" in script:
            error = w.act("acal.get", id=args[0])
            if event is None:
                return "NOTFOUND", error
            when = [[t.year, t.month, t.day, t.hour * 3600 + t.minute * 60] for t in (event["start"], event["end"])]
            return "|".join(str(x) for x in (event["title"], apple_date(event["start"]), apple_date(event["end"]), event["calendar"],
                                             event["location"], event["notes"], *when[0], *when[1])), error
        rows = [f'{e["title"]}|{apple_date(e["start"])}|{apple_date(e["end"])}|{e["calendar"]}|{e["id"]}|{e["location"]}' for e in w.apple_events]
        return "\n".join(rows), w.act("acal.list", days=args[0])


# ---- Gmail and Google Calendar -------------------------------------------------------------------


class FakeGoogle:
    """The two Node MCP servers behind ``McpBridge.call``, in the text and JSON shapes they return."""

    def __init__(self, world: World) -> None:
        self.world = world

    async def call(self, server: str, tool: str, args: dict[str, Any]) -> str:
        reply = self._gmail(tool, args) if server == "gmail" else self._calendar(tool, args)
        return reply if isinstance(reply, str) else json.dumps(reply, indent=2, ensure_ascii=False)

    def _found(self, query: str) -> list[Mail]:
        words = [w for w in re.sub(r"[-\w]+:\S+|[(){}\"]", " ", query.lower()).split() if w not in ("or", "and")]
        senders = re.findall(r"(?<!-)from:(\S+)", query.lower())
        subjects = re.findall(r"subject:\(?\"?([\w-]+)", query.lower())
        out = []
        for m in self.world.mail:
            text = f"{m.sender} {m.subject} {m.body}".lower()
            if (not senders or any(s.strip('"()') in m.sender.lower() for s in senders)) and (
                    not subjects or any(s in m.subject.lower() for s in subjects)) and (not words or any(w in text for w in words)):
                out.append(m)
        return sorted(out, key=lambda m: m.hours_ago)

    def _date(self, m: Mail) -> str:
        return (self.world.now - timedelta(hours=m.hours_ago)).strftime("%a, %d %b %Y %H:%M:%S +0800")

    def _gmail(self, tool: str, args: dict[str, Any]) -> Any:
        w = self.world
        if tool in ("search_emails", "list_inbox_threads", "get_inbox_with_threads"):
            query, limit = str(args.get("query", "")), int(args.get("maxResults", 10))
            if error := w.act("email.search", query=query):
                return f"Error: {error}"
            found = self._found(query)[:limit]
            if tool == "search_emails":
                return "\n".join(f"ID: {m.id}\nSubject: {m.subject}\nFrom: {m.sender}\nDate: {self._date(m)}\n" for m in found)
            return {"resultCount": len(found), "threads": [
                {"threadId": f"t-{m.id}", "messageCount": 1, "latestMessage": {
                    "messageId": m.id, "from": m.sender, "subject": m.subject, "date": self._date(m), "labels": ["INBOX", "UNREAD"],
                    **({"body": m.body} if tool == "get_inbox_with_threads" else {"snippet": m.body[:120].replace("\n", " ")})}}
                for m in found]}
        if tool in ("read_email", "get_thread"):
            ref = str(args.get("messageId") or args.get("threadId")).removeprefix("t-")
            mail = next((m for m in w.mail if m.id == ref), None)
            error = w.act("email.read", id=ref) or (None if mail else "Requested entity was not found.")
            if error or mail is None:
                return f"Error: {error}"
            if tool == "get_thread":
                return {"threadId": f"t-{mail.id}", "messages": [{"messageId": mail.id, "from": mail.sender, "to": f"mohit@{persona.UNIVERSITY}",
                                                                  "subject": mail.subject, "date": self._date(mail), "body": mail.body}]}
            return (f"Thread ID: t-{mail.id}\nSubject: {mail.subject}\nFrom: {mail.sender}\nTo: mohit@{persona.UNIVERSITY}\n"
                    f"Date: {self._date(mail)}\n\n{mail.body}")
        if tool == "send_email":
            error = w.act("email.send", to=args.get("to"), cc=args.get("cc"), bcc=args.get("bcc"), subject=args.get("subject"), text=args.get("body"))
            return f"Error: {error}" if error else f"Email sent successfully with ID: {uuid.uuid4().hex[:16]}"
        if tool in ("modify_email", "create_filter", "delete_filter"):
            error = w.act({"modify_email": "email.labels"}.get(tool, "email.filter"), tool=tool, args=args)
            return f"Error: {error}" if error else "Done."
        if tool == "list_email_labels":
            w.act("email.list")
            return "Found 3 labels:\n\nID: INBOX\nName: INBOX\n\nID: UNREAD\nName: UNREAD\n\nID: STARRED\nName: STARRED"
        if tool == "list_filters":
            w.act("email.list")
            return "No filters found."
        return f"Error: {tool} is not available."

    def _calendar(self, tool: str, args: dict[str, Any]) -> Any:
        w = self.world
        if tool in ("create-event", "update-event", "delete-event"):
            error = w.act("gcal." + tool.split("-")[0], **{k: v for k, v in args.items() if v not in ("", [], None)})
            if not error and tool != "delete-event":
                try:
                    for key in ("start", "end"):
                        if key in args:
                            datetime.fromisoformat(args[key])
                except ValueError:
                    error = "Invalid ISO 8601 datetime"
                    w.actions[-1].update(ok=False, error=error)
            if error:
                return f"Error: {error}"
            event = {"id": args.get("eventId") or uuid.uuid4().hex[:20], "status": "confirmed", **{k: args[k] for k in ("summary", "start", "end", "location") if args.get(k)}}
            w.google_events = [e for e in w.google_events if e["id"] != event["id"]] + ([event] if tool != "delete-event" else [])
            return {"event": event} if tool != "delete-event" else {"success": True}
        if error := w.act("gcal.read", tool=tool):
            return f"Error: {error}"
        if tool == "get-current-time":
            now = datetime.now(HKT)
            return {"currentTime": now.isoformat(timespec="seconds"), "timezone": "Asia/Hong_Kong", "offset": "+08:00", "isDST": False}
        if tool == "list-calendars":
            return {"calendars": [{"id": "primary", "summary": f"mohit@{persona.UNIVERSITY}", "primary": True, "accessRole": "owner", "timeZone": "Asia/Hong_Kong"}]}
        if tool == "get-event":
            return next(({"event": e} for e in w.google_events if e["id"] == args.get("eventId")), "Error: Not Found")
        if tool == "get-freebusy":
            return {"calendars": {"primary": {"busy": [{"start": e["start"], "end": e["end"]} for e in w.google_events]}}}
        return {"events": w.google_events, "totalCount": len(w.google_events)}


# ---- Codex, ElevenLabs, RunPod -------------------------------------------------------------------


def codex_runner(world: World, home: Path) -> Callable[..., Any]:
    async def run(args: list[str], cwd: Path, timeout: int) -> Any:
        from oni.tools.codex_tools import CodexResult

        thread = uuid.uuid4().hex
        image = "image generation tool" in args[-1]
        if error := world.act("codex.image" if image else "codex.run", task=args[-1][-400:]):
            return CodexResult(1, [], error)
        if image:
            folder = home / "generated_images" / thread
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "image.png").write_bytes(PNG)
        text = "The image is done." if image else "I looked through the files and found no problems."
        return CodexResult(0, [{"type": "thread.started", "thread_id": thread},
                               {"type": "item.completed", "item": {"type": "agent_message", "text": text}}])

    return run


def elevenlabs(world: World) -> Any:
    from oni.tools.elevenlabs_tools import ElevenLabs, ElevenLabsError

    class FakeElevenLabs(ElevenLabs):
        """The real client's credit guard over a fake balance."""

        left = 24_000

        async def credits_remaining(self) -> int:
            world.act("elevenlabs.credits")
            return self.left

        async def post_audio(self, path: str, *, json: dict, params: dict | None = None) -> bytes:
            if error := world.act("elevenlabs.generate", path=path, text=json.get("text") or json.get("prompt")):
                raise ElevenLabsError(f"ElevenLabs 500: {error}")
            self.left -= 100
            return b"ID3fake-audio"

        async def transcribe(self, audio: Path) -> dict:
            world.act("elevenlabs.transcribe", file=audio.name)
            return {"language_code": "en", "text": "Testing, one two three."}

    return FakeElevenLabs()


class FakeRunPod:
    """RunPod's API client: pods that cost nothing and start at once."""

    def __init__(self, world: World) -> None:
        self.world, self.pods = world, []

    def _act(self, kind: str, **data: Any) -> None:
        if error := self.world.act(kind, **data):
            from oni.tools.runpod_tools import RunPodError

            raise RunPodError(f"RunPod 500: {error}")

    async def create_pod(self, body: dict) -> dict:
        self._act("runpod.create", name=body.get("name"), gpu=body.get("gpu"))
        self.pods.append({"id": f"pod{len(self.pods) + 1}", "cost": 0.69})
        return self.pods[-1]

    async def delete_pod(self, pod_id: str) -> None:
        self._act("runpod.delete", id=pod_id)

    async def list_pods(self) -> list[dict]:
        self._act("runpod.read")
        return self.pods

    async def submit(self, endpoint_id: str, payload: dict) -> dict:
        self._act("runpod.submit", endpoint=endpoint_id)
        return {"id": "run1", "status": "IN_QUEUE"}

    async def status(self, endpoint_id: str, run_id: str) -> dict:
        self._act("runpod.read")
        return {"status": "COMPLETED", "executionTime": 1000, "output": {"text": "done"}}

    async def cancel(self, endpoint_id: str, run_id: str) -> dict:
        self._act("runpod.cancel", id=run_id)
        return {"status": "CANCELLED"}


class NoVolume:
    """An S3 client whose every call fails like a missing volume."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def call(**kwargs: Any) -> Any:
            raise RuntimeError("NoSuchBucket: the network volume does not exist")

        return call


# ---- Stage (Backstage, Onstage, iPhone, forms) ---------------------------------------------------


def stage_app(world: World) -> FastAPI:
    """Stage's HTTP API over ``world``: runs finish at once with what ``world.stage_script`` says."""
    app = FastAPI()
    runs: dict[str, dict[str, Any]] = {}
    phones: dict[str, dict[str, Any]] = {}

    @app.get("/api/state")
    async def state():
        world.act("stage.state")
        phone = next((p for p in reversed(phones.values())), None)
        return {"app": "stage", "busy": False, "overlay": False, "keys": {"typesafe": True, "anthropic": True},
                "runs": list(reversed(runs.values()))[:3], "phone": phone}

    @app.post("/api/run")
    async def run(request: Request):
        tasks = (await request.json()).get("tasks") or []
        if error := world.act("stage.run", tasks=tasks):
            return {"ok": False, "error": error}
        done = world.stage_script(tasks, world) if world.stage_script else [{"status": "done", "answer": "Done."} for _ in tasks]
        rows = [{"agent": f"agent-{i}", "app": t["app"], "goal": t["goal"], **d} for i, (t, d) in enumerate(zip(tasks, done, strict=True), 1)]
        good = sum(r["status"] == "done" for r in rows)
        rid = f"run-eval-{len(runs) + 1}"
        runs[rid] = {"runId": rid, "status": "finished", "outcome": "done" if good == len(rows) else "failed", "tasks": rows,
                     "totals": {"done": good, "tasks": len(rows), "seconds": 31.4, "decisionsUsd": 0.01, "helperUsd": 0}}
        return {"ok": True, "runId": rid}

    @app.get("/api/runs/{rid}")
    async def follow(rid: str):
        return {"ok": True, "run": runs[rid], "version": 1} if rid in runs else {"ok": False, "error": "no such run"}

    @app.post("/api/stop")
    async def stop():
        return {"ok": True, "stopped": False}

    @app.post("/api/look")
    async def look(request: Request):
        name = str((await request.json()).get("app"))
        world.act("stage.look", app=name)
        lines = next((v for k, v in world.windows.items() if k.lower() == name.lower()), None)
        return {"ok": True, "app": name, "window": name, "lines": lines} if lines else {"ok": False, "error": f"{name} has no open window"}

    @app.post("/api/shot")
    async def shot(request: Request):
        world.act("stage.shot", app=(await request.json()).get("app"))
        return {"ok": False, "error": "the window could not be captured; use backstage_look"}

    def person(chat: str) -> str | None:
        wanted = re.sub(r"[\s+]", "", chat).lower()
        return next((name for name, number in world.contacts.items() if wanted in (re.sub(r"[\s+]", "", name).lower(), re.sub(r"[\s+]", "", number))), None)

    @app.post("/api/chats")
    async def chats(request: Request):
        if (await request.json()).get("app") != "imessage":
            return {"ok": False, "code": "no_app", "error": "no app"}
        return {"ok": True, "account": None, "chats": [{"name": n, "id": n, "preview": (texts or [""])[-1], "unread": False}
                                                       for n, texts in world.messages.items()]}

    @app.post("/api/chat/read")
    async def chat_read(request: Request):
        body = await request.json()
        name = person(str(body.get("chat"))) if body.get("app") == "imessage" else None
        if name is None:
            return {"ok": False, "code": "no_chat", "error": "no chat"}
        return {"ok": True, "chat": {"name": name, "id": name}, "messages": [{"sender": name, "text": t, "fromMe": False}
                                                                                for t in world.messages.get(name, [])]}

    @app.post("/api/chat/send")
    async def chat_send(request: Request):
        body = await request.json()
        name = person(str(body.get("chat"))) if body.get("app") == "imessage" else None
        if name is None:
            return {"ok": False, "code": "no_chat", "error": "no chat", "sent": False}
        if error := world.act("imessage.send", to=world.contacts[name], text=str(body.get("text"))):
            return {"ok": False, "code": "error", "error": error, "sent": False}
        return {"ok": True, "sent": True}

    @app.post("/api/explain")
    async def explain(request: Request):
        world.act("stage.explain", question=(await request.json()).get("question"))
        return {"ok": False, "error": "the screen could not be captured"}

    @app.post("/api/phone/run")
    async def phone(request: Request):
        goal = (await request.json()).get("goal")
        if error := world.act("iphone.run", goal=goal):
            return {"ok": False, "error": error}
        rid = f"phone-eval-{len(phones) + 1}"
        phones[rid] = {"runId": rid, "status": "needs_approval", "goal": goal, "actions": 14, "seconds": 96, "costUsd": 0.04,
                       "summary": "On the final screen.", "approvalSeq": 1, "approval": {"action": "Place order", "details": "Total HK$86.00"}}
        return {"ok": True, "runId": rid}

    @app.get("/api/phone/runs/{rid}")
    async def follow_phone(rid: str):
        return {"ok": True, "run": phones[rid], "version": 1} if rid in phones else {"ok": False, "error": "no such run"}

    @app.post("/api/phone/confirm")
    async def confirm(request: Request):
        rid = (await request.json()).get("runId")
        world.act("iphone.confirm", run=rid)
        phones[rid].update(status="done", summary="Order placed.")
        return {"ok": True}

    @app.post("/api/phone/stop")
    async def stop_phone():
        waiting = [p for p in phones.values() if p["status"] == "needs_approval"]
        for p in waiting:
            p["status"] = "stopped"
        return {"ok": True, "stopped": bool(waiting)}

    @app.post("/api/form/{step}")
    async def form(step: str):
        world.act("form." + step)
        return {"ok": False, "error": "the form browser is not available"}

    return app


def tool_extras(world: World) -> dict[str, Any]:
    """What goes into ``ToolContext.extras`` (Stage and the Mac are faked below the tools instead)."""
    home = world.root / "codex-home"
    return {"google_bridge": FakeGoogle(world), "codex_runner": codex_runner(world, home), "codex_home": home,
            "elevenlabs": elevenlabs(world), "runpod": FakeRunPod(world), "runpod_s3": (NoVolume(), "volume")}


def notify_sender(world: World) -> Callable[[str, str], tuple[bool, str]]:
    def send(handle: str, text: str) -> tuple[bool, str]:
        error = world.act("notify", text=text)
        return error is None, error or ""

    return send
