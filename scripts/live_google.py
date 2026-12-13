"""Read-only live check of the Gmail/Calendar bridge (labels, calendars, current time; no email content)."""
import asyncio

from oni.config import get_settings
from oni.tools.google_tools import McpBridge

get_settings()  # loads .env
b = McpBridge()


async def main():
    print("gmail labels  :", (await b.call("gmail", "list_email_labels", {}))[:160])
    print("calendar now  :", (await b.call("calendar", "get-current-time", {}))[:160])
    print("calendar list :", (await b.call("calendar", "list-calendars", {}))[:200])


asyncio.run(main())
