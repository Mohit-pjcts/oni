# The City: plan for Oni's main screen

Draft of 24 December 2026, agreed with Mohit question by question. Not started. Replaces the "night city" prompt.

The main screen's relief map (the Atlas) becomes a 3D harbour city. Your notes are its buildings, and you watch Oni travel
through them while it works. It is judged on **performance and visibility** first. Nothing childish, no icons in the city.

## What must survive

Every step Oni takes shows in two places, the city and the reply, with the same number in both. A line runs from the live
step in the chat to its building. The route stays drawn for that message. This exists today (`link.ts`, `MapStage.tsx`) and is reused.

## Decided by Mohit

| Topic | Decision |
|---|---|
| Atlas | Replaced. No switch back. |
| Buildings | One per note. Height = number of links. Windows = length of the note. |
| Backend | One read-only number, `size`, added to `/vault/graph`. Nothing else changes. |
| Tools | A downtown in the centre: 10 tool groups are the 10 biggest buildings. No beacons. |
| Camera | Always faces the same way; you can drag and zoom, not rotate. It tilts by itself. |
| In the way | Buildings in front of the live one go very transparent (10 to 15%), never fully away. |
| Speed | Live. The light is never late; Oni never waits for an animation. |
| At rest | The city falls asleep. A "Keep the city moving" switch overrides it. |
| Light and dark | Both, following the theme setting. Light is Stone, dark is Graphite. |
| Magenta | Only ever Oni. |
| Scenery | Harbour, bridge, boats, hills, trees, avenues, outskirts. |
| Building style | A clean architect's model. |
| Chat panel | On the right, about 90% solid, no live blur, width adjustable by dragging. |
| Libraries | `three`, `postprocessing`; `lil-gui` in development only. |
| First version | A live preview, then stop until Mohit says yes. |
| Who | Claude builds. Astra reviews the look twice, one short message each time. |

## The city

- **Districts:** each Space is a district with its own street grid, block size and mix of roofs. Folders that are not a Space are
  districts too, but clicking them filters nothing. A Space's home note stands on its district's square.
- **Buildings:** five families in the same materials: slim towers, stepped towers, courtyard blocks, terraces, low shops.
  Links run from 0 to 185 with a median of 6, so height uses a curve, not a straight scale.
- **Downtown:** Gmail & Google, Calendar (with scheduled tasks), Mac apps, Screens (Stage and Phone), The web, Codex, Files & shell
  (with Oni's own code), RunPod, Voice & sound, Oni's desk (note keeper, past chats, board, notifications). Each has its own silhouette.
  They stand around a square where Oni's light rests. A tool added later joins one of the ten.
- **Scenery never looks like a note:** no lit building windows, no names, lower contrast, never magenta.
- **Places stay put.** One fixed layout, whatever the window's shape (today's depends on it). Districts keep empty plots for new
  notes, and a note keeps its plot. Plots are remembered on each device; clearing the browser's data can lay the city out afresh.
- **Links between notes** are drawn only for the building you point at or select. Clicking a building opens the note in Obsidian,
  and clicking a Space's name filters the conversation, both as today.

## Oni moving through it

- **Light:** jumps to every step the moment it starts. A filled magenta marker shows where Oni is; earlier stops are small rings with numbers.
  The last three stand out, and older ones appear when you point at their step in the chat.
- **Trail:** one smooth line, 2.5 px at the light and thinner behind it. The bright part fades over about four seconds. A faint line stays for that message.
- **Camera:** waits about half a second. If Oni is still there it flies in close, otherwise it stays wide enough to show the whole burst.
  Overview tilt about 35 to 40 degrees, so the hills show. It returns to the overview when the message is done.
  Why: over a week, half of all steps began within 1 s of the one before, and the longest turn had 57 steps.
- **Line to the chat:** 1.5 px, one rounded bend, clearer than the trail. It must not cross a name or a step number.
- **Tool in use:** its windows brighten and its label says which tool, such as "Mac apps · close window".
- **Asleep:** after about 20 s without activity, nothing is drawn. Also when the window is hidden, in reading mode, and with reduced motion,
  where the camera cuts and the light jumps.

## Labels

Real page text, never drawn in 3D, reachable by keyboard. Commissioner: Spaces 15 px in capitals, tools 14 px, notes 14 px, the live place 16 px,
step numbers 13 px. Each sits on a small solid tag. Overview shows Spaces and downtown; note names appear as you come closer, point or tab to them.
The live place gets room first, then selected notes, Spaces, tools, notes. Nothing overlaps: 8 px between labels, and a label keeps its
position until it has to move. Sizes grow with the text size setting.

## Chat panel

