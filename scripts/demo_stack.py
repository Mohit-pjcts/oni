"""Run Oni's real backend on INVENTED data and a scripted engine: for designing, testing and photographing the dashboard.

Everything the dashboard reads is seeded (Spaces, a linked Vault, days of Stream history with traces, board, calendar,
journal, automations, brief, alerts, media, costs) and every turn is a script, so it needs no Claude, no network, no
paid provider and shows nothing personal. The same ``--now`` always gives the same content.

    .venv/bin/python scripts/demo_stack.py                          # http://127.0.0.1:8890, dashboard/dist
    .venv/bin/python scripts/demo_stack.py --scenario busy          # three turns running, two queued
    .venv/bin/python scripts/demo_stack.py --dashboard some/dist --port 8891 --speed 4

Scenarios: ``normal``; ``empty`` (first run); ``busy``; ``approval`` (a send, a taint-only gate and a background job wait
for a click); ``error`` (Claude signed out, no Codex, providers unreadable); ``offline`` (the page loads, the API answers
503). And three where Claude is out and the real failover engine decides: ``codex`` (login expired, Codex answers), ``limit``
(usage limit reached, Codex answers) and ``neither`` (Codex is at its own limit too).

In any scenario, what you type picks the turn: "text ..." asks for approval, "look up ..." reads the web and taints,
"code" or "table" shows rich Markdown, "fail" ends in an error, "long" runs for minutes, anything else searches the Vault.
"use up the limit" and "sign Claude out" make Claude stop half way, so Codex takes over; "bring Claude back" ends that.
A message of eight words or more about a "choir" gets the offer to make a Space.

``seal_process`` is the safety net: once called, this process cannot start a program, connect beyond loopback, or open
Mohit's real ~/.oni, Vault or Media. So a button that would send a message or call a provider fails instead.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import math
import os
import pwd
import random
import re
import shutil
import sys
import tempfile
import time
import uuid
import wave
import zlib
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import numpy as np

SCENARIOS = ("normal", "empty", "busy", "approval", "error", "offline", "codex", "limit", "neither")
HKT = ZoneInfo("Asia/Hong_Kong")
BLANK = ("ONI_NOTIFY_HANDLE", "ELEVENLABS_API_KEY", "ELEVENLABS_AGENT_ID", "RUNPOD_API_KEY", "HF_TOKEN", "GMAIL_MCP_SERVER_PATH",
         "GOOGLE_CALENDAR_MCP_SERVER_PATH", "GOOGLE_CALENDAR_MCP_CREDENTIALS", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY",
         "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
MINUTE, HOUR, DAY = 60.0, 3600.0, 86400.0


# ---- isolation -------------------------------------------------------------------------------------------------------

def configure(root: Path, port: int, dashboard: Path | None = None) -> None:
    """Point every path Oni knows at ``root`` and blank every key. Call before importing ``oni``."""
    docs = root / "Documents"
    os.environ.update({"HOME": str(root), "CODEX_HOME": str(root / ".codex"), "ONI_DATA_DIR": str(root / ".oni"),
                       "ONI_VAULT_DIR": str(docs / "OniVault"), "ONI_MEDIA_DIR": str(docs / "OniMedia"),
                       "STAGE_RUNS_DIR": str(root / "stage-runs"), "ONI_SERVER_HOST": "127.0.0.1", "ONI_SERVER_PORT": str(port),
                       "ONI_TOOLS_PORT": str(port + 1), "ONI_FAILOVER": "off", **dict.fromkeys(BLANK, "")})
    if dashboard:
        os.environ["ONI_DASHBOARD_DIR"] = str(dashboard.resolve())


def seal_process() -> None:
    """Refuse, for the rest of this process, anything that could act on or read from the real world (an audit hook)."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)  # the real one, whatever $HOME says
    private = tuple(os.path.realpath(home / p).casefold() for p in (".oni", ".codex", "Documents/OniVault", "Documents/OniMedia"))

    def hook(event: str, args: tuple) -> None:
        if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
            raise PermissionError(f"demo stack: starting a program is blocked ({args[0]!r})")
        if event == "socket.connect":
            address = args[1]
            if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
                raise PermissionError(f"demo stack: network is blocked ({address[0]})")
        if event in ("open", "sqlite3.connect", "os.listdir", "os.scandir") and args and isinstance(args[0], (str, bytes, os.PathLike)):
            name = os.fsdecode(args[0])
            if name.startswith("file:"):  # an SQLite URI
                name = re.sub("^//(localhost)?(?=/)", "", unquote(name[5:].split("?")[0]))
            path = os.path.realpath(os.path.expanduser(name)).casefold()  # the disk ignores case, and links lead anywhere
            if any(path == p or path.startswith(p + os.sep) for p in private):
                raise PermissionError(f"demo stack: {path} is private and blocked")

    sys.addaudithook(hook)


@contextlib.contextmanager
def at(ts: float, rng: random.Random) -> Iterator[None]:
    """Run store code as if it were ``ts``, with repeatable ids, so seeding goes through the real store methods."""
    moment = datetime.fromtimestamp(ts, HKT)

    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    class Day(date):
        @classmethod
        def today(cls):
            return moment.date()

    with mock.patch("time.time", lambda: ts), mock.patch("uuid.uuid4", lambda: uuid.UUID(int=rng.getrandbits(128), version=4)), \
            mock.patch("oni.media.datetime", Then), mock.patch("oni.board.datetime", Then), mock.patch("oni.diary_store.date", Day):
        yield


# ---- turn scripts: played into the trace store when seeding, and live by the engine ----------------------------------

@dataclass
class Step:
    kind: str  # think | say | call | taint | ask | hold | fail | switch | back
    data: dict[str, Any] = field(default_factory=dict)
    secs: float = 1.0


BUILTIN = {"Bash", "Read", "Write", "Edit", "Glob", "Grep", "Agent", "WebSearch", "WebFetch"}


def full(name: str) -> str:
    return name if name in BUILTIN else f"mcp__oni__{name}"


def wire(name: str, output: str) -> str:
    """A result preview exactly as the engine stores it: oni-tools' JSON envelope, clipped at 400 characters."""
    text = output if name in BUILTIN else json.dumps({"result": output}, ensure_ascii=False)
    return text if len(text) <= 400 else text[:400] + "…"


def think(text: str, secs: float = 1.5) -> Step:
    return Step("think", {"text": text}, secs)


def say(text: str, secs: float = 0.8) -> Step:
    return Step("say", {"text": text}, secs)


def call(name: str, input: dict[str, Any], output: str, secs: float = 1.2, ok: bool = True, parent: str | None = None, id: str | None = None) -> Step:
    return Step("call", {"name": name, "input": input, "output": output, "ok": ok, "parent": parent, "id": id}, secs)


def taint(tool: str, reason: str) -> Step:
    return Step("taint", {"tool": full(tool), "reason": reason}, 0.1)


def ask(name: str, input: dict[str, Any], output: str, reason: str, taint_only: bool = False, approved: bool = True) -> Step:
    """A tool call that waits for a click. ``approved`` is what happened when it is played as history."""
    return Step("ask", {"name": name, "input": input, "output": output, "reason": reason, "taint_only": taint_only, "approved": approved}, 6)


def hold(name: str, input: dict[str, Any]) -> Step:
    """A tool call that never comes back by itself: a stable "still running" state (Stop ends it)."""
    return Step("hold", {"name": name, "input": input})


def fail(message: str, kind: str = "engine") -> Step:
    return Step("fail", {"message": message, "kind": kind})


def switch(reason: str) -> Step:
    """Codex takes the message over (history only: live, the failover engine says so itself)."""
    return Step("switch", {"from": "claude", "to": "codex", "reason": reason, "resets_at": None}, 0.2)


def search(query: str, *hits: str, secs: float = 0.7) -> Step:
    return call("search_vault", {"query": query}, "\n".join(f"- {h}" for h in hits) or "No notes match.", secs)


def read(path: str, text: str, secs: float = 0.4) -> Step:
    return call("read_vault_note", {"note": path}, f"[{path}]\n{text}", secs)


def research(question: str, query: str, pages: list[tuple[str, str]], summary: str) -> list[Step]:
    """The researcher subagent: its inner calls carry the id of the call that spawned it, as the SDK reports them."""
    spawn = "toolu_01" + hashlib.sha1(question.encode()).hexdigest()[:20]
    inner = [call("WebSearch", {"query": query}, f'Web search results for query: "{query}"', 1.6, parent=spawn)]
    inner += [call("WebFetch", {"url": url, "prompt": question}, text, 1.4, parent=spawn) for url, text in pages]
    return [Step("spawn", {"id": spawn, "input": {"subagent_type": "researcher", "description": query, "prompt": question}}, 0.3),
            *inner, Step("spawned", {"id": spawn, "output": summary}, 0.6)]


@dataclass
class Script:
    steps: list[Step]
    reply: str = ""
    engine: str = "claude"  # who answered it, when played as history
    declined: str = "All right, I haven't sent it. The draft is above if you want to change it."
    state: str = "done"  # how the message ended when played as history; "failed" follows from a ``fail`` step


# ---- the invented world: a student, five courses and projects, a few friends -----------------------------------------

@dataclass
class DemoSpace:
    id: str
    aliases: list[str]
    description: str
    folder: str
    notes: str  # "Title: one sentence" per line
    status: str = "active"


