"""Closing a window and finding an open browser tab, which neither the sandboxed shell nor a background agent can do."""

from __future__ import annotations

import subprocess

from oni.tools.mac_tools.commands import TIMED_OUT, run, run_osascript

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

# Closing a window's only tab closes the window, so that one gets an empty tab first.
_CLOSE_TAB = """on run argv
    set appName to item 1 of argv
    set wanted to item 2 of argv
    if application appName is not running then return appName & " is not running."
    using terms from application "Brave Browser"
        tell application appName
            if (count of windows) is 0 then return appName & " has no open window."
            set matched to {}
            set listed to ""
            repeat with i from 1 to count of windows
                repeat with j from 1 to count of tabs of window i
                    set t to title of tab j of window i
                    set u to URL of tab j of window i
                    set listed to listed & linefeed & "- " & t & " | " & u
                    if wanted is not "" and (t contains wanted or u contains wanted) then set end of matched to {i, j}
                end repeat
            end repeat
            if wanted is "" then set matched to {{1, active tab index of window 1}}
            if (count of matched) is not 1 then return "Nothing closed: " & (count of matched) & " tabs match. Open tabs:" & listed
            set {i, j} to item 1 of matched
            set closedName to title of tab j of window i
            if (count of tabs of window i) is 1 then make new tab at end of tabs of window i
            close tab j of window i
            return "Closed tab: " & closedName
        end tell
    end using terms from
end run"""


def close_tab(query: str = "", app: str = "Brave Browser") -> str:
    """Close one browser tab and keep its window ("close this tab", "close the YouTube tab"). Use this, not close_window
    or backstage, whenever a tab is meant.

    Args:
        query: Part of the tab's title or address. Empty closes the front window's current tab.
            If none or several match, nothing is closed and the open tabs are listed.
        app: "Brave Browser" or "Google Chrome".
    """
    if app not in TAB_BROWSERS:
        return f"Error: tabs can only be closed in {' or '.join(TAB_BROWSERS)}."
    return run_osascript(_CLOSE_TAB, [app, query.strip()])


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


# A video player in another site's frame shows no controls to Stage and only goes full screen for a real click, so this
# double-clicks the front tab. A click could also press a button on Oni's own page, so local and Oni pages are refused.
_DOUBLE_CLICK_VIDEO = """function run(argv) {
    ObjC.import('CoreGraphics');
    var app = Application(argv[0]);
    if (!app.running()) return argv[0] + ' is not running.';
    app.activate();
    delay(0.6);
    var win = app.windows[0], tab = win.activeTab, url = tab.url(), title = tab.title();
    var host = (url.match(/^https?:\\/\\/([^\\/?#:@]+)(?::\\d+)?(?:[\\/?#]|$)/i) || [])[1];
    if (!host || /^(localhost|[\\d.]+|.*\\.local|.*\\.localhost|.*\\.ts\\.net)$/i.test(host) || /\\boni\\b/i.test(title))
        return 'Error: not clicking on this page: ' + url;
    if (url.indexOf(argv[1]) < 0) return 'Error: the front tab is not that page, it is ' + url;
    // The bridge does not declare this one by itself: unbound, calling it throws.
    ObjC.bindFunction('CGPreflightPostEventAccess', ['bool', []]);
    if (!$.CGPreflightPostEventAccess()) return 'Error: macOS does not let Oni click (Accessibility permission).';
    var r = win.bounds();
    var point = {x: r.x + r.width * Number(argv[2]), y: r.y + r.height * Number(argv[3])};
    function send(type, count) {
        var e = $.CGEventCreateMouseEvent($(), type, point, 0);
        $.CGEventSetIntegerValueField(e, 1, count);
        $.CGEventPost(0, e);
        delay(0.05);
    }
    send(5, 0);
    delay(0.3);
    send(1, 1); send(2, 1);
    if (argv[4] === '1') return 'Clicked the video on ' + title + '. Take two screenshots to see whether it is paused.';
    send(1, 2); send(2, 2);
    return'Double-clicked the video on ' + title + '. Take a screenshot to see whether it is full screen.';
}"""


def double_click_video(page: str, x: float, y: float, app: str = "Brave Browser") -> str:
    """Double-click a video in the front browser tab to make it full screen (or to leave full screen). For a player whose
    controls backstage cannot reach. Bring the tab to the front with show_tab first, and check with a screenshot after.

    Args:
        page: Part of the front tab's address, e.g. "youtube.com/watch". Nothing is clicked if it is another page.
        x: Where the middle of the video is, as a fraction of the window's width in a screenshot (0 to 1).
        y: The same as a fraction of the window's height (0 to 1).
        app: "Brave Browser" or "Google Chrome".
    """
    return _click_front_video(page, x, y, app, 2)


def click_video(page: str, x: float, y: float, app: str = "Brave Browser") -> str:
    """Click a video once in the front browser tab to pause or play it ("pause this video"). It uses the window that is
    already open, so use this, not backstage, which may open a new window. It toggles: screenshot first to see whether
    the video is playing, and check again after.

    Args:
        page: Part of the front tab's address, e.g. "youtube.com/watch". Nothing is clicked if it is another page.
        x: Where the middle of the video is, as a fraction of the window's width in a screenshot (0 to 1).
        y: The same as a fraction of the window's height (0 to 1).
        app: "Brave Browser" or "Google Chrome".
    """
    return _click_front_video(page, x, y, app, 1)


def _click_front_video(page: str, x: float, y: float, app: str, clicks: int) -> str:
    if app not in TAB_BROWSERS:
        return f"Error: videos can only be clicked in {' or '.join(TAB_BROWSERS)}."
    # Below the toolbar and inside the window only, so the click cannot land on the browser's own buttons.
    if not page.strip() or not (0 < x < 1 and 0.12 < y < 1):
        return "Error: give part of the page's address, and a point inside the page (0 < x < 1, 0.12 < y < 1)."
    try:
        result = run(["osascript", "-l", "JavaScript", "-e", _DOUBLE_CLICK_VIDEO, app, page.strip(), str(x), str(y), str(clicks)])
    except subprocess.TimeoutExpired:
        return TIMED_OUT
    if result.returncode != 0:
        return f"Error: {result.stderr.strip() or 'osascript failed'}"
    return result.stdout.strip()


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
