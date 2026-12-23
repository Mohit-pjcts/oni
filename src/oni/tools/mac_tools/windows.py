"""Closing one window of a Mac app, which neither the sandboxed shell nor a background agent can do."""

from __future__ import annotations

from oni.tools.mac_tools.commands import run_osascript

# Window 1 is the front one. Every argument arrives as argv, and an app that is not running is not started just to be closed.
_CLOSE_WINDOW = """on run argv
    set appName to item 1 of argv
    set wanted to item 2 of argv
    if application appName is not running then return appName & " is not running."
    tell application appName
        if (count of windows) is 0 then return appName & " has no open window."
        set found to {}
        set listed to ""
        repeat with i from 1 to count of windows
            set t to name of window i
            set listed to listed & linefeed & "- " & t
            if wanted is not "" and t contains wanted then set end of found to i
        end repeat
        if wanted is "" then set found to {1}
        if (count of found) is not 1 then return "Nothing closed: " & (count of found) & " windows match. Open windows, front first:" & listed
        set target to window (item 1 of found)
        set closedName to name of target
        close target
        return "Closed: " & closedName
    end tell
end run"""


def close_window(app: str, title: str = "") -> str:
    """Close one window of a Mac app, with all its tabs ("close this window"). Use this, not the shell or backstage.

    Args:
        app: The application's name, e.g. "Brave Browser".
        title: Part of the window's title, for any window but the front one. Empty closes the front window.
            If none or several match, nothing is closed and the open windows are listed, front first.
    """
    if "/" in app:  # as in open_app: a path could be a program the model has just made
        return "Error: give the name of an installed app, not a path."
    return run_osascript(_CLOSE_WINDOW, [app, title.strip()])