SPACES = [
    DemoSpace("OCEN2104", ["Coastal Engineering", "waves course"], "Course: waves, tides and structures that stand in them.", "Courses/OCEN2104", """
Linear Wave Theory: Small-amplitude waves on constant depth; the dispersion relation ties period, depth and wavelength.
Dispersion Relation: Solve omega squared = g k tanh(kh) by iteration; five Newton steps are plenty.
Shoaling and Refraction: Waves slow in shallow water, so crests turn towards the shore and heights change.
Breaking Criteria: The first guess is a height of 0.78 times the depth; steep beds break later.
Longshore Drift: Oblique waves push sand along the beach; the CERC formula gives the order of magnitude.
Breakwater Types: Rubble mound, caisson and floating, with where each one fails first.
Hudson Formula: Armour unit weight from design wave height, slope and a stability coefficient.
Tidal Constituents: M2 and S2 carry most of the signal here; their beat is the spring-neap cycle.
Lab 3 Wave Flume: Reflection coefficient of the 1:4 slope came out at 0.31, a little above theory.
Group Report Outline: Six sections; mine are site data and the overtopping check."""),
    DemoSpace("LING1207", ["Language and Mind", "linguistics"], "Course: how people learn, store and use language.", "Courses/LING1207", """
Phonemes and Allophones: A phoneme is a contrast in the mind; allophones are how it comes out.
Garden Path Sentences: The parser commits early, then has to walk back.
Critical Period: Age matters most for accent and least for vocabulary.
Mental Lexicon: Words are found by sound, meaning and frequency at once.
Bilingual Switching: The cost of switching is asymmetric, larger into the stronger language.
Speech Errors: Slips keep the word shape, which says planning happens in layers.
Essay Two Plan: Argue that prediction, not memory, explains the garden path data.
Sign Language Phonology: Handshape, location and movement play the part of phonemes."""),
    DemoSpace("STAT2310", ["Applied Probability", "probability course"], "Course: random variables, Markov chains, queues.", "Courses/STAT2310", """
Conditional Expectation: Average inside each case first, then over the cases.
Poisson Process: Counts are Poisson, gaps are exponential, and the past does not matter.
Markov Chains: The next state depends on the present one only; write the matrix first.
Stationary Distribution: Solve pi P = pi; it exists and is unique for an irreducible, aperiodic chain.
Birth Death Processes: Balance the flow across each cut instead of each state.
M-M-1 Queue: Mean number in the system is rho over one minus rho.
Moment Generating Functions: Differentiate at zero; sums of independent variables multiply.
Law of Large Numbers: The average settles down; the sum does not.
Problem Sheet 7: Question 4 needs the cut equations, not the global ones.
Formula Sheet: One side of A4, handwritten, allowed in the exam."""),
    DemoSpace("DSGN1150", ["Design Studio", "studio"], "Course: drawing, prototyping and crit.", "Courses/DSGN1150", """
Crit Notes: Less explaining, more showing; start from the object.
Type Specimens: Set the same paragraph six ways before choosing.
Colour Studies: Two strong hues and four quiet ones work better than six equals.
Paper Prototype Two: The fold holds; the hinge tears after about forty openings.
Studio Brief Three: Make a tool for one person and one task."""),
    DemoSpace("Kelpie", ["ROV", "underwater robot"], "A small tethered underwater robot built with three friends.", "Projects/Kelpie", """
Hull Design: Two acrylic tubes in a printed frame; the lower one holds the batteries.
Thruster Layout: Four vectored thrusters for the plane and two for depth.
Tether Notes: Neutral at 1025 kg per cubic metre; add a foam collar every two metres.
Buoyancy Budget: 140 grams positive with the camera fitted, trimmed with washers.
Camera Housing: The flat port distorts at the edges; a dome is on order.
Pressure Test Log: Held 3 bar for forty minutes, then a slow weep at gland two.
Depth Controller: PID with feed-forward for buoyancy; the integral winds up at the surface.
Bill of Materials: 41 lines, 312 pounds so far, two parts still quoted.
Dive Plan Harbour Test: Slack water, one line tender, one pilot, thirty minutes.
Failure Modes: Water in the tube, a snagged tether, a brown-out under full thrust.
Firmware Notes: The watchdog resets the thrusters if the link is quiet for 500 ms."""),
    DemoSpace("Ridge 50", ["trail race", "ultra"], "Training for a 50 km trail race in spring.", "Areas/Ridge 50", """
Training Block One: Four weeks of easy volume, one long run, one hill session.
Long Run Log: 24 km with 1100 m of climb felt controlled until the last descent.
Fuelling Plan: Sixty grams of carbohydrate an hour, started in the first twenty minutes.
Kit List: Poles, two soft flasks, head torch, foil blanket, whistle.
Ankle Rehab: Single-leg balance and calf raises every other day."""),
    DemoSpace("Lisbon Trip", ["Lisbon", "Portugal"], "Five days in Lisbon after exams with Ines and Theo.", "Projects/Lisbon Trip", """
Lisbon Itinerary: Alfama and the river first, Sintra on the third day, a slow last morning.
Places to Eat: Tinned fish bar, the market at lunch, a bakery two streets from the flat.
Packing List: One bag each, rain shell, comfortable shoes for the hills.
Flight Options: The direct flight costs forty more and saves five hours.
Lisbon Budget: 480 each without flights; the flat is the largest part."""),
    DemoSpace("Night Radio", ["podcast", "radio show"], "A short late-night audio show made with Priya.", "Projects/Night Radio", """
Episode 4 Script: A night ferry, told by the people who never get off.
Sound Palette: Engine hum, rope on wood, a kettle, distant announcements.
Interview Questions: Ask for one object, one smell and one mistake.
Recording Setup: Two dynamic mics, one recorder, blankets over the door.
Release Checklist: Loudness at -16, chapter marks, transcript, cover."""),
    DemoSpace("Internships", ["job applications", "applications"], "Summer internship applications.", "Areas/Internships", """
Application Tracker: Eleven sent, three replies, one interview booked.
Cover Letter Base: Opens with the pressure test, not with my degree.
Interview Prep: Three stories: the leak, the late report, the argument about scope.
Company Shortlist: Survey firms, two robotics start-ups, one port authority."""),
    DemoSpace("Flat Hunt", ["apartment", "flat"], "Finding a flat for next year with Kofi.", "Areas/Flat Hunt", """
Viewing Notes: Third floor, morning light, loud road, honest agent.
Must Haves: Two real bedrooms, a window in the kitchen, under fifty minutes to campus.
Rent Comparison: Six flats by rent, bills, distance and noise."""),
    DemoSpace("Sourdough", ["bread", "baking"], "Bread experiments.", "Areas/Sourdough", """
Starter Log: Doubles in five hours at 24 degrees, eight when the kitchen is cold.
House Loaf: 75 percent hydration, 20 percent wholemeal, overnight in the fridge.
Oven Notes: Steam for the first fifteen minutes, then the lid comes off."""),
    DemoSpace("Summer School", ["exchange"], "Four weeks of ocean robotics last summer. Finished.", "Archive/Summer School", """
Course Handbook: Weekly labs, one field day, a poster at the end.
Poster Draft: A cheap turbidity sensor and what it can't tell you.""", status="archived"),
]
LOOSE_NOTES = {
    "People": """
Ines Duarte: Friend from the exchange; draws maps, plans trips, answers late.
Theo Marsh: Builds the Kelpie electronics; prefers calls to messages.
Priya Raman: Makes Night Radio with me; edits faster than I write.
Kofi Mensah: Flatmate for next year; careful with contracts.
Dr Halloran: Teaches coastal engineering; office hours on Thursday.""",
    "Reading": """
The Sea Around Us: Slow, exact and generous about what is not known.
How Buildings Learn: Things last when their layers can change at different speeds.
Thinking in Bets: Judge the decision, not the result.
A Pattern Language: Light on two sides of every room.
Notes on Craft: Repeat the boring part until it is not boring.""",
    "Oni": """
Preferences: Short answers, sources by note name, metric units.
How Oni Files Things: One Space per topic; anything else stays unfiled.""",
}
DIARY = [
    "Harbour test on Saturday. Checked the seals twice and wrote the dive plan so nobody has to remember it.\n\nTo do before nine:\n- charge both packs\n- print the tender card\n- buy tape",
    "Long run in the rain. Slower than planned and better than planned.",
    "Studio crit went well once I stopped talking. The hinge is still the weak part.",
    "Bread came out flat. The kitchen was 17 degrees all night, so that is probably the whole story.",
    "Finished the overtopping check for the group report. **0.8 l/s per metre**, under the limit, and I trust the number.",
    "Called Ines about Lisbon. We agreed on the slow last morning.",
    "Two problem sheets in one evening. The queueing one finally makes sense if I draw the cut first.",
    "Quiet day. Read forty pages, cooked, slept early.",
]
BOARD = [  # (column, priority, title, description, space)
    ("todo", "high", "Replace the seal at gland two", "Pressure test wept after 40 minutes. New O-ring is in the parts box.", "Kelpie"),
    ("todo", "medium", "Book the Sintra train", "", "Lisbon Trip"),
    ("todo", "medium", "Ask Dr Halloran about the design wave", "Is the 50-year height given or do we derive it?", "OCEN2104"),
    ("todo", "low", "Try the 80 percent loaf", "", "Sourdough"),
    ("todo", "low", "Return two library books", "", None),
    ("in-progress", "high", "Essay two: first full draft", "1,500 words. Sections one and two are done; the bilingual evidence is not.", "LING1207"),
    ("in-progress", "medium", "Depth controller anti-windup", "Clamp the integral when the thrusters saturate.", "Kelpie"),
    ("in-progress", "medium", "Mix episode 4", "", "Night Radio"),
    ("in-review", "high", "Group report: site data section", "Kofi is checking the tide table numbers.", "OCEN2104"),
    ("in-review", "low", "Cover letter, port authority", "Waiting for Priya's comments.", "Internships"),
    ("done", "high", "Harbour dive plan", "Signed off by everyone on the boat.", "Kelpie"),
    ("done", "medium", "Problem sheet 7", "", "STAT2310"),
    ("done", "medium", "Compare six flats", "The note has rent, bills and commute.", "Flat Hunt"),
    ("done", "low", "Order head torch batteries", "", "Ridge 50"),
]
AUTOMATIONS = [  # (name, goal, hour, pre_approved, enabled, [(days ago, status, summary, tool calls)])
    ("Tide check", "Read the harbour tide table note and tell me tomorrow's slack water times.", 19, [], True,
     [(d, "done", f"Slack water tomorrow at {6 + d}:1{d} and {12 + d}:4{d}.", [{"tool": "read_vault_note", "input": {"note": "Tidal Constituents"}}]) for d in range(5, 0, -1)]),
    ("Sunday training summary", "Summarise this week's runs from the Long Run Log and send it to my running partner.", 20,
     [{"tool": "send_imessage", "recipients": ["+44 7700 900142"]}], True,
     [(9, "done", "Sent: 41 km, 1,650 m of climb, one hill session.", [{"tool": "send_imessage", "input": {"recipient": "+44 7700 900142"}}]),
      (2, "error", "the Long Run Log has no entries for this week", [])]),
    ("Application follow-ups", "List applications older than two weeks with no reply and draft a short follow-up for each.", None, [], False, []),
]
BRIEFS = [  # (days ago, text, delivered, note)
    (4, "Essay two outline is due Friday [Calendar].\nTheo asked whether the harbour test moves to Saturday [Gmail: Harbour test].\nKelpie: gland two still open [Board: ONI-1].", True, ""),
    (3, "", True, "nothing worth saying"),
    (2, "Lab at 14:00, room B2 [Calendar].\nThe port authority wants two interview slots by tonight [Gmail: Interview times].", True, ""),
    (1, "Rain until noon, so the long run is better after lunch [Calendar].\nProblem sheet 8 opens today [Vault: Courses/STAT2310].", False, "quiet hours: saved, not sent"),
    (0, "Studio crit at 10:00, bring the second hinge [Calendar].\nEssay two is one draft behind plan: section three has no sources yet [Board: ONI-6].\nInes sent two flat options for Lisbon and needs a yes today [Gmail: Alfama flat].", True, ""),
]
ALERTS = [  # (hours ago, text, delivered, note)
    (74, "New: Harbour test, 9:00 at Pier 4 [Calendar]", True, ""),
    (49, "Changed: OCEN2104 lab, now 14:00 @ Room B2 [Calendar]\nIn 30 min: Studio crit [Calendar]", True, ""),
    (22, "Removed: Reading group, was 18:00 [Calendar]", True, ""),
    (3, "In 30 min: Call with Theo [Calendar]", False, "Error: could not send the notification"),
]
MEDIA = [  # (days ago, kind, style, label, engine, cost, space)
    (0, "image", "contour", "Topographic print of a sea floor, cream lines on deep blue", "codex", 0, "Kelpie"),
    (0, "image", "dusk", "Night ferry leaving a harbour, wide poster, grain", "codex", 0, "Night Radio"),
    (1, "image", "waves", "Interference pattern of two wave sources, two-colour risograph", "codex", 0, "OCEN2104"),
    (1, "audio", "tone", "Engine hum with slow beating, 6 seconds, loopable", "elevenlabs", 0, "Night Radio"),
    (2, "image", "grid", "Exploded view of a paper hinge on a drafting grid", "codex", 0, "DSGN1150"),
    (3, "image", "dusk", "Ridge line at first light, muted oranges", "codex", 0, "Ridge 50"),
    (4, "image", "contour", "Map texture for the Lisbon plan, warm paper", "runpod", 0.04, "Lisbon Trip"),
    (5, "image", "waves", "Cover for episode 4, two circles meeting", "runpod", 0.06, "Night Radio"),
    (6, "audio", "tone", "Kettle and distant announcement, 6 seconds", "elevenlabs", 0, None),
    (7, "image", "grid", "Bread crumb structure as a tiled pattern", "codex", 0, None),
]

