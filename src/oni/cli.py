"""The `oni` command: terminal chat client, the Claude Code launcher, and hook entry points."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import httpx

from oni.client import OniClient
from oni.config import get_settings
from oni.events import Event

DIM, RESET, YELLOW, RED = "\033[2m", "\033[0m", "\033[33m", "\033[31m"


def render(event: Event, out=sys.stdout) -> None:
    """Print one event. Text is plain; everything else is dim or coloured so answers stand out."""
    d = event.data
    if event.type == "text" and not d.get("agent"):
        print(d["text"], file=out)
    elif event.type == "tool_use":
        who = f" [{d['agent'][:6]}]" if d.get("agent") else ""
        print(f"{DIM}› {d['name']}{who} {str(d.get('input'))[:100]}{RESET}", file=out)
    elif event.type == "taint":
        print(f"{YELLOW}⚠ tainted turn: {d['reason']}. Sends, spend and shell now ask first.{RESET}", file=out)
    elif event.type == "usage" and (d.get("five_hour") or 0) >= 0.7:
        print(f"{YELLOW}usage: {d['five_hour']:.0%} of the 5-hour window used{RESET}", file=out)
    elif event.type == "error":
        print(f"{RED}error ({d.get('kind')}): {d.get('message')}{RESET}", file=out)


async def chat(url: str, space: str | None, model: str | None) -> int:
    client = OniClient(url)
    try:
        await client.health()
    except httpx.HTTPError:
        print(f"Can't reach the Oni backend at {url}. Start it with `oni-server`.", file=sys.stderr)
        return 1
    print(f"{DIM}Stream · /quit to exit · Ctrl-C stops a running turn{RESET}")
    loop = asyncio.get_running_loop()
    try:
        while True:
            try:
                prompt = (await loop.run_in_executor(None, input, "you › ")).strip()
            except EOFError:
                break
            if prompt in {"/quit", "/exit"}:
                break
            if not prompt:
                continue
            try:
                message_id = None
                async for event in client.stream_turn(prompt, model, space):
                    if event.type == "submitted":
                        message_id = event.data["message_id"]
                        print(f"{DIM}→ {event.data['space']}{RESET}")
                    render(event)
                    if event.type == "approval_request":
                        d = event.data
                        print(f"{YELLOW}Approve {d['tool']}? {d['reason']}\n  {str(d['input'])[:200]}{RESET}")
                        ans = (await loop.run_in_executor(None, input, "approve? [y/N] ")).strip().lower()
                        await client.answer(d["id"], ans in {"y", "yes"})
            except (KeyboardInterrupt, asyncio.CancelledError):
                if message_id is not None:
                    await client.stop_message(message_id)
                print(f"{DIM}stopped{RESET}")
            except (RuntimeError, httpx.HTTPError) as exc:
                print(f"{RED}{exc}{RESET}")
    finally:
        await client.close()
    return 0


async def show(url: str, what: str) -> int:
    client = OniClient(url)
    try:
        if what == "health":
            h = await client.health()
            u = h["usage"]
            print(f"engine {h['engine']} · active turns {len(h['active_turns'])} · "
                  f"5h {u['five_hour']} · 7d {u['seven_day']} · {u['status']}")
        else:
            for t in await client.threads():
                print(f"{t['id']}  {'●' if t['running'] else ' '} {t['title']}")
    except httpx.HTTPError:
        print(f"Can't reach the Oni backend at {url}.", file=sys.stderr)
        return 1
    finally:
        await client.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="oni", description="Oni: your personal assistant.")
    p.add_argument("--url", help="Override the configured backend URL")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chat", help="chat with Oni in the terminal (via the backend)")
    c.add_argument("--space", help="pin messages to a Space")
    c.add_argument("--model", help="model alias, e.g. sonnet or haiku")
    sub.add_parser("threads", help="list threads")
    sub.add_parser("health", help="backend status and subscription usage")
    ln = sub.add_parser("launch", help="open Claude Code with the Oni kit (tools, persona, taint gate)")
    ln.add_argument("--model")
    ln.add_argument("rest", nargs=argparse.REMAINDER, help="extra args passed to claude")
    h = sub.add_parser("hook", help="(internal) Claude Code hook entry point")
    h.add_argument("kind", choices=["pre", "post"])
    args = p.parse_args(argv)

    if args.cmd == "hook":
        from oni.launcher import hook_main

        return hook_main(args.kind)
    if args.cmd == "launch":
        from oni.launcher import build_command

        cmd, changes = build_command(args.model, [a for a in args.rest if a != "--"])
        # Remove (not blank) the billing-forcing keys so the child falls back to the subscription login.
        child_env = {k: v for k, v in (os.environ | changes).items() if v or k not in changes}
        os.execvpe(cmd[0], cmd, child_env)
    if args.url is None:
        s = get_settings()
        args.url = f"http://{s.server_host}:{s.server_port}"
    if args.cmd == "chat":
        return asyncio.run(chat(args.url, args.space, args.model))
    return asyncio.run(show(args.url, args.cmd))


if __name__ == "__main__":
    sys.exit(main())
