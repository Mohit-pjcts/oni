// Turns a tool call into a sentence a person would say: "Checked your board, 6 tasks". Never raw JSON, and never a claim the
// result does not support: a count is given only when the whole result is here to be counted.
import { HIT } from "@/city/link";
import { shortTool } from "@/lib/stream";

interface Call { name: string; input: unknown; preview: string | null; status: "pending" | "ok" | "error" }
interface Said { text: string; gist: string | null }

/** What each tool does, as "verb rest". `$x` is an input field, shown in quotes; `$x!` without them. */
const DOES: Record<string, string> = {
  search_vault: "search your notes for $query", read_vault_note: "read $note!", write_vault_note: "write the note $title!", update_vault_note: "update $note!",
  delete_vault_note: "delete the note $note!", vault_writeback: "record this in $note!", search_conversations: "look through past conversations for $query",
  save_skill: "save the skill $name", open_skill: "open the skill $name", skill_result: "note how the skill $name went",
  notify_me: "send a notification to your phone", list_media: "look through your media",
  codex_image: "make an image: $prompt!", codex_run: "hand a job to Codex: $task!", codex_review: "ask Codex for a review",
  elevenlabs_credits: "check the voice credits", elevenlabs_speech: "record speech", elevenlabs_sound_effect: "make a sound: $prompt!", elevenlabs_music: "make music: $prompt!", elevenlabs_transcribe: "transcribe $path!",
  runpod_status: "check RunPod", runpod_create_pod: "start a RunPod machine", runpod_terminate_pod: "shut down a RunPod machine", runpod_run_job: "run a job on RunPod", runpod_job_status: "check the RunPod job",
  runpod_volume_ls: "look at the RunPod storage", runpod_volume_get: "fetch $path! from RunPod", runpod_volume_put: "copy $path! to RunPod",
  open_app: "open $name!", music_play: "play the music", music_pause: "pause the music", music_next_track: "skip to the next track", music_previous_track: "go back a track", music_now_playing: "check what is playing",
  music_play_song: "play $song!", music_play_playlist: "play the playlist $playlist!", reminders_list: "check your reminders", reminders_create: "add a reminder: $title!",
  notes_list: "look at Apple Notes", notes_create: "add an Apple note: $title!", photos_search: "search your photos for $query", photos_export: "export photos", contacts_search: "look up $query! in your contacts",
  calendar_list_events: "check Apple Calendar", calendar_create_event: "add $title! to Apple Calendar", calendar_update_event: "change an event in Apple Calendar", calendar_delete_event: "delete an event from Apple Calendar",
  open_url_in_brave: "open $url!", create_shortcut: "make the shortcut $name!", run_shortcut: "run the shortcut $name!", send_imessage: "send a message", read_imessages: "read your messages", compose_whatsapp: "draft a WhatsApp message",
  search_emails: "search your email for $query", read_email: "read an email", get_thread: "read an email thread", list_inbox_threads: "check your inbox", get_inbox_with_threads: "check your inbox",
  download_email: "save an email", download_attachment: "save an attachment", list_email_labels: "check your email labels", list_email_filters: "check your email filters", send_email: "send an email",
  gmail_modify_labels: "change the labels on an email", gmail_create_filter: "create an email filter", gmail_delete_filter: "delete an email filter",
  google_calendar_list: "check your Google calendars", google_calendar_events: "check Google Calendar", google_calendar_search: "search Google Calendar for $query", google_calendar_get_event: "open a calendar event",
  google_calendar_freebusy: "check when you are free", google_calendar_now: "check the time", google_calendar_create_event: "add $title! to Google Calendar",
  google_calendar_update_event: "change an event in Google Calendar", google_calendar_delete_event: "delete an event from Google Calendar",
  list_board_tasks: "check your board", add_board_task: "add $title! to your board", update_board_task: "update a task on your board", move_board_task: "move a task on your board", delete_board_task: "delete a task from your board",
  schedule_list: "check your calendar", schedule_add: "add $title! to your calendar", schedule_update: "change an event in your calendar", schedule_delete: "remove an event from your calendar",
  schedule_task: "schedule a task", list_scheduled_tasks: "check the scheduled tasks", cancel_scheduled_task: "cancel a scheduled task",
  list_chats: "list chats in $app!", read_chat: "read a chat in $app!", send_message: "send a message in $app!",
  backstage: "work in $app! in the background", stage_status: "check the background work", stop_backstage: "stop the background work", backstage_look: "look at a window", backstage_screenshot: "take a picture of a window",
  onstage: "look at your screen", iphone: "use your iPhone", iphone_confirm: "press the last button on your iPhone", stop_iphone: "stop using your iPhone",
  form_open: "open the form on $site!", form_read: "read the form", form_fill: "fill in the form", form_press: "press a button on the form", form_login: "sign in to the site",
  open_app_on_phone: "open an app on your phone", open_url_on_phone: "open a page on your phone", run_shortcut_on_phone: "run a shortcut on your phone", get_latest_health_snapshot: "check your health data",
  Bash: "run a command: $description!", Read: "read $file!", Write: "write $file!", Edit: "edit $file!", MultiEdit: "edit $file!", NotebookEdit: "edit $file!", Glob: "look for files", Grep: "search files for $pattern",
  WebSearch: "search the web for $query", WebFetch: "read $site!", web_page: "read $site!", web_news: "look for news on $query", web_papers: "look for studies on $query", second_researcher: "ask a second researcher", Agent: "send the researcher out: $description!", Task: "send the researcher out: $description!", Skill: "open a skill", ToolSearch: "look for the right tool", TodoWrite: "update the plan",
};