RICH = Script([
    think("They want something they can run and then compare. Check the note for the sheet's numbers first."),
    search("M/M/1 queue mean number in system", "Courses/STAT2310/M-M-1 Queue.md: …mean number in the system is rho over one minus rho…",
           "Courses/STAT2310/Birth Death Processes.md › Balance (related passage): …the flow across each cut…"),
    read("Courses/STAT2310/M-M-1 Queue.md", "# M-M-1 Queue\nMean number in the system is rho over one minus rho."),
    call("Write", {"file_path": "queue_sim.py", "content": "import random\n"}, "File created successfully at: queue_sim.py", 0.4),
    call("Bash", {"command": "python queue_sim.py", "description": "Run the simulation"}, "rho=0.50  sim=1.003  theory=1.000\nrho=0.80  sim=3.962  theory=4.000\nrho=0.95  sim=17.71  theory=19.00", 3.1),
], """The simulation matches theory until the queue is nearly full.

| Load ρ | Simulated | Theory ρ/(1−ρ) | Error |
|---:|---:|---:|---:|
| 0.50 | 1.00 | 1.00 | 0.3% |
| 0.80 | 3.96 | 4.00 | 1.0% |
| 0.95 | 17.71 | 19.00 | 6.8% |

The loop is short:

```python
def simulate(rho: float, n: int = 200_000) -> float:
    t = area = 0.0
    queue = 0
    for _ in range(n):
        rate = 1.0 + (rho if queue else rho - 1.0)
        dt = random.expovariate(rate if queue else rho)
        area += queue * dt
        t += dt
        queue += 1 if not queue or random.random() < rho / (1 + rho) else -1
    return area / t
```

Why 0.95 is off:

1. Near saturation the queue remembers its past for a long time.
2. 200,000 events is **not enough** for it to forget.
3. Use a longer run, or report a confidence interval from batches.

Source: `Courses/STAT2310/M-M-1 Queue.md`.""")
APPROVAL = Script([
    think("They want Ines told. Find the plan first, then draft it; the send will ask."),
    search("Lisbon last morning plan", "Projects/Lisbon Trip/Lisbon Itinerary.md: …a slow last morning…"),
    call("contacts_search", {"query": "Ines"}, "Ines Duarte | +44 7700 900118 | ines@example.org", 0.6),
    ask("send_imessage", {"recipient": "+44 7700 900118", "message": "Yes to the Alfama flat. Can you book it today? I'll send my half tonight."},
        "Sent to Ines Duarte.", "send_imessage sends something to another person"),
], "Sent to Ines: yes to the Alfama flat, and you'll pay your half tonight. I added that as a reminder for 20:00.")
WEB = Script([
    *research("When is slack water at the harbour this Saturday?", "harbour tide table Saturday slack water",
              [("https://tides.example.org/harbour", "High water 08:52 (2.1 m), low water 15:06 (0.6 m). Slack about 20 minutes either side.")],
              "Slack water on Saturday is about 08:30 to 09:10 (tides.example.org)."),
    call("form_open", {"url": "https://boats.example.net/pier-4"}, "Pier 4 booking. Fields: name, date, boat length.", 1.4),
    taint("form_open", "form_open read https://boats.example.net/pier-4, which is not a trusted site"),
    call("schedule_add", {"title": "Harbour test", "date": "Saturday", "kind": "study", "start_time": "08:30"}, "Added: Harbour test, Sat 08:30", 0.4),
], "Slack water on Saturday is about **08:30 to 09:10**, so I put the harbour test at 08:30.\n\nPier 4 is free that morning, but the form needs a boat length. What should I enter?\n\nSource: tides.example.org")
FLAT = Script([
    *research("Which flats in Alfama sleep three for five nights under 600?", "Alfama flat three people five nights",
              [("https://stays.example.org/alfama", "Rua do Mirante, two bedrooms, 540 for five nights. Beco Alto, one bedroom and a sofa bed, 410.")],
              "Two fit: Rua do Mirante (540, two bedrooms) and Beco Alto (410, one bedroom and a sofa bed). Source: stays.example.org."),
    call("form_open", {"url": "https://bookings.example.net/mirante"}, "Rua do Mirante. Free on your dates. Fields: name, guests, arrival time.", 1.4),
    taint("form_open", "form_open read https://bookings.example.net/mirante, which is not a trusted site"),
], "Two fit under 600 for five nights:\n\n| Flat | Bedrooms | Five nights |\n|---|---:|---:|\n| Rua do Mirante | 2 | 540 |\n| Beco Alto | 1 and a sofa bed | 410 |\n\n"
   "I'd take **Rua do Mirante**: there are three of you, and it is free on your dates. I haven't booked it.\n\nSource: stays.example.org")
FAILS = Script([
    search("overtopping limit", "Courses/OCEN2104/Breakwater Types.md: …where each one fails first…"),
    call("codex_run", {"task": "Re-plot the overtopping figure"}, "Error: codex exited with status 1: model overloaded", 4.0, ok=False),
    fail("The model stopped responding (overloaded). Nothing was changed; send it again to retry."),
])
LONG = Script([
    think("A full check of the report: read every source note, recompute, then write the summary."),
    say("I'll check the whole report against your notes. This takes a few minutes."),
    search("overtopping design wave", "Courses/OCEN2104/Group Report Outline.md: …the overtopping check…", "Courses/OCEN2104/Hudson Formula.md: …armour unit weight…"),
    read("Courses/OCEN2104/Group Report Outline.md", "# Group Report Outline"),
    read("Courses/OCEN2104/Hudson Formula.md", "# Hudson Formula"),
    call("Bash", {"command": "python check_units.py report.csv", "description": "Check units"}, "34 rows, 0 unit errors", 2.4),
    hold("backstage", {"tasks": [{"app": "Numbers", "goal": "Recalculate the overtopping sheet for 12 sea states"}], "purpose": "Report check"}),
], "Done: 12 of 12 sea states agree with the report.")
QUIET = Script([
    search("notes on this", "Oni/Preferences.md: …short answers, sources by note name…", "Projects/Kelpie/Depth Controller.md: …the integral winds up…"),
    read("Projects/Kelpie/Depth Controller.md", "# Depth Controller\nPID with feed-forward for buoyancy."),
], "Here is what your notes say: the depth controller is a PID with feed-forward for buoyancy, and its integral winds up at the surface. The open task is to clamp it.\n\nSource: `Projects/Kelpie/Depth Controller.md`.")
JOB = Script([
    call("schedule_list", {"days": 2}, "Tue 10:00 Studio crit (DSGN1150)", 0.5), call("list_board_tasks", {}, "ONI-6 [in-progress] (high) 'Essay two: first full draft'", 0.4),
], "Studio crit at 10:00, bring the second hinge [Calendar].\nEssay two is one draft behind plan [Board: ONI-6].")
OUT_OF_ROOM = Script([
    search("open questions", "Projects/Kelpie/Pressure Test Log.md: …a slow weep at gland two…"),
    fail("You've hit your session limit.", "rate_limit"),
])
SIGNED_OUT = Script([fail("Not signed in to Claude: OAuth token has expired. Run `claude auth login` on the Mac.", "login")])

SIGNED_OUT_HALFWAY = Script([search("open questions", "Projects/Kelpie/Pressure Test Log.md: …a slow weep at gland two…"), *SIGNED_OUT.steps])
BACK = Script([Step("back")], "Claude works again. Your next message goes to it.")
BY_CODEX = Script([
    switch("login expired"),
    read("Courses/LING1207/Essay Two Plan.md", "# Essay Two Plan\nArgue that prediction, not memory, explains the garden path data."),
], "Section three makes three claims and none has a source yet. The one about reading times matters most: your note on garden path sentences names a study you can use.\n\n"
   "Source: `Courses/LING1207/Essay Two Plan.md`.", engine="codex")

# Live turns the opening scene starts by name (``demo:<name>`` as the engine prompt).
SCENES = {
    "report": LONG,
    "mix": Script([think("Loudness first, then the chapter marks."), call("Bash", {"command": "python loudness.py ep4.wav", "description": "Measure loudness"}, "-19.2 LUFS, peak -1.4 dB", 1.5),
                   hold("elevenlabs_transcribe", {"path": "ep4.wav"})]),
    "send": APPROVAL,
    "tainted": Script([
        call("read_email", {"message_id": "msg-104"}, "From: bookings@pier.example.net\nSubject: Pier 4\nPlease confirm by replying with your boat length.", 0.8),
        taint("read_email", "read_email returned text written by someone else"),
        ask("schedule_delete", {"event_id": "study:KELPIE:harbour-test"}, "Deleted.", "this session read untrusted content (read_email returned text "
            "written by someone else), so schedule_delete needs your click", taint_only=True),
    ], "Moved the harbour test off the calendar."),
    "job-send": Script([
        call("read_vault_note", {"note": "Long Run Log"}, "[Areas/Ridge 50/Long Run Log.md]\n24 km with 1100 m of climb", 0.5),
        ask("send_email", {"to": ["priya@example.org"], "subject": "This week's training", "body": "41 km and 1,650 m of climb this week.\n\nThe last descent still hurts."},
            "Sent.", "send_email sends something to another person"),
    ], "Sent the summary to Priya."),
}


