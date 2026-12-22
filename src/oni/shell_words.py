"""Which programs a shell command starts, read the way a shell would: quotes, substitutions and here-documents understood.

The gate uses this to notice what a command says openly (it fetches from the network, it wants to control another app). It is
not a wall: a command can hide anything, and what must hold whatever a command says is held by :mod:`oni.engine.sandbox`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

MAX_DEPTH = 4
# Programs that only start another one, with the options of theirs that take a value: ``sudo -u root curl``.
_STARTERS = {
    "env": "uSCP", "command": "", "exec": "a", "time": "", "nohup": "", "sudo": "ugpCDhrtTU", "doas": "uC", "nice": "n", "builtin": "",
    "xargs": "nIPLEJRSs", "timeout": "ks", "gtimeout": "ks", "stdbuf": "ioe", "caffeinate": "tw", "noglob": "", "nocorrect": "", "arch": "",
    "setsid": "", "script": "Ft", "watch": "nd", "parallel": "j",
}
_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "}", "fi", "done", "esac", "function"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_OPERATORS = ("<<<", "<<-", "<<", "&&", "||", ";;", "|&", ">>", ">|", "<&", ">&", "&>", "|", "&", ";", "\n", "(", ")", "<", ">")
_REDIRECT = {"<<<", "<<-", "<<", ">>", ">|", "<&", ">&", "&>", "<", ">"}


@dataclass
class _Word:
    text: str = ""
    inner: list[str] = field(default_factory=list)  # commands substituted into it


@dataclass
class _Command:
    words: list[_Word] = field(default_factory=list)
    stdin: str = ""  # a here-document
    source: _Command | None = None  # the one before it in a pipe

    def reads(self) -> str:
        """What reaches it as input, as far as the text tells: the words and the input of the command before it."""
        now, texts = self, [self.stdin]
        while not now.stdin and now.source is not None:
            now = now.source
            texts += [*(w.text for w in now.words[1:]), now.stdin]
        return "\n".join(texts)


def _closing(text: str, at: int) -> int:
    """The index after the ``)`` that closes the one just before ``at``."""
    depth, quote = 1, ""
    while at < len(text):
        c = text[at]
        if c == "\\" and quote != "'":
            at += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c in "()":
            depth += 1 if c == "(" else -1
            if not depth:
                return at + 1
        at += 1
    return len(text)


def _word(text: str, at: int) -> tuple[_Word, int]:
    """Read one word that starts at ``at``."""
    word, quote = _Word(), ""
    while at < len(text):
        c, pair = text[at], text[at:at + 2]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word.text += c
        elif c == "\\":
            word.text += "" if text[at + 1:at + 2] == "\n" else text[at + 1:at + 2]
            at += 1
        elif pair == "$(" or (not quote and pair in ("<(", ">(")):
            end = _closing(text, at + 2)
            word.inner.append(text[at + 2:end - 1])
            at = end
            continue
        elif c == "`":
            end = text.find("`", at + 1)
            end = len(text) if end < 0 else end
            word.inner.append(text[at + 1:end])
            at = end
        elif c in "'\"" and quote in ("", c):
            quote = "" if quote else c
        elif not quote and (c.isspace() or c in "|&;()<>"):
            break
        else:
            word.text += c
        at += 1
    return word, at


def _commands(text: str) -> list[_Command]:
    """Split a script into its simple commands."""
    found, now, at = [], _Command(), 0
    documents: list[tuple[_Command, str, bool]] = []  # here-documents whose text starts after this line
    redirect = ""
    while at < len(text):
        if text[at] == "#" and (at == 0 or text[at - 1].isspace() or text[at - 1] in ";|&("):
            at = text.find("\n", at)
            if at < 0:
                break
        operator = next((op for op in _OPERATORS if text.startswith(op, at)), None)
        if operator and not (operator in "<>" and text[at + 1:at + 2] == "("):
            at += len(operator)
            if operator in _REDIRECT:
                redirect = operator
                continue
            found.append(now)
            now = _Command(source=now if operator in ("|", "|&") else None)
            if operator == "\n":
                for command, mark, tabs in documents:
                    lines = text[at:].split("\n")
                    end = next((n for n, line in enumerate(lines) if (line.lstrip("\t") if tabs else line) == mark), len(lines))
                    command.stdin = "\n".join(lines[:end])
                    at = min(at + sum(len(line) + 1 for line in lines[:end + 1]), len(text))
                documents = []
        elif text[at].isspace():
            at += 1
        else:
            word, end = _word(text, at)
            at = max(end, at + 1)
            if redirect in ("<<", "<<-"):
                documents.append((now, word.text, redirect == "<<-"))
            elif redirect == "<<<":
                now.stdin = word.text
            elif not redirect:
                now.words.append(word)
            else:  # a file name; what is substituted into it still runs
                now.words.append(_Word("", word.inner))
            redirect = ""
    return [*found, now]


def programs(command: str, _depth: int = 0) -> set[str]:
    """The names of the programs a command starts, as far as its text shows them."""
    names: set[str] = set()
    if _depth > MAX_DEPTH:
        return names
    known: dict[str, str] = {}  # variables set in the script itself: ``C=curl; $C``

    def deeper(script: str) -> None:
        names.update(programs(script, _depth + 1))

    for simple in _commands(command):
        for word in simple.words:
            for script in word.inner:
                deeper(script)
        words = [w for w in simple.words if w.text or w.inner]
        while words:
            first = words.pop(0)
            text = known.get(first.text.strip("${}"), first.text) if first.text.startswith("$") else first.text
            if (match := re.fullmatch(r"(\w+)=(.*)", text, re.DOTALL)) or text in _KEYWORDS:
                if match:
                    known[match[1]] = match[2]
                elif text == "function" and words:
                    words.pop(0)  # its name
                continue
            if not text:  # the program's name is itself the output of a command: $(which curl)
                names.update(PurePosixPath(name).name for script in first.inner for name in script.split())
                break
            name = PurePosixPath(text.split()[0] if first.text.startswith("$") else text).name
            names.add(name)
            if name in _STARTERS:
                words = _started(name, words)
                continue
            if name == "eval":
                deeper(" ".join(w.text for w in words))
            elif name in _SHELLS:
                _read_shell(words, simple.reads(), deeper)
            elif name == "find":
                for n, word in enumerate(words):
                    if word.text in ("-exec", "-execdir", "-ok", "-okdir"):
                        deeper(" ".join(w.text for w in words[n + 1:] if w.text not in (";", "+", "{}")))
            elif name == "git" and "clone" in [w.text for w in words]:
                names.add("git clone")
            break
    return names


def _started(name: str, words: list[_Word]) -> list[_Word]:
    """The words from the program that this one starts."""
    takes_value = _STARTERS[name]
    while words and words[0].text.startswith("-"):
        option = words.pop(0).text
        if option == "--":
            break
        if len(option) == 2 and option[1] in takes_value and words:
            words.pop(0)
    if name in ("timeout", "gtimeout") and words:  # the duration
        words.pop(0)
    return words


def _read_shell(words: list[_Word], stdin: str, deeper) -> None:
    """``sh -c "script"`` and ``... | sh``; the words after a script file are only its arguments."""
    for n, word in enumerate(words):
        if re.fullmatch(r"-[a-z]*c[a-z]*", word.text):
            if n + 1 < len(words):
                deeper(words[n + 1].text)
            return
        if not word.text.startswith("-"):
            return
    deeper(stdin)
