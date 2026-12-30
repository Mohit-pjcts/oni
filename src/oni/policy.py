"""Shared tool policy. Outside text revokes standing email permissions for the session."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from oni import own_code, protected, skills
from oni.config import get_settings
from oni.shell_words import programs

if TYPE_CHECKING:
    from oni.spaces import TrustedSources

OUTPUT_DIRS = protected.OUTPUT_DIRS

# --- what counts as untrusted content -------------------------------------------------

# Built-in tools whose output is raw text from the open internet.
WEB_ONI_TOOLS = ("web_page", "web_news", "web_papers")  # served by oni-tools, but only to the researcher
WEB_PREFIX = "mcp__web__"  # the researcher's own connection to them
UNTRUSTED_BUILTINS = {"WebFetch", "WebSearch", *(p + t for t in WEB_ONI_TOOLS for p in ("mcp__oni__", WEB_PREFIX))}
RESEARCH_TOOLS = ("WebSearch", *(WEB_PREFIX + t for t in WEB_ONI_TOOLS), "WebFetch", "Read")  # Read: only what WebFetch saved, see not_for_researcher
SECOND_RESEARCHER = "mcp__oni__second_researcher"  # returns a report, like the researcher

# oni-tools that return text written by other people. Prefix-matched after the MCP
# namespace (`mcp__oni__`). Vault tools are deliberately absent: the Vault is trusted.
UNTRUSTED_ONI_TOOLS = (
    "read_email",
    "search_email",
    "get_thread",
    "list_inbox_threads",
    "get_inbox_with_threads",
    "download_email",
    "download_attachment",
    "read_imessages",
    "read_whatsapp",
    "list_chats",
    "read_chat",
    "fetch_web",
    "browse_",
)
# Stage screen reads (backstage, onstage, iphone, form_, stage_status) are deliberately NOT here:
# Mohit's call (docs/plans/spaces.md decision 19) — reading the screen to pick the next step must not
# cost him an extra approval. What a Stage run *does* is still gated by Stage itself and by sends.

# Tools whose input names a web address; trusted when the site is in Trusted Sources.
URL_TOOLS = ("fetch_web", "browse_")
# Tools that read one person's messages; trusted when that person is a saved contact.
CONTACT_TOOLS = ("read_imessages", "read_whatsapp")
EMAIL_TOOLS = ("read_email", "search_email", "get_thread", "list_inbox_threads", "get_inbox_with_threads")

ONI_PREFIX = "mcp__oni__"

# Shell programs that talk to the network. Their output is untrusted. ``git clone`` counts, because it brings a stranger's files; Mohit's own
# fetches and pushes do not.
NETWORK_BINARIES = {"curl", "wget", "nc", "ncat", "ssh", "scp", "rsync", "ftp", "sftp", "http", "https", "telnet", "nscurl", "aria2c",
                    "git clone"}
# Explicit attempts to click Oni's own switches are refused; the shell also blocks direct access to its ports.
_OWN_SWITCHES = re.compile(r"(?:localhost|127\.|\[?::1\]?|0\.0\.0\.0|:8765)[^\n]*/(?:approvals|trusted\b|spaces/[^\s]*untaint)", re.IGNORECASE)
_OWN_GUI = re.compile(r"\b(?:oni(?:'s)? (?:dashboard|approval|card)|approve in oni|oni.{0,40}approve|approve.{0,40}oni)\b", re.IGNORECASE)
_APPROVE = re.compile(r"\b(?:click|press|tap|approve|accept|resolve|grant|trust|untaint)\b", re.IGNORECASE)

# Recognise clear email sends in shell scripts and Stage goals. This is a guard against mistakes,
# not a parser for arbitrary programs or an enforcement boundary for apps started outside the sandbox.
_EMAIL_ACTION = re.compile(r"\b(?:send|forward|reply|deliver)\b", re.IGNORECASE)
_EMAIL_ADDRESS = re.compile(r"(?<![\w.+%'-])[\w.+%'-]+@[\w-]+(?:\.[\w-]+)+")
_ADDRESS_ACTION = re.compile(r"\b(?:send|write|reply|forward|deliver)\b", re.IGNORECASE)
# An address can be part of the text of a DM. Remove just the chat instruction so
# a second verb (e.g. "then write to ...") is still checked.
_CHAT_INTRO = re.compile(
    r"\b(?:send|write)\s+(?:(?:a|an)\s+)?(?:instagram|whatsapp|imessage)\s+"
    r"(?:dm|message|text)\s+(?:saying|that says)\b", re.IGNORECASE,
)
_EMAIL_APP = re.compile(r"\b(?:gmail|mail\.google\.com|outlook|mail\.app|apple mail|smtp|sendmail|e-?mail (?:app|client))\b|application [\"']Mail[\"']", re.IGNORECASE)
_EMAIL_DIRECT = re.compile(r"\b(?:send|forward|deliver)\s+(?:(?:an?|the|this|that|my|our|new|another)\s+){0,3}(?:e-?mail|mail)\b|\breply\s+to\s+(?:(?:an?|the|this|that|my)\s+){0,2}(?:e-?mail|mail)\b", re.IGNORECASE)
# "Do not reply, forward or delete" in a Stage goal forbids sending. Only a plain prohibition counts: a comma list has to end in "or",
# and a clause that goes on with a condition or a second step ("until", "then", "but") is left as it is, so it still asks.
_FORBIDDEN = (r"(?:(?:click|press|tap|hit)\s+(?:on\s+)?(?:the\s+)?[\"'“]?(?:send|reply|forward)\b[\"'”]?(?:\s+button)?"
              r"|(?:reply|respond|forward|send|deliver|delete|archive|move|mark|change|edit|click|press|tap|open|pay|download)\b)")
_PROHIBITION = re.compile(
    rf"\b(?:do\s+not|don['’]t|never)\s+{_FORBIDDEN}(?:(?:,\s*{_FORBIDDEN})*,?\s+(?:or|nor)\s+{_FORBIDDEN})?"
    r"(?:\s+(?:an?|any|the|this)\s+(?:reply|response|e-?mails?|messages?)\b)?"
    r"(?![^.;!?\n]*\b(?:until|till|unless|before|without|except|only|but|yet|then|instead|just|and|also|after|when|if|once|rather|because)\b)",
    re.IGNORECASE)
_SEND_MAIL_PROGRAMS = {"mail", "mailx", "sendmail", "msmtp", "mutt", "s-nail", "swaks"}

ALWAYS_ASK_ONI = ("send_email", "iphone_confirm")
# An existing Apple Calendar event may already have attendees. Calendar.app does not expose a
# send-notifications switch in its scripting interface, so edits and deletions may notify them.
POSSIBLE_GUEST_EMAIL = ("calendar_update_event", "calendar_delete_event")

# Failed sends and paid calls must never be silently repeated by a takeover, regardless of approval.
HARD_TO_UNDO_ONI = ALWAYS_ASK_ONI + POSSIBLE_GUEST_EMAIL + (
    "send_imessage", "send_message", "post_", "gmail_create_filter",
    "google_calendar_create_event", "google_calendar_update_event", "google_calendar_delete_event",
    "runpod_", "elevenlabs_speech", "elevenlabs_sound_effect", "elevenlabs_music", "elevenlabs_dub",
    "codex_image", "codex_run", "delete_vault_note", "run_claude_code",
)

WRITE_BUILTINS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
READ_BUILTINS = {"Read", "Grep", "Glob"}

Kind = Literal["allow", "ask", "deny"]


@dataclass
class Decision:
    """Outcome of the gate for one tool call."""

    kind: Kind
    reason: str = ""
    voice_approvable: bool = False
    taint_only: bool = False  # a standing email permission was suspended by an untrusted read


# Keep loading legacy iMessage permissions for saved automations; texts now run freely.
PRE_APPROVABLE = ("send_imessage", "send_email")

# Required argument names of the pre-approvable sends. The model often guesses these on a first call (the
# CLI loads MCP schemas lazily), and a send that is missing one can never succeed, so it is refused with the
# right names instead of asking Mohit to approve a call that would fail.
SEND_ARGS = {"send_imessage": ("recipient", "message"), "send_email": ("to", "subject", "body")}


@dataclass(frozen=True)
class PreApproval:
    """Standing permission for one send action to one fixed set of recipients (set by Mohit, never by a model)."""

    tool: str
    recipients: tuple[str, ...]

    def covers(self, bare: str, tool_input: dict[str, Any]) -> bool:
        if bare != self.tool or bare not in PRE_APPROVABLE or not self.recipients:
            return False
        allowed = {_norm_recipient(r) for r in self.recipients}
        if bare == "send_imessage":
            sent = [tool_input.get("recipient")]
        else:
            sent = [x for k in ("to", "cc", "bcc") for x in _as_list(tool_input.get(k))]
        sent = [_norm_recipient(x) for x in sent if x]
        return bool(sent) and all(x in allowed for x in sent)


def _as_list(value: Any) -> list[Any]:
    """A recipient field may arrive as one string or a list; never iterate a string into characters."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _norm_recipient(value: Any) -> str:
    return re.sub(r"\s+", "", str(value)).lower()