def drift() -> Script:
    """A slow walk through the Vault, so a busy screenshot always has notes lighting up."""
    steps: list[Step] = [say("Reading everything you have on Kelpie before I write the summary.")]
    kelpie = next(s for s in SPACES if s.id == "Kelpie")
    for title, body in _lines(kelpie.notes) * 3:
        steps.append(read(f"{kelpie.folder}/{title}.md", f"# {title}\n{body}", secs=3.5))
    return Script([*steps, hold("codex_run", {"task": "Draft the Kelpie summary", "directory": "Kelpie"})])


HISTORY: list[tuple[float, str, str, str, Script]] = [  # (days ago + clock time, or minutes ago if negative; channel; Space; text; turn)
    (6 + 0.10, "dashboard", "Kelpie", "Where did we leave the pressure test?", Script([
        search("pressure test", "Projects/Kelpie/Pressure Test Log.md: …held 3 bar for forty minutes, then a slow weep at gland two…"),
        read("Projects/Kelpie/Pressure Test Log.md", "# Pressure Test Log\nHeld 3 bar for forty minutes, then a slow weep at gland two.")],
        "It held 3 bar for 40 minutes, then wept slowly at **gland two**. The new O-ring is in the parts box; the seal isn't replaced yet.\n\nSource: `Projects/Kelpie/Pressure Test Log.md`.")),
    (6 + 0.35, "phone", "none", "Remind me to return the library books", Script([
        call("reminders_create", {"title": "Return two library books", "due": "tomorrow 17:00"}, "Created reminder: Return two library books, tomorrow 17:00", 0.9)],
        "Done, for tomorrow at five.")),
    (6 + 0.52, "cli", "OCEN2104", "convert the flume readings in lab3.csv to metres and give me the reflection coefficient", Script([
        call("Read", {"file_path": "lab3.csv"}, "t_s,gauge1_mm,gauge2_mm\n0.00,12.1,9.8", 0.3),
        call("Edit", {"file_path": "lab3.py", "old_string": "h = row[1]", "new_string": "h = row[1] / 1000  # mm to m"}, "The file lab3.py has been updated.", 0.4),
        call("Bash", {"command": "python lab3.py", "description": "Compute reflection"}, "Kr = 0.31 (theory 0.27)", 1.9)],
        "Converted. The reflection coefficient is **0.31**; theory for a 1:4 slope says about 0.27. The two gauges are 8 cm closer than the handout asks, which could explain it.")),
    (5 + 0.05, "scheduled", "Ridge 50", "⏰ Check tomorrow's rain and tell me whether to move the long run", Script([
        *research("Will it rain tomorrow morning?", "hourly rain forecast tomorrow", [("https://weather.example.org/hourly", "Rain 06:00 to 11:00, 4 mm. Dry from noon.")],
                  "Rain from six to eleven, dry from noon (weather.example.org)."),
        call("notify_me", {"message": "Rain until 11. Move the long run to 13:00?"}, "Notified.", 0.5)],
        "Rain until eleven, dry from noon. I suggested 13:00 on your phone.")),
    (5 + 0.22, "dashboard", "LING1207", "Give me the strongest counter-argument to my essay", Script([
        think("Their claim: prediction explains garden paths. The strongest reply is a memory-load account."),
        search("garden path prediction memory", "Courses/LING1207/Essay Two Plan.md: …prediction, not memory, explains the garden path data…",
               "Courses/LING1207/Garden Path Sentences.md: …the parser commits early…"),
        read("Courses/LING1207/Essay Two Plan.md", "# Essay Two Plan\nArgue that prediction, not memory, explains the garden path data.")],
        "The strongest reply is **memory load**: readers also slow down where nothing is surprising, just because two things must be held at once.\n\nThree ways to answer it:\n\n- Show a case where load is equal and predictability is not.\n- Admit load matters, and claim only the *location* of the slowdown.\n- Use the bilingual data: the same load, a different prediction, a different cost.\n\nI'd use the second. It costs you the least and is hard to attack.")),
    (5 + 0.45, "talk", "Lisbon Trip", "How much are we spending in Lisbon without flights?", Script([
        search("Lisbon budget", "Projects/Lisbon Trip/Lisbon Budget.md: …480 each without flights…")],
        "About four hundred and eighty each, and the flat is the largest part.")),
    (4 + 0.08, "dashboard", "Kelpie", "Text Theo that the harbour test moves to Saturday", Script([
        call("contacts_search", {"query": "Theo"}, "Theo Marsh | +44 7700 900107 | theo@example.org", 0.6),
        ask("send_imessage", {"recipient": "+44 7700 900107", "message": "Harbour test moves to Saturday, 08:30 at Pier 4. Can you still tend the line?"},
            "Sent to Theo Marsh.", "send_imessage sends something to another person")],
        "Sent. I told Theo Saturday, 08:30 at Pier 4, and asked whether he can still tend the line.")),
    (4 + 0.30, "dashboard", "STAT2310", "Simulate the M/M/1 queue and compare it with the formula, with code", RICH),
    (4 + 0.31, "dashboard", "Kelpie", "And what still blocks the test?", Script([
        call("list_board_tasks", {}, "ONI-1 [todo] (high) 'Replace the seal at gland two' #Kelpie\nONI-7 [in-progress] (medium) 'Depth controller anti-windup' #Kelpie", 0.4)],
        "One thing: the seal at gland two (ONI-1). The anti-windup change (ONI-7) can wait, because the test stays below two metres.")),
    (3 + 0.12, "scheduled", "none", "⏰ Remind me to call the letting agent, and list the questions", Script([
        read("Areas/Flat Hunt/Must Haves.md", "# Must Haves\nTwo real bedrooms, a window in the kitchen."),
        call("notify_me", {"message": "Call the letting agent. Ask: bills, notice period, kitchen window, move-in date."}, "Notified.", 0.4)],
        "Sent to your phone: bills, notice period, kitchen window and move-in date.")),
    (3 + 0.28, "dashboard", "Night Radio", "Make a cover for episode 4", Script([
        read("Projects/Night Radio/Episode 4 Script.md", "# Episode 4 Script\nA night ferry, told by the people who never get off."),
        call("codex_image", {"prompt": "Night ferry leaving a harbour, wide poster, grain", "name": "episode-4-cover"}, "Saved image: Night Radio/Oni/media/image/night-ferry.png", 21.0)],
        "Made it: a night ferry leaving the harbour, wide, with grain. It's in the Night Radio media folder.")),
    (3 + 0.40, "phone", "Flat Hunt", "Which flat was the quiet one?", Script([
        search("flat noise quiet", "Areas/Flat Hunt/Rent Comparison.md: …rent, bills, distance and noise…")],
        "The one on Mill Lane. It is nine minutes further out and sixty a month cheaper.")),
    (2 + 0.09, "dashboard", "Internships", "Draft a reply to the port authority with two interview times", Script([
        call("search_emails", {"query": "from:port interview"}, "From: recruiting@port.example.org\nSubject: Interview times\nPlease send two slots for next week.", 1.3),
        taint("search_emails", "search_emails returned text written by someone else"),
        call("google_calendar_freebusy", {"time_min": "Mon", "time_max": "Fri"}, "Free: Tue 14:00-17:00, Thu 09:00-11:30", 0.8),
        ask("send_email", {"to": ["recruiting@port.example.org"], "subject": "Re: Interview times", "body": "Thank you. Tuesday at 14:30 or Thursday at 09:30 would both suit me."},
            "Mohit declined this action.", "send_email sends something to another person", approved=False)],
        "I haven't sent it. The draft offers Tuesday 14:30 or Thursday 09:30; tell me what to change.")),
    (2 + 0.33, "dashboard", "OCEN2104", "Re-plot the overtopping figure", FAILS),
    (2 + 0.34, "dashboard", "OCEN2104", "Try that figure again", Script([
        call("codex_run", {"task": "Re-plot the overtopping figure", "directory": "OCEN2104/Oni", "write": True}, "Wrote overtopping.png. 12 sea states, limit line at 1.0 l/s per metre.", 16.0)],
        "Done this time: `overtopping.png`, 12 sea states with the limit line at 1.0 l/s per metre. All twelve are below it.")),
    (2 + 0.50, "cli", "none", "what's eating disk space in my downloads folder", Script([
        call("Bash", {"command": "du -sh ~/Downloads/* | sort -h | tail -5", "description": "Largest items"}, "1.2G  survey-raw.zip\n2.8G  ep3-takes.wav\n6.1G  harbour-video.mov", 2.2)],
        "Three files make up 10.1 GB:\n\n| File | Size |\n|---|---:|\n| `harbour-video.mov` | 6.1 GB |\n| `ep3-takes.wav` | 2.8 GB |\n| `survey-raw.zip` | 1.2 GB |\n\nEpisode 3 is released, so the takes are the safest to delete. I haven't removed anything.")),
    (1 + 0.06, "talk", "none", "What's on tomorrow?", Script([call("schedule_list", {"days": 2}, "Tue 10:00 Studio crit (DSGN1150)\nTue 14:00 OCEN2104 lab, Room B2", 0.5)],
        "Studio crit at ten, then the coastal lab at two in room B2.")),
    (1 + 0.25, "dashboard", "Kelpie", "What does this error on my screen mean?", Script([
        call("onstage", {"question": "What does this error on my screen mean?"}, "Explained in 2 steps on screen.", 5.2)],
        "The flashing tool can't find the board because the serial port is held by the monitor window. Close the monitor and flash again.")),
    (1 + 0.31, "dashboard", "Kelpie", "Export the parts list as a PDF", Script([
        call("backstage", {"tasks": [{"app": "Numbers", "goal": "Export the Kelpie bill of materials as PDF"}]}, "Backstage run run-demo-0001 finished: 1 of 1 done.", 19.0)],
        "Exported: `Kelpie parts.pdf`, 41 lines, 312 pounds so far.")),
    (1 + 0.40, "dashboard", "Flat Hunt", "Book the Mill Lane viewing for Thursday", Script([
        read("Areas/Flat Hunt/Viewing Notes.md", "# Viewing Notes\nThird floor, morning light, loud road, honest agent."),
        call("form_open", {"url": "https://lettings.example.org/mill-lane"}, "Viewing request. Fields: name, day, time.", 1.4)], state="interrupted")),
    (1 + 0.55, "scheduled", "Sourdough", "⏰ Tell me to feed the starter", Script([call("notify_me", {"message": "Feed the starter: 1:2:2, then the warm shelf."}, "Notified.", 0.4)], "Sent.")),
    (-52, "dashboard", "DSGN1150", "What did people say about the hinge at the last crit?", Script([
        search("crit hinge", "Courses/DSGN1150/Crit Notes.md: …less explaining, more showing…", "Courses/DSGN1150/Paper Prototype Two.md: …tears after about forty openings…"),
        read("Courses/DSGN1150/Paper Prototype Two.md", "# Paper Prototype Two\nThe hinge tears after about forty openings.")],
        "That it is the weak part: it tears after about forty openings. Two people suggested cutting it **across** the grain. Bring a second hinge to show the difference.")),
    (-31, "phone", "Ridge 50", "Log 11 km easy, ankle fine", Script([
        call("vault_writeback", {"fact": "11 km easy, ankle fine", "source": "phone", "note": "Long Run Log"}, "Recorded in Areas/Ridge 50/Long Run Log.md", 0.6)], "Logged.")),
    (-19, "dashboard", "Lisbon Trip", "Find a flat in Alfama for five nights under 600", FLAT),
    (-6, "dashboard", "none", "What are the three things I should do today?", Script([
        think("Deadlines first, then what blocks other people."),
        call("list_board_tasks", {}, "ONI-1 [todo] (high) 'Replace the seal at gland two'\nONI-6 [in-progress] (high) 'Essay two: first full draft'", 0.4),
        call("schedule_list", {"days": 3}, "Tue 10:00 Studio crit (DSGN1150)", 0.4)],
        "1. **Essay two, section three.** It has no sources yet, and it is the only thing with a hard date.\n2. **The seal at gland two.** Theo can't pack the robot until it is done.\n3. **Answer Ines** about the flat. She needs a yes today.\n\nThe rest can wait until tomorrow.")),
]


