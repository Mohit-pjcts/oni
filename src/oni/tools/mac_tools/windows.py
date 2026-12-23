"""Closing a window and finding an open browser tab, which neither the sandboxed shell nor a background agent can do."""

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


# The tab words belong to Chromium's dictionary, so the script borrows Brave's; Chrome answers to the same ones.
_SHOW_TAB = """on run argv
    set appName to item 1 of argv
    set wanted to item 2 of argv
    if application appName is not running then return appName & " is not running."
    using terms from application "Brave Browser"
        tell application appName
            set matched to {}
            set listed to ""
            repeat with i from 1 to count of windows
                repeat with j from 1 to count of tabs of window i
                    set t to title of tab j of window i
                    set u to URL of tab j of window i
                    if wanted is "" then
                        set listed to listed & linefeed & "- " & t & " | " & u
                    else if t contains wanted or u contains wanted then
                        set listed to listed & linefeed & "- " & t & " | " & u
                        set end of matched to {i, j}
                    end if
                end repeat
            end repeat
            if wanted is "" then return "Open tabs:" & listed
            if (count of matched) is 0 then return "No open tab matches."
            set {i, j} to item 1 of matched
            set shown to title of tab j of window i
            set active tab index of window i to j
            set index of window i to 1
            activate
            return "Now showing: " & shown & linefeed & "All matching tabs:" & listed
        end tell
    end using terms from
end run"""

TAB_BROWSERS = ("Brave Browser", "Google Chrome")


def show_tab(query: str = "", app: str = "Brave Browser") -> str:
    """Find an already open browser tab and bring it to the front, even from another desktop ("find my One Piece tab").
    Use this, not backstage, to search, list or switch open tabs.

    Args:
        query: Part of the tab's title or address. Empty only lists the open tabs.
        app: "Brave Browser" or "Google Chrome".
    """
    if app not in TAB_BROWSERS:
        return f"Error: tabs can only be searched in {' or '.join(TAB_BROWSERS)}."
    return run_osascript(_SHOW_TAB, [app, query.strip()])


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