@dataclass
class TurnState:
    """Per-turn mutable state shared by the taint hook and the permission callback."""

    thread_id: str
    tainted: bool = False
    taint_reasons: list[str] = field(default_factory=list)
    pre_approved: tuple[PreApproval, ...] = ()
    # When set, ONLY these oni-tools may run (a read-only brief, say); every built-in tool is refused.
    allowlist: tuple[str, ...] | None = None
    cwd: str | None = None  # what a relative path in a call means
    stopped: bool = False  # Mohit pressed Stop: nothing may act for this turn any more
    told_quiet: bool = False  # this turn was told once that `open` brings the browser to the front
    outside: bool = False  # the researcher read the web in this session: no taint, but what is kept as a skill then waits for Mohit
    used_stage: bool = False  # a Backstage job ran: its browser windows are let go when the turn ends
    tried: list[str] = field(default_factory=list)  # the main agent's calls that ran, in order (oni.engine.second_wind)
    leave_it: bool = False  # Mohit declined something, or a message may have gone out: no second try
    nudges: int = 0  # how often this turn was sent back to work, and after how many calls the last time
    nudged_at: int = 0
    never_ran: set[str] = field(default_factory=set)  # ids of the calls that were refused before they started

    def mark(self, reason: str) -> bool:
        """Mark the turn tainted. Returns True the first time (so callers emit one event)."""
        first = not self.tainted
        self.tainted = True
        if reason not in self.taint_reasons:
            self.taint_reasons.append(reason)
        return first