def _lines(block: str) -> list[tuple[str, str]]:
    return [tuple(line.split(": ", 1)) for line in block.strip().splitlines()]  # type: ignore[misc]


# ---- seeding ---------------------------------------------------------------------------------------------------------

def seed_vault(vault: Path, files_root: Path, now: float, rng: random.Random) -> None:
    """The home notes, about 100 linked notes, Working Logs and the Oni housekeeping notes."""
    today = datetime.fromtimestamp(now, HKT).date()
    every = [t for s in SPACES for t, _ in _lines(s.notes)]

    def put(rel: str, text: str) -> None:
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def body(titles: list[str], i: int, home: str | None) -> str:
        near = {titles[i - 1]} | set(rng.sample(titles, min(2, len(titles))))
        links = sorted(near - {titles[i]}) + ([rng.choice(every)] if rng.random() < 0.3 else [])
        return " ".join(f"[[{t}]]" for t in dict.fromkeys(([home] if home else []) + links) if t != titles[i])

    for s in SPACES:
        notes = _lines(s.notes)
        titles = [t for t, _ in notes]
        front = {"space": s.id, "space_aliases": s.aliases, "space_description": s.description, "space_files": str(files_root / s.id)}
        head = "\n".join(["---", "type: space", *(f"{k}: {json.dumps(v)}" for k, v in front.items()), f"space_status: {s.status}", "---"])
        put(f"{s.folder}/{s.id}.md", f"{head}\n\n# {s.id}\n\n{s.description}\n\n## Notes\n\n" + "\n".join(f"- [[{t}]]" for t in titles) + "\n")
        for i, (title, sentence) in enumerate(notes):
            created = today - timedelta(days=rng.randint(9, 80))
            put(f"{s.folder}/{title}.md", f"---\noni: true\ncreated: {created}\n---\n\n# {title}\n\n{sentence}\n\nSee also: {body(titles, i, s.id)}\n")
        if s.status == "active":
            put(f"{s.folder}/{s.id} — Working Log.md", f"---\noni: true\ntype: working-log\nupdated: {today}\n---\n\n# {s.id} — Working Log\n\n"
                f"Oni's running notes for this Space. Home note: [[{s.id}]].\n\n## Now\n\n- Working on [[{titles[-1]}]]\n- Open: [[{titles[0]}]]\n\n## Log\n\n"
                f"- {today - timedelta(days=1)}: went through {titles[0].lower()} and agreed the next step.\n")
    for folder, block in LOOSE_NOTES.items():
        notes = _lines(block)
        for i, (title, sentence) in enumerate(notes):
            tail = body([t for t, _ in notes], i, None) + " " + " ".join(f"[[{t}]]" for t in rng.sample(every, 2))
            put(f"{folder}/{title}.md", f"# {title}\n\n{sentence}\n\n{tail}\n")
    put("Oni — Trusted Sources.md", "# Oni — Trusted Sources\n\n## Sites\n- tides.example.org\n- weather.example.org\n\n## Email senders\n- *@university.example.edu\n")
    put("Inbox.md", "---\noni: true\n---\n\n# Inbox\n\n- Kofi knows someone with a boat (from chat)\n- Library closes at 20:00 on Fridays\n")
    put("Write-back Log.md", f"---\noni: true\n---\n\n# Write-back Log\n\n- {today}: updated [[Long Run Log]]\n- {today - timedelta(days=2)}: updated [[Application Tracker]]\n")


BIG_FIRST = ("Tidal", "Copper", "Quiet", "Northern", "Paper", "Glass", "Slow", "Winter", "Salt", "Second", "Hollow", "Amber", "Folding", "Distant", "Loose", "Early")
BIG_SECOND = ("harbour", "lens", "ledger", "engine", "garden", "signal", "archive", "bridge", "kiln", "survey", "current", "syllabus", "recipe", "chorus", "relay", "orchard")
BIG_FOLDERS = ("Areas", "Projects", "Library", "Courses", "Archive")


def grow_vault(vault: Path, total: int, rng: random.Random) -> None:
    """Pad the Vault to ``total`` invented notes in about 40 folders, to see how the map copes with a real one. Folder
    sizes are uneven and links mostly stay in the folder, the way people file things."""
    have = sum(1 for _ in vault.rglob("*.md"))
    folders = [f"{BIG_FOLDERS[i % 5]}/{BIG_FIRST[i % 16]} {BIG_SECOND[(i * 5 + i // 16) % 16]}" for i in range(22)]
    weights = [1 / (i + 2) ** 0.6 for i in range(len(folders))]
    names: dict[str, list[str]] = {f: [] for f in folders}
    for i in range(max(0, total - have)):
        folder = rng.choices(folders, weights)[0]
        title = f"{rng.choice(BIG_FIRST)} {rng.choice(BIG_SECOND)} {i + 1}"
        near = rng.sample(names[folder][-40:], min(len(names[folder]), rng.choice((1, 1, 2, 3))))
        far = [rng.choice(rng.choice([n for n in names.values() if n]))] if i > 50 and rng.random() < 0.12 else []
        path = vault / folder / f"{title}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {title}\n\nAn invented note.\n\n" + " ".join(f"[[{t}]]" for t in near + far) + "\n", encoding="utf-8")
        names[folder].append(title)


def seed_calendar(vault: Path, now: float) -> None:
    """A term around ``now`` in the three note shapes the Calendar tab parses, plus a few added events."""
    from oni import calendar_store

    today = datetime.fromtimestamp(now, HKT).date()
    monday = today - timedelta(days=today.weekday())

    def day(d: date, weekday: bool = True) -> str:
        return f"{d:%a} {d.day} {d:%b %Y}" if weekday else f"{d.day} {d:%b %Y}"

    def table(columns: list[str], rows: list[list[str]]) -> str:
        return "\n".join("| " + " | ".join(r) + " |" for r in [columns, ["---"] * len(columns), *rows])

    first, last, off = monday - timedelta(weeks=8), monday + timedelta(weeks=5), monday - timedelta(weeks=3)
    weekly = ["Course code", "Course (calendar title)", "Day", "Time (HKT)", "Room", "First date", "Last date", "Excluded weekly dates"]

    def session(code: str, title: str, weekday: int, hours: str, room: str) -> list[str]:
        gap = timedelta(days=weekday)
        return [code, title, f"{first + gap:%a}", hours, room, day(first + gap), day(last + gap), day(off + gap)]

    folder = vault / "Calendar"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Semester 1 — Class Timetable.md").write_text("# Class Timetable\n\n" + table(weekly, [
        session("OCEN2104", "Coastal Engineering", 0, "09:30–11:20", "Hall 3"), session("STAT2310", "Applied Probability", 0, "13:30–14:20", "R 204"),
        session("DSGN1150", "Design Studio", 1, "10:00–12:50", "Studio 1"), session("LING1207", "Language and Mind", 2, "14:30–16:20", "R 117"),
        session("STAT2310", "Applied Probability", 3, "09:30–11:20", "R 204"), session("OCEN2104", "Coastal Engineering", 4, "11:30–12:20", "Hall 3")]) + "\n")
    (folder / "Semester 1 — Tutorials.md").write_text("# Tutorials\n\n" + table([*weekly, "Kind"], [
        [*session("OCEN2104", "Wave lab", 1, "14:00–15:50", "Room B2"), "tutorial"], [*session("LING1207", "Seminar", 4, "TBC", "—"), "tutorial"]]) + "\n")
    due = [(-9, "STAT2310", "Problem sheet 6", "5%"), (-2, "STAT2310", "Problem sheet 7", "5%"), (0, "DSGN1150", "Studio crit two (bring both hinges)", "10%"),
           (2, "LING1207", "Essay two draft; 1,500 words with sources", "15%"), (4, "STAT2310", "Quiz 2", "10%"), (8, "OCEN2104", "Group report: site data and overtopping check", "25%"),
           (12, "LING1207", "Essay two final", "20%"), (27, "STAT2310", "Final exam", "50%")]
    rows = [[day(today + timedelta(days=d)) + (", 23:59" if "exam" not in t and "Quiz" not in t else ", 14:00"), c, t, w] for d, c, t, w in due]
    rows.append([f"{day(today + timedelta(days=16))} – {day(today + timedelta(days=20))}", "—", "Revision week", ""])
    (folder / "Semester 1 — Deadlines.md").write_text("# Deadlines\n\n" + table(["Date", "Course", "Item", "Weight"], rows)
                                                      + "\n\n## Items with no date in the materials\n\n- DSGN1150: portfolio hand-in\n- OCEN2104: field trip\n")
    calendar_store.add_events([
        {"title": "Harbour test", "date": (today + timedelta(days=(5 - today.weekday()) % 7)).isoformat(), "kind": "study", "course": "Kelpie", "start_time": "08:30", "end_time": "10:00", "location": "Pier 4"},
        {"title": "Essay two, section three", "date": today.isoformat(), "kind": "study", "course": "LING1207", "start_time": "16:00", "end_time": "18:00"},
        {"title": "Long run", "date": (today + timedelta(days=1)).isoformat(), "kind": "study", "course": "", "start_time": "07:00", "end_time": "09:30"},
    ])


def clock(now: float, when: float) -> float:
    """``HISTORY``'s time column: negative is minutes ago; ``3.25`` is three days ago, a quarter into the 08:00-22:00 day."""
    if when < 0:
        return now + when * MINUTE
    midnight = datetime.fromtimestamp(now, HKT).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return midnight - int(when) * DAY + (8 + 14 * (when % 1)) * HOUR


