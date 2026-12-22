"""The invented world: a student, five courses and projects, a few friends."""

from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo

HKT = ZoneInfo("Asia/Hong_Kong")
MINUTE, HOUR, DAY = 60.0, 3600.0, 86400.0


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


def pairs(block: str) -> list[tuple[str, str]]:
    return [tuple(line.split(": ", 1)) for line in block.strip().splitlines()]  # type: ignore[misc]
