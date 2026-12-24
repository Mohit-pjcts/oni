# Oni's dashboard

React and TypeScript, built with Vite. The backend serves the build (`npm run build:served`) at the same address as its API.

```bash
npm ci
npm run dev            # on :5173, talking to a backend on :8765
npm run build:served   # what the backend serves
npm test               # logic and components, in Node
npm run test:browser   # the main flows in real Chrome, against scripts/demo_stack.py (about 50 s)
npm run lint
```

`npm run test:browser` starts the demo stack itself: the real backend with invented data and a scripted engine, so it needs no
Claude and sends nothing. It uses `../.venv/bin/python`; set `ONI_PYTHON` for another one. Each file in `e2e/` has a stack and a
Chrome of its own and four files run at a time, so a new test goes into the file it belongs to, or a new file if that one is slow.

## The design system

The dashboard is a city with a conversation beside it. Stone by day and graphite by night are the page, buildings are what you know, and
magenta is Oni.

**Tokens** are in [`src/styles/tokens.css`](src/styles/tokens.css): type, space, control sizes, elevation, motion and both themes. A
component takes its values from there or not at all. Sizes are in `rem`, so `⌘+` and `⌘-` scale everything, including where the
layout folds.

| Token | Means |
|---|---|
| `--sea`, `--raised`, `--sunk` | the page, something lying on it, something pressed into it |
| `--ink`, `--ink-2` | text, supporting text |
| `--rule`, `--rule-2` | a hairline; the edge of something you can press or fill in |
| `--mark` | Oni: where it is, what it touches, what it asks. Nothing else is magenta |
| `--caution` | care: untrusted content, a limit coming up, a message that goes out by itself |
| `--alarm`, `--moss` | it failed, it worked. Always with words or a sign too |
| `--target`, `--icon` | 48 px and 26 px: nothing pressable in the bar, around the city or in the message box is smaller |
| `--text-xs` to `--text-xl` | 14, 16, 18, 22, 32 px. Controls are 18 or more; 14 is only for a second line |

Text keeps at least 4.5:1 against what is behind it and control edges 3:1, in both themes.

**Parts** are in `src/components/ui`, one look each, styled in `src/styles/ui.css`:

| Part | Use |
|---|---|
| `Button`, `IconButton` | `primary` (magenta) only answers Oni; `solid` is a page's one main action; `danger` deletes |
| `Page` | the frame of every page but Chat: title, one line about it, actions |
| `Shown`, `Loading`, `Empty`, `Failed`, `Refresh` | the states of a page's data. What was read before stays when a refresh fails |
| `Dialog`, `Confirm`, `Menu` | the browser's own `<dialog>`; focus stays inside and goes back where it was |
| `Field`, `Switch` | a label, help and an error, joined for a screen reader |
| `RenderBoundary` | around each page and the city: a record that cannot be drawn costs that part only |

**When it gets narrow**, things fold and never shrink: the second usage figure goes first, then the last four places go behind More,
and on a phone the places move to the bottom. Space tabs are measured, and those that do not fit go into a menu.

## Where things are

- `src/App.tsx`: the frame. Chat is in the first download; the city and the other pages follow, through `lib/later.tsx`.
- `src/components/stream`: the conversation. `model.ts` is its state as a pure reducer; `useStream.ts` is the one event connection.
- `src/city`: the City. `plan.ts` lays it out (pure, and remembered in this browser so that notes keep their plots), `CityView.ts` draws it
  with three.js, `routes.ts` and `life.ts` are its traffic, `FlatView.ts` draws the same plan flat for phones and slow graphics, `CityStage.tsx` ties either to the conversation.
  `preview/` shows it with a pretend Oni inside the page: `npx vite --config preview/vite.config.ts`.
- `src/components/<page>`: one folder for each page. `lib/panel.ts` loads a page's data and refreshes it while the page is open.
- `src/components/chat/gate`: what a question from Oni shows of the action it asks about, one body for each kind of tool.
- `src/components/EngineNotice.tsx`: who answers when Claude cannot, why, what waits and until when. Calm while Codex answers.
- `src/lib`: the API clients, shortcuts, remembered settings, theme and scale.

An answer arrives as `turn.delta` events, which are never stored. The whole text that follows replaces them, so a reload shows only
what Oni really recorded. Before the first word, `turn.doing` says what Oni is at. While you write, `ready.ts` calls `/stream/warm`
at most once a second, with the draft when no Space is chosen, so the first word comes sooner. Drafts, unsent messages, the open
Space, reading mode and your place in the conversation stay in this browser.

## Keys

`⌘K` finds a place, a Space or a command. `1` to `8` open the pages, `/` writes, `F` searches, `S` opens Spaces, `R` is reading mode,
`M` opens the city, `?` lists all of them. The single keys rest while you type and can be switched off in that list.