def events_of(script: Script, ids: Iterator[str]) -> Iterator[tuple[float, str, dict[str, Any]]]:
    """A script as engine events, each with the seconds that pass before it (used for history; the engine does the same live)."""
    for step in script.steps:
        d = step.data
        if step.kind == "think":
            yield step.secs, "thinking", {"text": d["text"], "agent": None}
        elif step.kind == "say":
            yield step.secs, "text", {"text": d["text"], "agent": None}
        elif step.kind == "taint":
            yield step.secs, "taint", d
        elif step.kind == "fail":
            yield step.secs, "error", d
        elif step.kind == "switch":
            yield step.secs, "engine_switch", d
        elif step.kind == "spawn":
            yield 0.3, "tool_use", {"id": d["id"], "name": "Agent", "input": d["input"], "agent": None}
        elif step.kind == "spawned":
            yield step.secs, "tool_result", {"id": d["id"], "ok": True, "preview": str([{"type": "text", "text": d["output"]}])}
        elif step.kind in ("call", "ask"):
            cid = d.get("id") or next(ids)
            name = full(d["name"])
            yield 0.3, "tool_use", {"id": cid, "name": name, "input": d["input"], "agent": d.get("parent")}
            ok = d.get("ok", True)
            if step.kind == "ask":
                gate = "gate-" + cid[-8:]
                yield 0.2, "approval_request", {"id": gate, "tool": name, "input": d["input"], "reason": d["reason"], "voice_approvable": False, "taint_only": d["taint_only"]}
                yield step.secs, "approval_resolved", {"id": gate, "approved": d["approved"]}
                ok = d["approved"]
            yield step.secs, "tool_result", {"id": cid, "ok": ok, "preview": wire(d["name"], d["output"])}


def call_ids(rng: random.Random) -> Iterator[str]:
    while True:
        yield f"toolu_01{rng.getrandbits(80):020x}"


def seed_stream(threads: Any, trace: Any, now: float, rng: random.Random, history: list[tuple[float, str, str, str, Script]]) -> None:
    """The Stream's past: messages, replies and full traces, written in time order through the real stores."""
    from oni.events import Event
    from oni.stream import cut_off_reply

    ids = call_ids(rng)
    for when, channel, space, text, script in sorted(history, key=lambda h: clock(now, h[0])):
        ts = clock(now, when)
        with at(ts, rng):
            session = threads.session_for(space)
            turn = trace.new_turn_id()
            mid = threads.append(session.id, "user", text, channel=channel, turn_id=turn)
            trace.record_prompt(turn, session.id, text)
        trace.record(turn, session.id, Event("turn_started", {"thread_id": session.id, "engine": "claude", "model": "sonnet"}, ts))
        failed = False
        for gap, kind, data in events_of(script, ids):
            ts += gap
            trace.record(turn, session.id, Event(kind, data, ts))
            failed = failed or kind == "error"
            if kind == "taint" and clock(now, when) > now - DAY:  # old sessions rolled over since; today's stay tainted
                threads.add_taint(session.id, data["reason"])
        ts += 1.4
        cut = script.state == "interrupted"
        reply = cut_off_reply(True, [full(s.data["name"]) for s in script.steps if s.kind == "call"]) if cut else script.reply
        with at(ts, rng):
            threads.finish_message(mid, "failed" if failed else script.state)
            if reply and not failed:
                threads.append(session.id, "assistant", reply, engine=script.engine, channel=channel, turn_id=turn, reply_to=mid)
            threads.set_session(session.id, "claude", f"demo-{session.id}")
            threads.set_context_tokens(session.id, 31_000 + rng.randint(500, 9_000))
        if cut:
            continue  # the server went away, so the trace just stops
        trace.record(turn, session.id, Event("result", {"text": script.reply, "session_id": "demo", "is_error": failed, "cost_usd": 0.0, "turns": 1}, ts))


