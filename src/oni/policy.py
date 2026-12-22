"""Taint gate policy (PLAN decision 7). Pure functions, no SDK imports.

Model: Oni runs with maximum capability. The defence against prompt injection is not a
blanket prompt on every action but two layers:

1. **Quarantine** (`engine/claude.py`): web content is read only by tool-less subagents.
2. **Taint gate** (here): if raw untrusted content still reaches the *main* agent, the turn
   is *tainted*, and from then on outbound or irreversible actions need a click.

Messages and email always ask, tainted or not. Vault reads never taint (Mohit's call).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from oni import protected
from oni.config import get_settings
from oni.protected import OUTPUT_DIRS
from oni.shell_words import programs

if TYPE_CHECKING:
    from oni.spaces import TrustedSources

# --- what counts as untrusted content -------------------------------------------------

# Built-in tools whose output is raw text from the open internet.
UNTRUSTED_BUILTINS = {"WebFetch", "WebSearch"}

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

# Shell programs that talk to the network. Their output is untrusted; running them with
# tainted context is also an exfiltration route. ``git clone`` counts, because it brings a stranger's files; Mohit's own
# fetches and pushes do not.
NETWORK_BINARIES = {"curl", "wget", "nc", "ncat", "ssh", "scp", "rsync", "ftp", "sftp", "http", "https", "telnet", "nscurl", "aria2c",
                    "git clone"}
# Programs that act through other apps, and so could send, click or start something as Mohit. The sandbox refuses them
# until he has approved the command.
MAC_BINARIES = {"osascript", "open", "shortcuts", "automator", "osacompile"}
# Oni's own switches for approving, untainting and trusting are Mohit's to press. The sandbox closes Oni's ports to every
# command; this only says so in plain words to a model that tries.
_OWN_SWITCHES = re.compile(r"(?:localhost|127\.|\[?::1\]?|0\.0\.0\.0|:8765)[^\n]*/(?:approvals|trusted\b|spaces/[^\s]*untaint)", re.IGNORECASE)

# --- what counts as outbound / irreversible -------------------------------------------

# Always ask, even in a clean turn (Mohit's stated exception).
# Entries ending in "_" match as prefixes; all others must match the whole tool name, so
# `run_shortcut` never catches `run_shortcut_on_phone` (ungated by Mohit's request, v1 STEPS 112).
# These carry over v1's standing confirmation rule: anything that sends to another person or changes
# Gmail / Google Calendar / Apple Calendar / Shortcuts always needs a click.
ALWAYS_ASK_ONI = (
    "send_email", "send_imessage", "send_message", "post_",
    "gmail_modify_labels", "gmail_create_filter", "gmail_delete_filter",
    "google_calendar_create_event", "google_calendar_update_event", "google_calendar_delete_event",
    "calendar_create_event", "calendar_update_event", "run_shortcut",
    "iphone_confirm",  # the one hard stop kept from v1: the iPhone's final order/pay tap
)

# Ask only when the turn is tainted: money, deletion, anything leaving the machine.
TAINTED_ASK_ONI = (
    "runpod_",
    "elevenlabs_speech",
    "elevenlabs_sound_effect",
    "elevenlabs_music",
    "elevenlabs_dub",
    "codex_image",
    "codex_run",
    "delete_vault_note",
    "run_claude_code",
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
    taint_only: bool = False  # asks only because the session is tainted; an Untaint click releases it
    mac: bool = False  # a shell command that, once approved, may control other apps


# The only actions an unattended automation may be pre-approved for (v1 Phase 24: messaging-shaped only).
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


def _is_self_handle(recipient: Any) -> bool:
    """True when `recipient` is exactly Mohit's own ONI_NOTIFY_HANDLE (never true if that is unset)."""
    handle = get_settings().notify_handle
    return bool(handle and recipient and _norm_recipient(recipient) == _norm_recipient(handle))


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
    return tool_name.startswith(ONI_PREFIX) and _matches(_bare(tool_name), ALWAYS_ASK_ONI + TAINTED_ASK_ONI)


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
    return None


def _is_scratch(path: str, cwd: str | None = None) -> bool:
    roots = [(get_settings().data_dir / "scratch"), *OUTPUT_DIRS]
    target = protected.real(path, cwd)
    for root in roots:
        try:
            target.relative_to(root.expanduser().resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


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


def decide(tool_name: str, tool_input: dict[str, Any] | None, state: TurnState) -> Decision:
    """Gate decision for one tool call, given the turn's taint state."""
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
    command = str(tool_input.get("command", "")) if tool_name == "Bash" else ""
    if _OWN_SWITCHES.search(command) and uses_network(command):
        return Decision("deny", "Approving, untainting and trusting are Mohit's clicks; Oni cannot make them")
    if acts := programs(command) & MAC_BINARIES:
        return Decision("ask", f"{' and '.join(sorted(acts))} can act through other apps: send, click or start something as you", mac=True)

    if is_oni and bare in SEND_ARGS:
        missing = [a for a in SEND_ARGS[bare] if not tool_input.get(a)]
        if missing:
            return Decision("deny", f"{bare} needs the arguments {', '.join(SEND_ARGS[bare])} (missing: {', '.join(missing)}). Call it again with those names.")

    # A standing pre-approval covers exactly its tool and recipients, and only on a CLEAN turn: once
    # untrusted content has been read, a send could be injection-driven, so it asks like any other.
    if (is_oni and not state.tainted
            and any(p.covers(bare, tool_input) for p in state.pre_approved)):
        return Decision("allow")

    # An iMessage to Mohit's own notify handle goes to nobody else, so it never asks (his call, 2026-12-15),
    # tainted or not.
    if is_oni and bare == "send_imessage" and _is_self_handle(tool_input.get("recipient")):
        return Decision("allow")

    if is_oni and _matches(bare, ALWAYS_ASK_ONI):
        return Decision("ask", f"{bare} sends something to another person", voice_approvable=False)

    if not state.tainted:
        return Decision("allow")

    why = "this session read untrusted content (" + "; ".join(state.taint_reasons) + ")"
    if is_oni and _matches(bare, TAINTED_ASK_ONI):
        return Decision("ask", f"{why}, so {bare} needs your click", taint_only=True)
    if tool_name in WRITE_BUILTINS and path and not _is_scratch(path, state.cwd):
        return Decision("ask", f"{why}, so writing {path} needs your click", taint_only=True)
    if tool_name == "Bash":
        return Decision("ask", f"{why}, so running a shell command needs your click", taint_only=True)
    return Decision("allow")
