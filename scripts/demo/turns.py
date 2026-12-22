"""What was said: the days of history, and the scenes that play live."""

from __future__ import annotations

from demo.steps import (
    Script,
    Step,
    ask,
    call,
    fail,
    hold,
    read,
    research,
    say,
    search,
    switch,
    taint,
    think,
)
from demo.world import SPACES, pairs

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

TEXT = Script([
    call("send_imessage", {"recipient": "+44 7700 900118", "message": "Yes to the flat."}, "Sent."),
], "Sent the text.")

APPROVAL = Script([
    think("They want Ines told. Find the plan first, then draft it; the send will ask."),
    search("Lisbon last morning plan", "Projects/Lisbon Trip/Lisbon Itinerary.md: …a slow last morning…"),
    call("contacts_search", {"query": "Ines"}, "Ines Duarte|mobile:+44 7700 900118", 0.6),
    ask("send_email", {"to": ["ines@example.org"], "subject": "Alfama", "body": "Yes to the Alfama flat. Can you book it today? I'll send my half tonight."},
        "Sent to Ines Duarte.", "Sending email needs your approval"),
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
        ask("send_email", {"to": ["bookings@pier.example.net"], "subject": "Pier 4", "body": "Please release the booking."},
            "Sent.", "Outside text suspended standing email permission", taint_only=True),
    ], "Asked the pier to release the booking."),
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
    for title, body in pairs(kelpie.notes) * 3:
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
        call("contacts_search", {"query": "Theo"}, "Theo Marsh|mobile:+44 7700 900107", 0.6),
        call("send_imessage", {"recipient": "+44 7700 900107", "message": "Harbour test moves to Saturday, 08:30 at Pier 4. Can you still tend the line?"},
            "Sent to Theo Marsh.")],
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