def picture(style: str, seed: int, width: int = 640, height: int = 400) -> bytes:
    """A small PNG drawn with numpy (the repo has no imaging library, and generated art would need a provider)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width] / height
    if style == "contour":
        field_ = sum(np.sin(x * a + b) * np.cos(y * c + b) for a, b, c in rng.uniform(1.5, 6, (4, 3)))
        lines = (np.abs((field_ * 5) % 1 - 0.5) < 0.06)[..., None]
        base = np.array([18, 42, 74]) + (field_[..., None] * 9)
        rgb = np.where(lines, np.array([232, 220, 190]), base)
    elif style == "dusk":
        ridge = 0.62 + 0.10 * np.sin(x * 4 + rng.uniform(0, 6)) + 0.03 * np.sin(x * 17)
        sky = np.array([38, 34, 66]) * (1 - y[..., None]) + np.array([236, 148, 92]) * y[..., None]
        sun = np.exp(-(((x - 1.05) ** 2 + (y - 0.52) ** 2) * 60))[..., None] * np.array([120, 90, 40])
        rgb = np.where((y > ridge)[..., None], np.array([22, 24, 40]), sky + sun)
    elif style == "waves":
        a, b = np.hypot(x - 0.4, y - 0.5), np.hypot(x - 1.2, y - 0.5)
        mix = ((np.sin(a * 60) + np.sin(b * 60)) / 4 + 0.5)[..., None]
        rgb = np.array([244, 238, 226]) * mix + np.array([30, 92, 120]) * (1 - mix)
    else:
        grid = ((x * 20 % 1 < 0.05) | (y * 20 % 1 < 0.05))[..., None]
        shape = (np.abs(x - 0.8) + np.abs(y - 0.5) * (1 + 0.3 * np.sin(x * 9)) < 0.34)[..., None]
        rgb = np.where(shape, np.array([214, 96, 70]), np.where(grid, np.array([176, 196, 206]), np.array([238, 242, 240])))
    pixels = np.clip(rgb + rng.normal(0, 3, (height, width, 1)), 0, 255).astype(np.uint8)
    raw = b"".join(b"\0" + row.tobytes() for row in pixels)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + tag + data + zlib.crc32(tag + data).to_bytes(4, "big")

    header = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def tone(seconds: float = 6.0, rate: int = 16_000) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    signal = 0.25 * (np.sin(2 * math.pi * 82 * t) + np.sin(2 * math.pi * 83.5 * t)) * np.minimum(1, np.minimum(t, seconds - t) * 2)
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((signal * 32767).astype("<i2").tobytes())
    return out.getvalue()


def seed_media(media_dir: Path, files_root: Path, now: float, rng: random.Random) -> None:
    from oni.media import SPACE_MEDIA, MediaLibrary

    library = MediaLibrary(media_dir)
    for i, (days, kind, style, label, engine, cost, space) in enumerate(MEDIA):
        ts = now - days * DAY - (i + 1) * 40 * MINUTE
        token = SPACE_MEDIA.set((space, files_root / space / "Oni" / "media") if space else None)
        try:
            with at(ts, rng):
                data = picture(style, i) if kind == "image" else tone()
                item = library.save_bytes(kind, label, "png" if kind == "image" else "wav", data, prompt=label, engine=engine, cost_usd=cost)
        finally:
            SPACE_MEDIA.reset(token)
        for path in (item.path, item.path.with_name(item.path.name + ".json")):  # the Media tab sorts by file time
            os.utime(path, (ts, ts))


def seed_stage(runs: Path, now: float) -> None:
    """One Backstage run and one Onstage answer, matching the two turns in ``HISTORY`` that mention them."""
    iso = lambda ts: datetime.fromtimestamp(ts, ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
    start = clock(now, 1.31)
    task = {"id": "t1", "agent": "jev", "app": "Numbers", "goal": "Export the Kelpie bill of materials as PDF", "status": "planned"}
    done = {**task, "status": "done", "answer": "Exported Kelpie parts.pdf", "seconds": 16.2, "steps": 3, "cost": {"decisionsUsd": 0.004, "helperUsd": 0.001}, "llmCalls": []}
    acts = [("press", "File"), ("press", "Export To, PDF"), ("press", "Save")]
    lines = [{"type": "run_start", "runId": "run-demo-0001", "t": iso(start), "command": task["goal"], "brain": "fast", "source": "api", "tasks": [task]},
             *({"type": "step", "runId": "run-demo-0001", "t": iso(start + 5 * i), "taskId": "t1", "agent": "jev", "step": i, "acted": f'{verb} "{what}"',
                "items": [{"i": 0, "text": what, "role": "button"}], "decision": {"kind": verb, "item": 0, "kindConf": 0.97, "ms": 310},
                "results": [{"ok": True, "channel": "ax", "ms": 42}], "ms": {"observe": 180, "decide": 310, "act": 42}} for i, (verb, what) in enumerate(acts, 1)),
             {"type": "task_end", "runId": "run-demo-0001", "t": iso(start + 16), "task": done},
             {"type": "run_end", "runId": "run-demo-0001", "t": iso(start + 17), "tasks": [done], "totals": {
                 "tasks": 1, "done": 1, "failed": 0, "seconds": 16.2, "decisionsUsd": 0.004, "helperUsd": 0.001, "decisions": 3, "actions": 3, "medianDecideMs": 310}}]
    (runs / "run-demo-0001").mkdir(parents=True, exist_ok=True)
    (runs / "run-demo-0001" / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (runs / "explain-journal.jsonl").write_text(json.dumps({
        "t": iso(clock(now, 1.25) + 3), "question": "What does this error on my screen mean?", "app": "Terminal", "window": "flash.sh", "model": "sonnet",
        "steps": [{"say": "This line says the serial port is busy.", "shapes": 1}, {"say": "The monitor window is holding it. Close it and flash again.", "shapes": 2}],
        "usd": 0.0, "ms": 4100, "captureMs": 220, "controls": 38}) + "\n")


def seed_jobs(settings: Any, now: float, rng: random.Random, scenario: str) -> None:
    """Automations with runs, brief and alert history, scheduled tasks and the RunPod ledger."""
    from oni.alerts import AlertService
    from oni.automations import AutomationStore
    from oni.jobs import JobResult
    from oni.scheduled_tasks import TaskStore
    from oni.spend import Ledger

    store = AutomationStore()
    for i, (name, goal, hour, approved, enabled, runs) in enumerate(AUTOMATIONS):
        with at(now - (30 - i) * DAY, rng):
            automation = store.create(name, goal, hour, approved)
        store.set_enabled(automation.id, enabled)
        for days, status, summary, calls in runs:
            ts = clock(now, days) + 11.05 * HOUR
            result = JobResult(status, text=summary if status == "done" else "", error=None if status == "done" else summary, thread_id=f"job-{i}-{days}", tool_calls=calls)
            with at(ts, rng):
                store.record(automation.id, result, datetime.fromtimestamp(ts, HKT))

    from oni.brief import SCHEMA as BRIEF_SCHEMA
    from oni.db import connect

    brief = connect(settings.db_path("brief.sqlite"))
    brief.executescript(BRIEF_SCHEMA)
    brief.execute("UPDATE brief_settings SET enabled=1, hour=8 WHERE id=1")
    entries = list(BRIEFS)
    if scenario == "error":
        entries = [*BRIEFS[:3], *((d, "", False, "failed: OAuth token has expired") for d in (1, 0))]
    for days, text, delivered, note in entries:
        ts = min(clock(now, days) + 4 * MINUTE, now - 5 * MINUTE)
        brief.execute("INSERT INTO brief_history(created_at, day, text, sig, delivered, note) VALUES (?,?,?,?,?,?)",
                      (ts, datetime.fromtimestamp(ts, HKT).date().isoformat(), text, hashlib.sha1(text.encode()).hexdigest(), int(delivered), note))

    alerts = AlertService()
    alerts.update(enabled=True)
    for hours, text, delivered, note in ALERTS:
        alerts._db.execute("INSERT INTO alert_history(created_at, text, delivered, note) VALUES (?,?,?,?)", (now - hours * HOUR, text, int(delivered), note))

    tasks = TaskStore()
    for days, prompt, repeat, space, status, last, note in (
            (-0.4, "Text me the slack water times", "daily", "Kelpie", "pending", "done", ""),
            (-0.6, "Check for new replies from the port authority", "weekdays", "Internships", "pending", "failed", "the inbox did not answer"),
            (-2.2, "Remind me to print the formula sheet", "", "STAT2310", "pending", None, ""),
            (3.1, "Remind me to call the letting agent, and list the questions", "", None, "done", "done", ""),
            (2.6, "Send me the packing list", "", "Lisbon Trip", "missed", "missed", "34 min late: Oni was not running"),
            (1.8, "Post the episode 4 teaser", "", "Night Radio", "cancelled", "cancelled", "Mohit stopped it")):
        when = now - days * DAY
        with at(when - 2 * DAY, rng):
            task = tasks.add(prompt, datetime.fromtimestamp(when, HKT), repeat, space, now=when - 2 * DAY)
        ran = None if last is None else when if status != "pending" else when - DAY
        tasks._db.execute("UPDATE scheduled_tasks SET status=?, last_status=?, note=?, last_run=? WHERE id=?", (status, last, note, ran, task.id))

    ledger = Ledger(settings.db_path("spend.sqlite"))
    for job, usd, note in (("demo-1", 1.86, "voice clone fine-tune"), ("demo-2", 0.92, "cover art batch"), ("demo-3", 3.41, "seabed upscale")):
        with at(now, rng):
            ledger.reserve("runpod", job, usd, 20.0, note)
        ledger.settle(job, usd)


def demo_use(rng: random.Random, model: str = "claude-sonnet-demo", size: float = 1.0) -> dict[str, Any]:
    """What one turn used, for the Cost tab: mostly cached input, like a real session."""
    from oni.token_log import FIELDS, rough_weight

    use: dict[str, Any] = {"fresh": rng.randint(3, 40), "cache_read": int(rng.uniform(20_000, 70_000) * size),
                           "cache_write": int(rng.uniform(800, 9_000) * size), "output": int(rng.uniform(150, 1_400) * size)}
    use["weight"] = rough_weight(use) * (0.1 if "haiku" in model else 1.0)
    return {"models": {model: {f: use[f] for f in FIELDS}}}


def seed_tokens(settings: Any, now: float) -> None:
    """A week of what used the limits: the seeded conversations, and the work done without Mohit."""
    from oni.token_log import TokenLog

    rng, at_ = random.Random(41), [now]
    store = TokenLog(settings.db_path("tokens.sqlite"), clock=lambda: at_[0])
    kinds = {"dashboard": "chat", "cli": "terminal"}
    for when, channel, space, _, script in HISTORY:
        at_[0] = clock(now, when)
        store.add(kinds.get(channel, channel), "claude", demo_use(rng, size=1 + len(script.steps) / 6), None, space)
    for day in range(7):
        at_[0] = clock(now, day)
        store.add("brief", "claude", demo_use(rng, "claude-haiku-demo"))
        for kind, runs in (("sweep", 9), ("working_log", 2), ("filing", 3), ("automation", 1)):
            for _ in range(runs):
                store.add(kind, "claude", demo_use(rng, "claude-haiku-demo", 0.4))


def seed(settings: Any, threads: Any, trace: Any, now: float, scenario: str) -> None:
    """Fill every store for ``scenario``. A new store gets one more function here."""
    rng = random.Random(20)
    settings.vault_dir.mkdir(parents=True, exist_ok=True)
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    if scenario == "empty":
        return
    from oni import diary_store
    from oni.board import Board
    from oni.router import SpaceRouter
    from oni.spaces import SpaceRegistry

    files_root = settings.vault_dir.parent / "Spaces"
    seed_vault(settings.vault_dir, files_root, now, rng)
    seed_calendar(settings.vault_dir, now)
    today = datetime.fromtimestamp(now, HKT).date()
    for i, text in enumerate(DIARY):
        with at(now - i * DAY, rng):
            diary_store.write_diary_entry(text, today - timedelta(days=i))
    board = Board(settings.db_path("board.sqlite"))
    for i, (column, priority, title, description, space) in enumerate(BOARD):
        with at(now - (len(BOARD) - i) * 7 * HOUR, rng):
            board.create(title, column, priority, description, space)
    seed_media(settings.media_dir, files_root, now, rng)
    seed_stage(Path(os.environ["STAGE_RUNS_DIR"]), now)
    seed_jobs(settings, now, rng, scenario)
    seed_tokens(settings, now)
    old = [(41.2, "dashboard", "Sourdough", "Why did the last loaf come out flat?", Script([], "The kitchen was at 17 degrees, so the dough was under-proofed. Give it three more hours."))]
    unsourced = {"error": SIGNED_OUT, "codex": BY_CODEX, "neither": BY_CODEX}.get(scenario)
    late = [(-3, "dashboard", "LING1207", "Check section three for missing sources", unsourced)] if unsourced else []
    quiet = [h for h in HISTORY if h[2] != "Sourdough"]  # so Sourdough is a stale Space and gets the archive offer
    seed_stream(threads, trace, now, rng, old + quiet + late)
    router = SpaceRouter(SpaceRegistry(settings.vault_dir), threads, settings.db_path("router.sqlite"))
    for space, text in (("Kelpie", "is the o-ring here yet"), ("LING1207", "make my argument sharper"), ("Ridge 50", "log a run")):
        with at(now - 3 * DAY, rng):
            router.learn(text, space, "correction")


# ---- the fakes ---------------------------------------------------------------------------------------------------------

class DemoEngine:
    """Plays scripts where Claude or Codex would run: same events, same transcript writes, real approvals and Stop."""

    def __init__(self, threads: Any, approvals: Any, usage: Any, settings: Any, speed: float = 1.0, signed_out: bool = False, name: str = "claude") -> None:
        self.name = name
        self.threads, self.approvals, self.usage, self.settings = threads, approvals, usage, settings
        self.speed, self.signed_out = max(speed, 0.01), signed_out
        self._ids = call_ids(random.Random(99))
        self._random = random.Random(41)
        self._playing: dict[str, asyncio.Task] = {}

    def pick(self, request: Any) -> Script:
        if self.name == "codex" and not self.usage.codex.ready:
            return Script([fail("Codex is at its usage limit.", "rate_limit")])
        if self.signed_out:
            return SIGNED_OUT
        prompt = request.prompt.lower()
        if prompt.startswith("demo:"):
            name = prompt.removeprefix("demo:")
            return drift() if name == "drift" else SCENES[name]
        if request.background:
            return JOB
        breaks = {"use up the limit": OUT_OF_ROOM, "sign claude out": SIGNED_OUT_HALFWAY} if self.name == "claude" else {"bring claude back": BACK}
        for words, script in (*(((phrase,), script) for phrase, script in breaks.items()), (("fail", "error"), FAILS), (("text ", "send", "email", "message "), APPROVAL), (("look up", "search the web", "news", "weather"), WEB),
                              (("code", "table", "simulate"), RICH), (("long", "whole report"), LONG)):
            if any(w in prompt for w in words):
                return script
        return QUIET

    async def run_turn(self, request: Any) -> AsyncIterator[Any]:
        from oni.engine.base import record_user, take_carryover
        from oni.events import Event

        thread = self.threads.get(request.thread_id)
        if thread is None:
            yield Event("error", {"message": f"unknown thread {request.thread_id}", "kind": "client"})
            return
        take_carryover(self.threads, thread, request)
        record_user(self.threads, thread.id, request)
        yield Event("turn_started", {"thread_id": thread.id, "engine": self.name, "model": request.model or "sonnet"})
        queue: asyncio.Queue[Any] = asyncio.Queue()
        task = self._playing[thread.id] = asyncio.create_task(self._play(request, self.pick(request), queue.put))
        task.add_done_callback(lambda _: queue.put_nowait(None))
        try:
            while (event := await queue.get()) is not None:
                yield event
            if task.cancelled():
                yield Event("error", {"message": "Stopped.", "kind": "cancelled"})
        finally:
            task.cancel()
            self.approvals.deny_all(thread.id)
            if self._playing.get(thread.id) is task:
                del self._playing[thread.id]

    async def _play(self, request: Any, script: Script, emit: Any) -> None:
        from oni.activity import vault_touch
        from oni.events import Event

        async def wait(seconds: float) -> None:
            await asyncio.sleep(seconds / self.speed)

        async def doing(what: str, tool: str | None = None) -> None:
            if self.name == "claude":  # Codex says nothing before a step is there
                await emit(Event("doing", {"what": what, "tool": tool}))

        reply = script.reply
        for step in script.steps:
            d = step.data
            if step.kind == "back":
                self._claude_is(working=True)
                continue
            if step.kind != "taint" and not d.get("parent"):  # a helper's own steps are not announced
                await doing("thinking")
                await wait(0.3)
                if step.kind in ("call", "spawn", "ask", "hold"):
                    await doing("tool", full(d.get("name", "Agent")))
            if step.kind not in ("ask", "hold"):
                for gap, kind, data in events_of(Script([step]), self._ids):
                    await wait(gap)
                    if kind == "error":
                        data = {**data, "resets_at": self._blocked(data["kind"], data["message"])}
                    if kind == "taint":
                        self.threads.add_taint(request.thread_id, data["reason"])
                    await emit(Event(kind, data))
                if step.kind == "fail":
                    return
                if step.kind == "call" and d["ok"] and (touch := vault_touch(full(d["name"]), d["input"], d["output"], self.settings.vault_dir)):
                    await emit(Event("vault_touch", {**touch, "agent": d["parent"]}))
                continue
            cid, name = next(self._ids), full(d["name"])
            await wait(0.3)
            await emit(Event("tool_use", {"id": cid, "name": name, "input": d["input"], "agent": None}))
            if step.kind == "hold":
                await asyncio.Event().wait()  # until Stop
            approved = bool(await self.approvals.request(request.thread_id, name, d["input"], d["reason"], emit, taint_only=d["taint_only"]))
            await wait(0.6)
            await emit(Event("tool_result", {"id": cid, "ok": approved, "preview": wire(d["name"], d["output"] if approved else "Mohit declined this action.")}))
            if not approved:
                reply = script.declined
                break
        await doing("thinking")
        await wait(0.8)
        for bit in re.findall(r"\S+\s*|\s+", reply):  # word by word, at about the pace a model writes
            await wait(0.03)
            await emit(Event("text_delta", {"text": bit, "agent": None}))
        await emit(Event("text", {"text": reply, "agent": None}))
        self.threads.append(request.thread_id, "assistant", reply, engine=self.name, channel=request.channel, turn_id=request.turn_id, reply_to=request.user_message_id)
        self.threads.set_session(request.thread_id, self.name, f"demo-{request.thread_id}")
        self.threads.set_context_tokens(request.thread_id, 34_000)
        await emit(Event("result", {"text": reply, "session_id": None, "is_error": False, "cost_usd": 0.0, "turns": 1, "tokens": demo_use(self._random)}))

    def _blocked(self, kind: str, message: str) -> int | None:
        """Record a failure where the engine it stands for would. Returns when its limit resets."""
        if self.name == "codex":
            return self.usage.codex.resets_at()
        if kind == "rate_limit":
            self._claude_is(working=False)
            return self.usage.snapshot.resets_at
        if self.usage.outage:
            self.usage.outage.failed(kind, message)
        return None

    def _claude_is(self, working: bool) -> None:
        self.usage.update(claude_usage(0.34 if working else 1.0, 0.52, "allowed" if working else "rejected"))
        if working and self.usage.outage:
            self.usage.outage.succeeded()

    async def warm(self, request: Any) -> bool:
        return self.name == "claude" and request.thread_id not in self._playing

    def untaint(self, thread_id: str) -> int:
        self.threads.clear_taint(thread_id)
        return self.approvals.release_taint(thread_id)

    async def stop(self, thread_id: str) -> bool:
        self.approvals.deny_all(thread_id)
        task = self._playing.get(thread_id)
        return bool(task and task.cancel())


def claude_usage(five: float, seven: float, status: str = "allowed", now: float | None = None) -> dict[str, Any]:
    """A rate-limit record as Claude sends it."""
    return {"status": status, "resetsAt": int((now or time.time()) + 2 * HOUR), "unifiedWindows": {"five_hour": {"utilization": five}, "seven_day": {"utilization": seven}}}


def demo_limits(scenario: str) -> type:
    """A stand-in for :class:`oni.limits.Limits`: the Cost tab's shapes with invented numbers, no HTTP, no Codex logs."""
    from oni import limits

    class DemoLimits:
        def __init__(self, usage: Any, ledger: Any, cap_usd: float, *_: Any, **__: Any) -> None:
            self.usage, self.ledger, self.cap = usage, ledger, cap_usd

        async def read(self, fresh: bool = False) -> dict[str, Any]:
            now = time.time()
            pod = {"month": limits.current_month(), "spent": round(self.ledger.month_total("runpod"), 4), "cap": self.cap}
            out: dict[str, Any] = {"claude": limits.claude(self.usage.snapshot), "read_at": now}
            if scenario in ("empty", "error"):
                refused = scenario == "error"
                return {**out, "codex": {"error": "Codex hasn't recorded its limits yet: they appear after its first turn."},
                        "elevenlabs": {"error": "ElevenLabs refused the balance check (503)." if refused else "ELEVENLABS_API_KEY is not set in Oni's .env."},
                        "runpod": {**pod, "account_error": "RunPod refused the balance check (503)." if refused else "RUNPOD_API_KEY is not set in Oni's .env."}}
            return {**out, "codex": {"five_hour": {"used": 1.0 if scenario == "neither" else 0.12, "window_minutes": 300, "resets_at": now + 2.4 * HOUR}, "weekly": {"used": 0.74, "window_minutes": 10080, "resets_at": now + 3.1 * DAY},
                                     "credits": None, "seen_at": now - 5 * HOUR, "plan": "plus"},
                    "elevenlabs": {"used": 18_420, "limit": 40_000, "left": 21_580, "tier": "starter", "resets_at": now + 11 * DAY, "floor": 3000},
                    "runpod": {**pod, "balance": 13.27, "spend_per_hour": 0.0}}

    return DemoLimits


