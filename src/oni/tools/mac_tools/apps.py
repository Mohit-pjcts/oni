"""Opening an app or a web page, and Apple's Shortcuts.

``open_url_in_brave`` only opens a page: no clicking, typing or reading. It asks for no click, by an explicit decision.
"""

from __future__ import annotations

import subprocess

from oni.tools.mac_tools.commands import TIMEOUT_SECONDS, open_with, run


def open_app(name: str) -> str:
    """Open (launch or bring to front) a macOS application by name.

    Args:
        name: The application's name, e.g. "Safari" or "Music".
    """
    if "/" in name:  # a path could be a program the model has just made, and it would run outside Oni's sandbox
        return "Error: give the name of an installed app, not a path."
    return open_with("-a", name, opened=f"Opened '{name}'", failed=f"could not open '{name}'")


def open_url_in_brave(url: str) -> str:
    """Open a URL in Brave Browser — opens/navigates only, no clicking,
    typing, form-filling, or scraping.

    Args:
        url: The URL to open, including scheme (e.g. 'https://example.com').
    """
    return open_with("-a", "Brave Browser", url, opened=f"Opened in Brave: {url}", failed=f"could not open '{url}' in Brave")


# There is no scriptable way to author a Shortcut's actual logic — the
# `shortcuts` CLI only supports list/run/view, and the create-shortcut URL
# scheme does NOT accept a name (or any other) parameter: confirmed
# empirically (not assumed from docs) by opening it with `?name=...` and
# visually checking the editor — it comes up with a blank "Title"
# placeholder regardless. So create_shortcut only ever opens a blank editor
# for the user to build and save themselves; it can't pre-fill anything or
# finish the job unattended, which is also why it's ungated (same reasoning
# as open_app — nothing real exists until the user manually completes it).


def create_shortcut() -> str:
    """Open the Shortcuts app's editor to start creating a new Shortcut.
    This only opens a blank editor — you cannot pre-fill a name or actions,
    and the user must build and save it themselves; nothing is created
    automatically."""
    return open_with(
        "shortcuts://create-shortcut",
        opened="Opened a blank Shortcut in the Shortcuts editor — name it and add actions yourself, then save it.",
        failed="could not open the Shortcuts editor",
    )


def run_shortcut(name: str) -> str:
    """Run a named macOS Shortcut. Mohit is asked to approve this, with the exact details shown, before it runs.

    Args:
        name: The exact name of the Shortcut to run, as it appears in the
            Shortcuts app.
    """
    try:
        result = run(["shortcuts", "run", name])
    except subprocess.TimeoutExpired:
        return f"Error: shortcut timed out after {TIMEOUT_SECONDS}s"
    except FileNotFoundError:
        return "Error: 'shortcuts' CLI not found (requires macOS 12+)"

    if result.returncode != 0:
        return f"Error: shortcut '{name}' failed: {result.stderr.strip()}"
    return result.stdout.strip() or f"Ran shortcut: {name}"
