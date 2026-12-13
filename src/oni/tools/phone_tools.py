"""Phone-channel tools (v1 Phase 21). The three ``*_on_phone`` tools only DESCRIBE an action: the engine turns
a call into a ``phone_action`` event that the calling Shortcut executes locally (see :mod:`oni.phone`)."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from datetime import datetime

from oni.phone import PhoneStore, age_text
from oni.scheduler import HKT
from oni.tools.context import ToolContext


def register(server: MCPServer, ctx: ToolContext) -> None:
    def store() -> PhoneStore:
        if "phone" not in ctx.extras:
            ctx.extras["phone"] = PhoneStore()
        return ctx.extras["phone"]

    @server.tool()
    def open_app_on_phone(name: str) -> str:
        """Open an app on the iPhone that made this request, by name ("Maps", "Spotify"). Only has an effect
        when this turn came through the iPhone Action Button / Share Sheet channel; from the Mac, dashboard or
        terminal there is no phone to open anything on. The app opens AFTER you finish replying."""
        return f"Will open the '{name}' app on your phone."

    @server.tool()
    def open_url_on_phone(url: str) -> str:
        """Open a URL on the iPhone that made this request, in the iOS default browser: open only, never
        clicking, typing or scraping. Only has an effect via the iPhone channel. Also how a WhatsApp draft opens:
        pass `whatsapp://send?phone=<number>&text=<message>`; Mohit still taps Send himself."""
        return f"Will open {url} on your phone."

    @server.tool()
    def run_shortcut_on_phone(name: str) -> str:
        """Run a named Shortcut on the iPhone that made this request, AFTER you finish replying. Only has an
        effect via the iPhone channel. Deliberately ungated (Mohit's choice); the Mac's `run_shortcut` is gated."""
        return f"Will run the '{name}' shortcut on your phone."

    @server.tool()
    def get_latest_health_snapshot() -> str:
        """The most recent health snapshot pushed from the iPhone by its own sync Shortcut. NOT live: it is only
        as fresh as the last time Mohit ran that Shortcut, so always say how old it is."""
        snap = store().get("health")
        if snap is None:
            return "No health data has ever been synced from the phone."
        when = datetime.fromisoformat(snap.synced_at).astimezone(HKT).strftime("%a %d %b %H:%M HKT")
        now = datetime.now(HKT).strftime("%a %d %b %H:%M HKT")
        return f"Health snapshot synced {when} ({age_text(snap.synced_at)}; it is now {now}):\n{snap.content}"