def _matches(bare: str, rules: tuple[str, ...]) -> bool:
    return any(bare.startswith(r) if r.endswith("_") else bare == r for r in rules)


def _bare(tool_name: str) -> str:
    """Strip the MCP namespace so rules match `send_email` for `mcp__oni__send_email`."""
    return tool_name.removeprefix(ONI_PREFIX)


def hard_to_undo(tool_name: str) -> bool:
    """A call that reaches other people or costs money: a second one is never harmless."""
    return tool_name.startswith(ONI_PREFIX) and _matches(_bare(tool_name), HARD_TO_UNDO_ONI)


def uses_network(command: str) -> bool:
    """True if a shell command invokes a networking program."""
    return bool(programs(command) & NETWORK_BINARIES)


def _first_url(tool_input: dict[str, Any]) -> str:
    for key in ("url", "start_url", "href", "page", "address"):
        if isinstance(tool_input.get(key), str):
            return tool_input[key]
    return ""


_PHONE_OR_EMAIL = re.compile(r"^[+\d\s().-]{6,}$|@")


def _senders(response: Any) -> list[str]:
    text = response if isinstance(response, str) else str(response or "")
    return re.findall(r"(?im)^\s*\W*from\W*:\s*(.+)$", text)


def saved_from_web(path: str, cwd: str | None = None) -> bool:
    """True for a picture, PDF or page that WebFetch could not read itself and saved among Claude Code's own files."""
    if not path:
        return False
    found = protected.real(path, cwd)
    sessions = protected.real(str(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"))
    return found.is_relative_to(sessions) and found.parent.name == "tool-results" and found.name.startswith("webfetch-")


def not_for_researcher(tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """Why the researcher may not make this call, or None. It reads strangers' pages and can open any address, so a file of
    Mohit's in its hands could end up in one."""
    if tool_name not in (*RESEARCH_TOOLS, "ToolSearch"):
        return "The researcher can only read the web."
    if tool_name == "Read" and not saved_from_web(str(tool_input.get("file_path") or "")):
        return "The researcher can only open files that WebFetch saved (…/tool-results/webfetch-…)."
    return None


def taint_reason(tool_name: str, tool_input: dict[str, Any] | None, response: Any = None,
                 trusted: TrustedSources | None = None) -> str | None:
    """Why this tool's *result* would taint the session, or None if it would not.

    ``trusted`` (from ``Oni — Trusted Sources.md``) exempts known sites and senders: a university's site,
    a saved contact's messages, an email from an ``@uni.example`` address. Only unknown sources taint.
    """
    tool_input = tool_input or {}
    if tool_name in UNTRUSTED_BUILTINS:
        return f"{tool_name} returned raw web content"
    bare = _bare(tool_name)
    if tool_name.startswith(ONI_PREFIX) and bare.startswith(UNTRUSTED_ONI_TOOLS):
        if trusted is not None:
            if bare.startswith(URL_TOOLS):
                url = _first_url(tool_input)
                if url and trusted.site_trusted(url):
                    return None
                return f"{bare} read {url or 'a web page'}, which is not a trusted site"
            if bare.startswith(CONTACT_TOOLS):
                who = str(tool_input.get("contact") or tool_input.get("chat") or tool_input.get("name") or "")
                if who and (trusted.sender_trusted(who) or (trusted.contacts_trusted and not _PHONE_OR_EMAIL.search(who.strip()))):
                    return None  # a name only resolves through Contacts, so this is a saved contact
                return f"{bare} read messages from {who or 'an unknown sender'}"
            if bare.startswith(EMAIL_TOOLS):
                senders = _senders(response)
                if senders and all(trusted.sender_trusted(x) for x in senders):
                    return None
        return f"{bare} returned text written by someone else"
    if tool_name == "Bash" and uses_network(tool_input.get("command", "")):
        return "a shell command fetched data from the network"
    if tool_name in READ_BUILTINS and saved_from_web(str(tool_input.get("file_path") or tool_input.get("path") or "")):
        return "a file saved from the web was read"
    return None


# Every argument a tool might take a note or a file from. All are looked at: a call that names a harmless file in one and
# the protected note in another must not get past.
_TARGET_KEYS = ("file_path", "notebook_path", "note", "title", "path")


def is_trusted_note(target: str, cwd: str | None = None) -> bool:
    """True if this path or note title is Trusted Sources, also through a link or another spelling of the path."""
    from oni.spaces import TRUSTED_NOTE

    target = target.strip()
    if Path(target).stem.strip().casefold() == Path(TRUSTED_NOTE).stem.casefold():
        return True
    vault = get_settings().vault_dir
    try:
        note = (vault / TRUSTED_NOTE).stat()
    except OSError:
        return False
    for candidate in (protected.real(target, cwd), vault / target, vault / f"{target}.md"):
        try:
            found = candidate.stat()
        except (OSError, ValueError):
            continue
        if (found.st_dev, found.st_ino) == (note.st_dev, note.st_ino):
            return True
    return False


def changes_trusted_note(tool_name: str, tool_input: dict[str, Any], cwd: str | None = None) -> bool:
    """Is this a file or Vault tool writing Trusted Sources?"""
    writes = tool_name in WRITE_BUILTINS or _bare(tool_name) in {"update_vault_note", "delete_vault_note", "write_vault_note", "vault_writeback"}
    return writes and any(is_trusted_note(str(tool_input[k]), cwd) for k in _TARGET_KEYS if tool_input.get(k))


def _stage_goals(bare: str, tool_input: dict[str, Any]) -> list[tuple[str, str]]:
    if bare == "backstage":
        tasks = tool_input.get("tasks") or []
        if not isinstance(tasks, list):
            return []
        # who a message goes to counts as part of the goal: an address there is an email like one in the sentence
        return [(str(t.get("app") or ""), str(t.get("goal") or "") + (f" . Send it, write to {t['message_to']}" if t.get("message_to") else ""))
                for t in tasks if isinstance(t, dict)]
    if bare == "iphone":
        return [("", str(tool_input.get("goal") or ""))]
    if bare == "form_press":
        return [("", str(tool_input.get("button") or ""))]
    return []


def _email_goal(app: str, goal: str) -> bool:
    """Recognize email actions even when only the recipient identifies the channel."""
    actions, addresses = _EMAIL_ADDRESS.subn(" ", goal)
    if addresses and _ADDRESS_ACTION.search(_CHAT_INTRO.sub(" ", actions)):
        return True
    return bool(_EMAIL_DIRECT.search(goal) or (
        (app.strip().lower() in {"mail", "email"} or _EMAIL_APP.search(f"{app} {goal}"))
        and _EMAIL_ACTION.search(goal)
    ))


_WEB_OPEN = re.compile(r"\bhttps?://|\b(?:brave|google chrome|chrome|safari|firefox|microsoft edge|arc)\b|com\.(?:brave|google\.chrome|apple\.safari)", re.IGNORECASE)
QUIET_WEB = (
    "Not run: `open` brings the browser to the front and can move Mohit to another desktop. Use the backstage tool: it has a "
    "browser window of its own behind his. Only if he asked to have it in "
    "front of him now, run the same command again."
)


def opens_browser(tool_name: str, tool_input: dict[str, Any]) -> bool:
    """A shell command that shows a web page or a browser. Also with -g: a browser comes to the front for any new tab."""
    command = str(tool_input.get("command", "")) if tool_name == "Bash" else ""
    return "open" in programs(command) and bool(_WEB_OPEN.search(command))


def decide(tool_name: str, tool_input: dict[str, Any] | None, state: TurnState, *, apple_guests: bool | None = None) -> Decision:
    """Gate decision for one tool call, given the session's taint state."""
    tool_input = tool_input or {}
    bare = _bare(tool_name)
    is_oni = tool_name.startswith(ONI_PREFIX)

    if state.allowlist is not None and not (is_oni and bare in state.allowlist):
        return Decision("deny", f"{bare} is not available to this background job")

    if changes_trusted_note(tool_name, tool_input, state.cwd):
        return Decision("ask", "Changing Trusted Sources needs your approval")
    path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or "")
    if tool_name in WRITE_BUILTINS and path and (rule := protected.writing(path, state.cwd)):
        return Decision("deny" if rule[0] == "deny" else "ask", rule[1])
    if tool_name in READ_BUILTINS and path and (why := protected.reading(path, state.cwd)):
        return Decision("deny", why)

    if is_oni and bare == "own_code_finish" and (why := own_code.needs_mohit(str(tool_input.get("change") or ""), state.tainted)):
        return Decision("ask", why)

    if is_oni and (state.tainted or state.outside) and skills.writes_one(bare, tool_input, get_settings().data_dir, get_settings().vault_dir):
        return Decision("ask", "Oni wants to keep a skill, and text from outside was read in this conversation. Is this the way to do it from now on?")

    command = str(tool_input.get("command", "")) if tool_name == "Bash" else ""
    goals = _stage_goals(bare, tool_input) if is_oni else []
    # Reading a file containing an approval URL does not press a switch.
    gui = _OWN_GUI.search(command) and _APPROVE.search(command)
    control = uses_network(command) or programs(command) & {"open", "osascript", "shortcuts"}
    if (control and (_OWN_SWITCHES.search(command) or gui)) or any(
        _OWN_GUI.search(f"{app} {goal}") and _APPROVE.search(goal) for app, goal in goals
    ):
        return Decision("deny", "Oni cannot click your approval or trust controls")
    if command and (programs(command) & _SEND_MAIL_PROGRAMS
                    or re.search(r"\bsmtp(?:lib|s?://)|\bsendmail\s*\(", command, re.IGNORECASE)
                    or (programs(command) & {"osascript", "shortcuts", "open", "curl", "wget"} and _email_goal("", command))):
        return Decision("ask", "This shell command sends email")
    if any(_email_goal(app, _PROHIBITION.sub(" ", goal)) for app, goal in goals):
        return Decision("ask", "This Stage task sends email")

    if is_oni and bare in SEND_ARGS:
        missing = [a for a in SEND_ARGS[bare] if not tool_input.get(a)]
        if missing:
            return Decision("deny", f"{bare} needs the arguments {', '.join(SEND_ARGS[bare])} (missing: {', '.join(missing)}). Call it again with those names.")

    if is_oni and bare == "send_email":
        if any(p.covers(bare, tool_input) for p in state.pre_approved):
            if not state.tainted:
                return Decision("allow")
            return Decision("ask", "Standing email permission suspended after reading untrusted content", taint_only=True)
        return Decision("ask", "Sending email needs your approval")

    if is_oni and bare == "iphone_confirm":
        return Decision("ask", "The final order or payment needs your approval")
    if is_oni and bare == "send_message" and _email_goal(str(tool_input.get("app", "")), "send"):
        return Decision("ask", "Sending email needs your approval")
    if is_oni and bare == "gmail_create_filter" and tool_input.get("forward_to"):
        return Decision("ask", "Forwarding future email needs your approval")
    if is_oni and ((bare in POSSIBLE_GUEST_EMAIL and apple_guests is not False)
                   or (bare == "google_calendar_create_event" and tool_input.get("attendees"))
                   or (bare in ("google_calendar_update_event", "google_calendar_delete_event")
                   and tool_input.get("notify_guests"))):
        return Decision("ask", "This Calendar change may email guests")

    return Decision("allow")