const PAST: Record<string, string> = { read: "read", write: "wrote", send: "sent", make: "made", run: "ran", put: "put", get: "got", find: "found", go: "went", take: "took", shut: "shut", hold: "held", sign: "signed", set: "set", draft: "drafted" };
const DOUBLED = new Set(["run", "put", "get", "shut", "set", "stop", "skip", "plan"]);
const past = (v: string) => PAST[v] ?? (DOUBLED.has(v) ? `${v}${v.at(-1)}ed` : v.endsWith("e") ? `${v}d` : /[^aeiou]y$/.test(v) ? `${v.slice(0, -1)}ied` : `${v}ed`);
const doing = (v: string) => (DOUBLED.has(v) ? `${v}${v.at(-1)}ing` : v.endsWith("e") && !v.endsWith("ee") ? `${v.slice(0, -1)}ing` : `${v}ing`);
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const clip = (s: string, max: number) => { const one = s.replace(/\s+/g, " ").trim(); return one.length > max ? `${one.slice(0, max - 1).trimEnd()}…` : one; };

const fields = (input: unknown): Record<string, unknown> => (input && typeof input === "object" ? (input as Record<string, unknown>) : {});
const baseName = (path: string) => path.split("/").pop()!.replace(/\.md$/, "");

function value(input: Record<string, unknown>, key: string): string {
  const s = (k: string) => (typeof input[k] === "string" ? (input[k] as string) : "");
  if (key === "site") { try { return new URL(s("url")).hostname.replace(/^www\./, ""); } catch { return ""; } }
  if (key === "file") return baseName(s("file_path") || s("notebook_path"));
  if (key === "app") return String(fields((input.tasks as unknown[] | undefined)?.[0]).app ?? "");
  if (key === "note" || key === "title" || key === "path") return baseName(s(key) || (key === "note" ? s("title") : ""));
  return s(key);
}

/** "verb rest" for a call, with its inputs filled in. A tool with no entry is described from its own name. */
function plain(name: string, input: unknown): [string, string] {
  const short = shortTool(name).split(":").pop()!, f = fields(input), known = Object.hasOwn(DOES, short);
  const template = known ? DOES[short] : short.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").toLowerCase();
  const filled = known
    ? template.replace(/\$(\w+)(!?)/g, (_, k: string, bare: string) => { const v = clip(value(f, k), 60); return !v ? "\0" : bare ? v : `“${v}”`; })
      .replace(/(?:: | for | in | to | from | on | )?\0/g, "").trim()
    : `use ${template}`;
  const at = filled.indexOf(" ");
  return at < 0 ? [filled, ""] : [filled.slice(0, at), filled.slice(at)];
}