Attached to the right edge. Built from the real chat, not from the mock-up: Space tabs, caution banner, step numbers in the margin,
full approval card, message box, model picker. 480 to 760 px wide, starting at 46% of the window. Drag its left edge; double-click resets;
the width is remembered per device. Question 21 px, answer 18/29, steps 16/24. The approval card has a solid surface and a 1.5 px magenta border,
without a glow. "Oni is asking" stays in the top bar. How approvals behave does not change.

## Colours

| | Light (Stone) | Dark (Graphite) |
|---|---|---|
| Background | `#F4F1EA` | `#141516` |
| Panel, 90% | `#FFFAF1` | `#1B1C1E` |
| Raised | `#FFFFFF` | `#26282B` |
| Text | `#24231F` | `#F3F2ED` |
| Second text | `#514C44` | `#BFC1C4` |
| Lines | `#81786B` | `#85888D` |
| Oni | `#970054` | `#FF80BC` |
| Tool in use | `#005C66` | `#FFF1CD` |
| Warning | `#754400` | `#FFC46A` |
| Error | `#A2261E` | `#FF978B` |

Checked: the lowest text contrast is 5.47, with the brightest or darkest city behind the panel. Magenta and error red are close,
so errors always carry a sign and words. Windows are a dim warm white in dark mode and dark in light mode.

**Other pages** get these colours and nothing else. Calendar on the phone needs its own review later, and is not part of this.

## How it is built

- Branch `city` from `better-oni`, in its own work tree, because the live checkout runs Oni. Not merged into `main`.
- A plain three.js class with the same outside as `MapView`, not react-three-fiber: it keeps control over when a frame is drawn.
- Instanced buildings, windows in the shader, shading baked, bloom only for Oni's light, pixel ratio capped at 1.5. No code copied from the reference projects.
- All 3D code loads after the chat is ready.
- Phones and weak graphics get a flat plan of the same city with the same numbers, using the drawing code there is.
- Removed at the end: the Atlas's relief, contours and harbours, and their colours.

| Measure | Target |
|---|---|
| Frame time while flying, real vault, M4 Pro | 95% of frames within 16.7 ms |
| Frames at rest | 0 |
| Time until the chat can be used | no slower than today, measured before and after |
| 3D code in the first load | none |

## Order of work

1. **Preview.** Real layout, light and dark, on its own address beside the normal Oni. Three made-up messages: a slow one, a burst of ten steps, and
   one ending in an approval. Frame rate visible. Labels, trail and chat panel are designed properly here; the mock-up's versions were rejected.
   Astra reviews it standing still, then moving. Its pictures use made-up names, never real note titles.
2. **Stop.** Mohit tries it. If the answer is no, it is changed or dropped, and nothing of theirs has changed.
3. **Connect** real steps, approvals, reading mode, the flat plan, the adjustable width, the `size` number.
4. **Colours** on the other pages, each checked in light and dark.
5. **Measure** on the real vault and fix what misses the targets.
6. **Done** when lint, tests, build and browser tests pass; screenshots with made-up data exist for overview, flight, approval and reading mode,
   light and dark, 1440x900 and 390x844; `docs/STEPS.md` has the numbers; ADR 0016 says why the City replaces the Atlas;
   `CONTEXT.md` defines City, District, Downtown and Scenery. Mohit decides when it goes live.

## Risks

- **It looks impressive but reads worse than the Atlas.** That is why the preview comes first, and why the overview must be readable without a flight.
- **Buildings hide each other** at the lower tilt. If see-through buildings are not enough, the overview gets steeper and shows less of the hills.
- **Light** is harder than dark, since nothing glows. The preview shows both.

## The live preview (2026-12-24)

Built on branch `city`, on its own address, with a pretend Oni inside the page. What turned out differently from the plan:

- `postprocessing` and `lil-gui` are not needed. Oni's building shows by its windows, its roof and its marker, without a bloom pass over the whole picture.
- The coast is not a rounded rectangle. The finished plan is bent afterwards (two inlets, a peninsula), so notes keep their neighbours.
- Only the newest stretch of the trail is strong; the one before is quiet and the rest a thread. Ten quick steps cross each other too often for more.
- A building Oni works in takes about half the height of the window, never more, so that the streets around it stay in sight.
- Names of folders that are not a Space are 14 px, lighter and not in capitals.

Measured alone in headless Chrome on the M4 Pro at 1800x1130: about 900 frames of flight, 95% within 16.7 ms, the slowest 16.8 ms. Nothing is drawn once the
city is asleep. The 3D code is a file of its own (162 kB compressed) that loads after the page. All 97 unit tests and 33 browser tests pass, the browser tests
against the demo Oni. Not checked: Safari, a phone, a weak graphics chip, a screen of 120 Hz.

Mohit tried it on 24 December and liked it. The rest is in `docs/STEPS.md`, entry 123.
