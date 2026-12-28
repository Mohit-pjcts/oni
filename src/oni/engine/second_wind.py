"""Oni may not give up before it has tried: one look at the answer, just before a turn ends.

Oni's records of December showed the same thing again and again: one way failed, or none was tried, and the answer was "I can't, click it
yourself", while Backstage, the shell or the researcher would have done it. So when an answer says that something could not be
done, or hands it to Mohit, code lists what this turn has not tried and sends Oni back to work. A turn that ends well costs nothing.

Not after his no, his Stop, a message that may have gone out, or in a job with a fixed list of tools; at most twice, and the second time only if the first led to a new try.
Every call still passes the gate. A message, payment or order that may have gone out is never a reason to try another way.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from oni.policy import ONI_PREFIX, TurnState

MOST = 2

_I_CANNOT = r"\b(?:i|we|stage|backstage|my [\w-]+(?: [\w-]+)?)\s+(?:still |also |just |really |currently )?"
_GAVE_UP = re.compile(
    _I_CANNOT + r"(?:can(?:no|')t|cannot|could(?: no|n')t|was(?: not|n't) able to|am unable to|am not able to|was unable to|do(?: not|n't) have (?:a|any|access|the)\b)"
    r"(?! (?:predict|promise|guarantee|say|tell|pick|know|speak|be sure)\b)"
    r"|\bi'm (?:not able|unable) to\b|\b(?:no|isn't any|there's no) (?:way for me|tool (?:for|that|to))\b"
    r"|\b(?:it|that|this|still) (?:didn't|did not|won't) (?:work|send|open|load|start|go through)\b"
    r"|\bis (?:down|not running|signed out)\b", re.IGNORECASE)
_YOUR_TURN = re.compile(
    r"\byou(?:'ll| will)? (?:need|have) to (?:\w+ ){0,2}(?:press|click|type|open|close|double-click|paste|do|send|find|check|go|swipe|copy|enter|select|dismiss|run)\b"
    r"|(?:^|[.!?:;,]\s+|\bso |\bthen )(?:please )?(?:press|click|double-click|right-click|swipe|paste|type) (?:the|it|on|command|control|⌘|escape|your|\")", re.IGNORECASE)
_ONLY_HIS = re.compile(r"\b(?:PIN|passcode|password|face id|touch id|two-factor|2fa|verification code|captcha|not a robot)\b", re.IGNORECASE)

# A fact that is nowhere is an answer, once the likely places were searched. Going on would mean reading through people's chats.
_NOT_THERE = re.compile(_I_CANNOT + r"(?:can(?:no|')t|cannot|could(?: no|n')t) (?:\w+ )?(?:find|see|check|confirm|read)\b", re.IGNORECASE)
_PLACES = {"search_vault", "read_vault_note", "search_conversations", "search_emails", "contacts_search", "schedule_list", "google_calendar_events",
           "Grep", "Glob", "Bash", "Agent", "backstage", "backstage_look"}
_AGAIN = "`backstage` once more: look at the window first, then say it differently, with what you saw there"

# What a turn may not have tried: (one of these calls means that it did, what to say)
_WAYS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("backstage", "form_open"), "`backstage`: works any app or website on this Mac with his own sign-ins, also where a tool or an account of yours is signed out"),
    (("backstage_look", "backstage_screenshot"), "`backstage_look` or `backstage_screenshot`: see what is really on the screen, then decide"),
    (("Bash",), "the shell, or a small script you write (not AppleScript to an app: macOS blocks that there)"),
    (("Agent", "Task"), "the `researcher`: how is this done, on this Mac, with this app or site?"),
    (("iphone",), "`iphone`: the same thing in an app on his iPhone"),
    (("search_vault", "search_conversations", "contacts_search", "Grep", "Glob"), "the missing name, number, file or fact: Vault, past conversations, contacts, files on the Mac"),
    (("open_skill",), "one of your skills, if one fits"),
    (("own_code_start",), "`own_code_start`: if the ability itself is missing or broken and nothing else does the job, build or repair it now"),
)


def gave_up(text: str, tried: Collection[str] = ()) -> bool:
    text = text.replace("’", "'")
    if len(_PLACES & set(tried)) >= 2:
        text = _NOT_THERE.sub("", text)
    return bool(_GAVE_UP.search(text) or _YOUR_TURN.search(text))


def nudge(state: TurnState, text: str) -> str | None:
    """What to tell Oni instead of letting this answer end the turn, or None."""
    did = [name.removeprefix(ONI_PREFIX) for name in state.tried]
    if state.allowlist is not None or state.stopped or state.leave_it or state.nudges >= MOST or not gave_up(text, did):
        return None
    if state.nudges and len(state.tried) == state.nudged_at:  # it looked again and stands by its answer
        return None
    if _ONLY_HIS.search(text) and (state.nudges or f"{ONI_PREFIX}iphone" in state.tried):  # a PIN on his phone is no obstacle to get around
        return None
    state.nudges, state.nudged_at = state.nudges + 1, len(state.tried)
    ways = [say for names, say in _WAYS if not set(did) & set(names)]
    if did.count("backstage") == 1:
        ways.insert(0, _AGAIN)
    left = "\n".join(f"- {say}" for say in ways)
    return ("[Not from Mohit: Oni's own check.] Your answer says that something could not be done, or leaves it to him. He asked you, and there are ways "
            f"you have not tried in this turn:\n{left or '- the same tools, differently: other words, another app, another place on the page'}\n"
            "Take the ones that fit and go on now, until it is done or every sensible way has failed. Do exactly what he asked: never close, quit, delete or "
            "change anything else to get there. If it is only a fact, the likely places are enough: do not go through people's chats or his iPhone for it. If a message, order, payment or deletion may already "
            "have happened, look first and never do it twice. Approvals stay as they are; do not go around them. Only these are his: a password, PIN or "
            "sign-in, a robot check, an approval, a choice or fact that only he has.\n"
            "If nothing he asked for is open, or only he can do the rest, give your answer again, whole, and do not mention this check.")