/** The tool's own words: without the server's {"result": …} envelope, also when the preview was cut mid-way. */
export function unwrap(preview: string | null): string {
  if (!preview) return "";
  const text = preview.trim();
  if (text.startsWith('{"result"')) {
    try { const r = JSON.parse(text).result; return typeof r === "string" ? r : JSON.stringify(r, null, 2); } catch { /* cut short */ }
    return text.replace(/^\{"result":\s*"/, "").replace(/\\n/g, "\n").replace(/\\"/g, '"').replace(/\\t/g, "  ").replace(/"\}$/, "");
  }
  const block = text.match(/^\[\{'type': 'text', 'text': (['"])([\s\S]*?)\1\}?\]?/);
  return block ? block[2].replace(/\\n/g, "\n").replace(/\\'/g, "'") : text;
}

const COUNTS: Record<string, [string, string]> = {
  list_board_tasks: ["task", "tasks"], schedule_list: ["event", "events"], calendar_list_events: ["event", "events"], google_calendar_events: ["event", "events"], reminders_list: ["reminder", "reminders"],
  list_scheduled_tasks: ["task", "tasks"],
};

/** What contacts_search answers: "Name|label:number;label:number", one person on each line. */
function people(text: string): { name: string; numbers: string[] }[] {
  return text.split("\n").flatMap((l) => { const [name, numbers] = l.split("|"); return numbers === undefined || !name.trim() ? [] : [{ name: name.trim(), numbers: numbers.split(";").map((n) => n.slice(n.lastIndexOf(":") + 1)) }]; });
}

/** Whose number this is, by one Contacts lookup. Spaces and dashes do not matter; every digit does. */
export function ownerOf(preview: string | null, number: string): string | null {
  const bare = (n: string) => n.replace(/[^\d+]/g, "");
  if (bare(number).length < 5) return null;
  const names = people(unwrap(preview)).filter((p) => p.numbers.some((n) => bare(n) === bare(number))).map((p) => p.name);
  return names.length ? [...new Set(names)].join(" or ") : null;
}

function gist(name: string, preview: string | null): string | null {
  const short = shortTool(name), text = unwrap(preview), whole = !(preview ?? "").endsWith("…");
  if (!text) return null;
  if (short === "search_vault" && /^No notes match/.test(text)) return "nothing found";
  if (short === "search_vault" && whole) { const n = new Set([...text.matchAll(HIT)].map((m) => m[1])).size; return n ? `${n} ${n === 1 ? "note" : "notes"}` : null; }
  if (short === "vault_writeback" && /^Already recorded/.test(text)) return "it was there already";
  if (COUNTS[short] && whole) { const n = text.split("\n").filter((l) => l.trim()).length, [one, many] = COUNTS[short]; return /^no /i.test(text) ? `no ${many}` : `${n} ${n === 1 ? one : many}`; }
  if (short === "contacts_search" && whole) { const found = people(text); return found.length === 1 ? `found ${found[0].name}` : null; }
  return null;
}

export function say(c: Call): Said {
  // A fact for a note that Oni may not edit goes to the Inbox: say where it is, not where it was meant to go.
  const filed = shortTool(c.name) === "vault_writeback" ? unwrap(c.preview).match(/^Recorded in '(.+?\.md)' and/)?.[1] : undefined;
  const [verb, rest] = plain(c.name, filed ? { ...fields(c.input), note: filed } : c.input);
  if (c.status === "pending") return { text: cap(doing(verb)) + rest, gist: null };
  if (c.status === "error") {
    const why = clip(unwrap(c.preview).replace(/<\/?tool_use_error>/g, "").split("\n")[0].replace(/^Error:\s*/i, ""), 110);
    const declined = /declined this action/i.test(why);
    return declined ? { text: `Didn't ${verb}${rest}`, gist: "you said no" } : { text: `Tried to ${verb}${rest}`, gist: why || "it failed" };
  }
  return { text: cap(past(verb)) + rest, gist: gist(c.name, c.preview) };
}

/** What Oni has just started on, before the call itself is here: "Searching your notes", without what it searches for. */
export const about = ({ what, tool }: { what: "thinking" | "tool"; tool: string | null }) => (what === "tool" && tool ? say({ name: tool, input: null, preview: null, status: "pending" }).text.replace(/ {2,}/g, " ") : what === "tool" ? "Working" : "Thinking");

/** The question an approval asks, and the words on its two buttons: the button says what pressing it does. */
export function question(name: string, input: unknown): { title: string; yes: string; no: string } {
  if (name === "Trusted Sources") return { title: "Did you add this to Trusted Sources?", yes: "Yes, I added it", no: "No, don't trust it" };
  const [verb, rest] = plain(name, input), short = shortTool(name);
  const yes: Record<string, string> = { send_imessage: "Send message", send_email: "Send email", schedule_delete: "Remove event", Bash: "Run command", Write: "Write file", Edit: "Edit file", delete_vault_note: "Delete note", save_skill: "Keep the skill" };
  const title = short === "send_imessage" ? "Send this message?" : short === "send_email" ? "Send this email?" : `${cap(verb)}${rest}?`;
  return { title, yes: yes[short] ?? (rest.length < 24 ? `${cap(verb)}${rest}` : `Yes, ${verb}`), no: verb === "send" ? "Don't send" : "Don't do it" };
}

/** Why Oni is asking, in human words. */
export function whyAsked(reason: string, taintOnly: boolean): string {
  if (taintOnly) return "Oni has a standing email permission for this recipient, but it read content from an untrusted source.";
  if (/sends something to another person/.test(reason)) return "An email waits for your approval.";
  if (/untrusted content/.test(reason)) return `Oni read ${untrusted(reason)} here, so it checks with you before sending email.`;
  return clip(reason.replace(/^\w+ /, (w) => (w.includes("_") ? "This " : w)), 220);
}

/** Why a Space is being careful: the source it read, in words. */
export function untrusted(reason: string): string {
  const site = reason.match(/https?:\/\/([^/\s,]+)/)?.[1];
  if (site) return `a page on ${site}`;
  const sender = reason.match(/read messages from (.+)$/)?.[1];
  if (sender) return `messages from ${sender}`;
  if (/email/.test(reason)) return "an email someone else wrote";
  return "text someone else wrote";
}

/** A scheduled task is posted with its whole instruction: show a short title, never the instruction itself. */
export function taskTitle(prompt: string): string {
  const text = prompt.replace(/^⏰\s*/, "").trim(), first = text.split(/\n|(?<=[.!?])\s/)[0];
  if (first.length <= 56) return first.replace(/[.:]$/, "");
  const clause = first.split(/,\s|;\s|:\s|\s(?:and|then|so that|using)\s/)[0];
  return clip(clause.length >= 12 ? clause : first, 56);
}
