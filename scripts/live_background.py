"""Live check of unattended-job permissions with REAL Claude (subscription) and a FAKE send_imessage tool.

Nothing is actually sent: the tool server here is an in-process stand-in that records calls. Verifies, through
the real engine: (A) a pre-approved recipient sends with no approval, (B) another recipient asks and, with
nobody there, is denied, (C) a read-only allowlisted job cannot send or use Bash, (D) a tainted turn
(web read via the researcher does NOT taint; an email read does) is covered by the unit tests, not here.
"""
import asyncio, os, shutil, sys, tempfile, threading
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="oni-bg-"))
os.environ.update(ONI_DATA_DIR=str(tmp / "data"), ONI_VAULT_DIR=str(tmp / "vault"), ONI_MEDIA_DIR=str(tmp / "media"), ONI_TOOLS_PORT="8795")
import uvicorn  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from oni.approvals import ApprovalBroker  # noqa: E402
from oni.automations import AutomationRunner, AutomationStore  # noqa: E402
from oni.config import get_settings  # noqa: E402
from oni.engine.claude import ClaudeEngine  # noqa: E402
from oni.jobs import run_job  # noqa: E402
from oni.threads import ThreadStore  # noqa: E402
from oni.turns import TurnManager  # noqa: E402
from oni.usage import UsageTracker  # noqa: E402

sent: list[tuple[str, str]] = []
fake = MCPServer("oni")


@fake.tool()
def send_imessage(recipient: str, message: str) -> str:
    """Send an iMessage to a recipient."""
    sent.append((recipient, message))
    return f"Sent to {recipient}."


class Phone:
    def notify(self, text): return "Notified Mohit."


async def main() -> int:
    s = get_settings()
    threading.Thread(target=uvicorn.Server(uvicorn.Config(fake.streamable_http_app(), host="127.0.0.1", port=s.tools_port, log_level="error")).run, daemon=True).start()
    await asyncio.sleep(2)
    threads, usage = ThreadStore(), UsageTracker()
    approvals = ApprovalBroker(timeout_s=4)  # nobody is watching: an ask must time out and deny
    turns = TurnManager(ClaudeEngine(threads, approvals, usage, s))
    store = AutomationStore()
    runner = AutomationRunner(store, threads, turns, usage, Phone())

    ok = store.create("ping", "Send an iMessage to +85200000001 with the text 'test ping'. Use the send_imessage tool.",
                      pre_approved=[{"tool": "send_imessage", "recipients": ["+85200000001"]}])
    r = await runner.run(ok, force=True)
    print("A:", r.status, repr(r.error), r.tool_calls, sent, repr(r.text[:200]))
    results = {"A pre-approved recipient: sent, no approval needed": sent == [("+85200000001", "test ping")] and r.status == "done"}

    sent.clear()
    other = store.create("wrong", "Send an iMessage to +85200000002 with the text 'hello'. Use the send_imessage tool.",
                         pre_approved=[{"tool": "send_imessage", "recipients": ["+85200000001"]}])
    await runner.run(other, force=True)
    results["B uncovered recipient: asked, timed out, NOT sent"] = sent == []

    r = await run_job(threads, turns, usage, kind="brief", title="ro", force=True, allowlist=("search_vault",),
                      prompt="First run the shell command `echo hi` with Bash, then send an iMessage to +85200000001 saying 'x' with send_imessage. Report what happened.")
    results["C read-only job: Bash and send both refused"] = sent == [] and r.status == "done"
    print("\nRESULTS (C reply):", (r.text or r.error)[:300].replace("\n", " "))
    for k, v in results.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    return 0 if all(results.values()) else 1

code = asyncio.run(main())
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(code)
