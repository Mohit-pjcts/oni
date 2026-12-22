"""Apple's Music app: play, pause, skip, and find a song or a playlist."""

from __future__ import annotations

from oni.tools.mac_tools.commands import run_osascript

_MUSIC_PLAY = 'tell application "Music" to play'
_MUSIC_PAUSE = 'tell application "Music" to pause'
_MUSIC_NEXT = 'tell application "Music" to next track'
_MUSIC_PREVIOUS = 'tell application "Music" to previous track'
_MUSIC_NOW_PLAYING = """
tell application "Music"
    if player state is playing or player state is paused then
        return (name of current track) & " — " & (artist of current track) & " (" & (player state as text) & ")"
    else
        return "Nothing playing"
    end if
end tell
"""


def music_play() -> str:
    """Resume/play the current track in Music.app."""
    return run_osascript(_MUSIC_PLAY)


def music_pause() -> str:
    """Pause playback in Music.app."""
    return run_osascript(_MUSIC_PAUSE)


def music_next_track() -> str:
    """Skip to the next track in Music.app."""
    return run_osascript(_MUSIC_NEXT)


def music_previous_track() -> str:
    """Go back to the previous track in Music.app."""
    return run_osascript(_MUSIC_PREVIOUS)


def music_now_playing() -> str:
    """Report the currently playing (or paused) track in Music.app."""
    return run_osascript(_MUSIC_NOW_PLAYING)


_MUSIC_PLAY_SONG = """
on run argv
    set songName to item 1 of argv
    set artistName to item 2 of argv
    tell application "Music"
        if artistName is "" then
            set theTracks to (every track of library playlist 1 whose name contains songName)
        else
            set theTracks to (every track of library playlist 1 whose name contains songName and artist contains artistName)
        end if
        if (count of theTracks) is 0 then
            return "No match found for: " & songName
        end if
        set theTrack to item 1 of theTracks
        play theTrack
        return "Playing: " & (name of theTrack) & " — " & (artist of theTrack)
    end tell
end run
"""

_MUSIC_PLAY_PLAYLIST = """
on run argv
    set playlistName to item 1 of argv
    tell application "Music"
        if not (exists playlist playlistName) then
            return "No playlist found named: " & playlistName
        end if
        play playlist playlistName
        return "Playing playlist: " & playlistName
    end tell
end run
"""


def music_play_song(song: str, artist: str = "") -> str:
    """Search the Music library for a song by name (optionally narrowed by
    artist) and play the first match.

    Args:
        song: Song title, or a substring of it, to search for.
        artist: Optional artist name to narrow the search.
    """
    return run_osascript(_MUSIC_PLAY_SONG, [song, artist])


def music_play_playlist(name: str) -> str:
    """Play a playlist in Music.app by its exact name.

    Args:
        name: The playlist's exact name, as it appears in Music.app.
    """
    return run_osascript(_MUSIC_PLAY_PLAYLIST, [name])