class DemoNotifier:
    """Says a phone message was sent and sends nothing."""

    configured = True

    def __init__(self, *_: Any, **__: Any) -> None:
        self.sent: list[str] = []

    def notify(self, text: str) -> str:
        self.sent.append(text)
        return "Notified Mohit."


async def _quick(*_: Any, prompt: str = "", **__: Any) -> AsyncIterator[Any]:
    """Stands in for the SDK's ``query`` under ``oni.quick``: the router, Working Log and probes get an empty answer. Only a
    message about a choir gets one, the offer to make a Space."""
    if "choir" in prompt.lower():
        from claude_agent_sdk import ResultMessage

        offer = {"new_space": {"name": "Harbour Choir", "description": "Rehearsals, scores and concerts of the harbour choir."}}
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="demo", result=json.dumps(offer))


# ---- putting it together -----------------------------------------------------------------------------------------------

def build_demo(scenario: str = "normal", speed: float = 1.0, now: float | None = None, notes: int = 0) -> Any:
    """Seed the configured (temporary) folders and return Oni's real app wired to the fakes."""
    from oni import server
    from oni.approvals import ApprovalBroker
    from oni.config import get_settings
    from oni.engine.failover import FailoverEngine
    from oni.threads import ThreadStore
    from oni.trace_store import TraceStore
    from oni.usage import UsageTracker

    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(SCENARIOS)}")
    settings, now = get_settings(), now or time.time()
    threads, trace, usage, approvals = ThreadStore(), TraceStore(), UsageTracker(), ApprovalBroker(timeout_s=DAY)
    seed(settings, threads, trace, now, scenario)
    if notes:
        grow_vault(settings.vault_dir, notes, random.Random(2000))
    if scenario != "empty":
        five, seven = {"busy": (0.78, 0.61), "error": (0.02, 0.44), "limit": (1.0, 0.71)}.get(scenario, (0.34, 0.52))
        status = {"busy": "allowed_warning", "limit": "rejected"}.get(scenario, "allowed")
        usage.update(claude_usage(five, seven, status, max(now, time.time()) if scenario == "limit" else now))
    engine: Any = DemoEngine(threads, approvals, usage, settings, speed, signed_out=scenario == "error")
    if scenario != "error":  # Oni's own failover, between two scripted engines
        engine = FailoverEngine(engine, DemoEngine(threads, approvals, usage, settings, speed, name="codex"), usage)
    if scenario == "neither":
        usage.codex.update({"primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": int(time.time() + 1.5 * HOUR)}})
    with mock.patch("oni.dashboard_routes.Limits", demo_limits(scenario)):
        app = server.create_app(engine=engine, threads=threads, approvals=approvals, usage=usage, settings=settings, schedule_jobs=False, trace=trace, notifier=DemoNotifier())
    if scenario in ("error", "codex", "neither"):
        usage.outage.failed("login", SIGNED_OUT.steps[0].data["message"])
    app.state.demo = scenario
    return app


async def open_scene(app: Any, scenario: str) -> None:
    """Start the live turns a scenario opens with (the app must be running)."""
    from oni.engine.base import TurnRequest

    stream, threads, turns = app.state.stream, app.state.threads, app.state.turns
    if scenario == "busy":
        for space, text, scene in (("OCEN2104", "Check the whole report against my notes", "report"), ("Kelpie", "Summarise everything we know about Kelpie", "drift"),
                                   ("Night Radio", "Master episode 4 and mark the chapters", "mix"), ("Kelpie", "Then turn it into a one-page handout", "drift"),
                                   ("OCEN2104", "And list what Kofi still has to check", "report")):
            await stream.submit(text, pinned=space, prompt=f"demo:{scene}")
    elif scenario == "approval":
        await stream.submit("Tell Ines yes to the Alfama flat", pinned="Lisbon Trip", prompt="demo:send")
        await stream.submit("Clear Saturday, the pier wrote back", pinned="Kelpie", prompt="demo:tainted")
        job = threads.create("Automation: Sunday training summary", kind="automation")
        turns.start(TurnRequest(job.id, "demo:job-send", background=True))


class Offline:
    """Serves the dashboard's files and answers every API call with 503: the page is open, the backend is gone."""

    def __init__(self, app: Any, dashboard: Path) -> None:
        self.app, self.dashboard = app, dashboard

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "/").lstrip("/") or "index.html"
        if scope["type"] == "http" and not (self.dashboard / path).is_file():
            await send({"type": "http.response.start", "status": 503, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail": "demo: the backend is offline"}'})
            return
        await self.app(scope, receive, send)


async def serve(scenario: str, port: int, speed: float, now: float | None, notes: int = 0) -> None:
    import uvicorn

    from oni.config import get_settings

    app = build_demo(scenario, speed, now, notes)
    dashboard = get_settings().dashboard_dir
    outer = Offline(app, dashboard) if scenario == "offline" else app
    api = uvicorn.Server(uvicorn.Config(outer, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=1))
    serving = asyncio.create_task(api.serve())
    while not api.started and not serving.done():
        await asyncio.sleep(0.02)
    if api.started:
        await open_scene(app, scenario)
        page = "" if (dashboard / "index.html").exists() else "  (no built dashboard found: npm run build:served, or --dashboard)"
        print(f"demo stack up: http://127.0.0.1:{port}  scenario {scenario}  state {get_settings().data_dir.parent}{page}", flush=True)
    await serving


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8890)
    p.add_argument("--speed", type=float, default=1.0, help="how fast live turns play (4 = four times faster)")
    p.add_argument("--scenario", choices=SCENARIOS, default="normal")
    p.add_argument("--dashboard", type=Path, help="a built dashboard to serve (default: $ONI_DASHBOARD_DIR, then dashboard/dist)")
    p.add_argument("--now", type=datetime.fromisoformat, help="seed as if it were this Hong Kong time, e.g. 2026-11-17T15:20 (default: now)")
    p.add_argument("--notes", type=int, default=0, help="pad the Vault to this many invented notes, e.g. 2000, to try the map at scale")
    a = p.parse_args()
    if a.port in (8765, 8770) or a.port + 1 in (8765, 8770):
        raise SystemExit("8765 and 8770 belong to the real Oni; pick another port")
    root = Path(tempfile.mkdtemp(prefix="oni-demo-")).resolve()
    try:
        configure(root, a.port, a.dashboard)
        with mock.patch("dotenv.load_dotenv", lambda *_, **__: False):  # the real .env never reaches this process
            import oni.config
        import oni.quick
        import oni.tools.mac_tools

        oni.quick.query = _quick
        oni.tools.mac_tools.calendar_list_events = lambda *_, **__: "No events."  # "Check now" would ask the Calendar app
        seal_process()
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(serve(a.scenario, a.port, a.speed, a.now.replace(tzinfo=HKT).timestamp() if a.now else None, a.notes))
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
