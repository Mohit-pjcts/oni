"""Optional Langfuse tracing (PLAN decision 5). Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set
and the optional extra is installed (``pip install -e '.[tracing]'``: langfuse + the OpenInference Claude Agent
SDK instrumentor). Never required, never fatal: any failure is logged and Oni runs untraced.

NOT verified end to end: no Langfuse keys exist in this repo's environment, so this has only been exercised for
its off / missing-package paths (tests/test_tracing.py)."""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)


def setup() -> bool:
    """Instrument the Claude Agent SDK and send spans to Langfuse. Returns True if tracing is on."""
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return False
    try:
        from langfuse import get_client
        from openinference.instrumentation.claude_agent_sdk import ClaudeAgentSDKInstrumentor
    except ImportError as exc:
        log.warning("Langfuse keys are set but tracing packages are missing (%s); install the 'tracing' extra", exc)
        return False
    try:
        client = get_client()
        if not client.auth_check():
            log.warning("Langfuse auth check failed; running untraced")
            return False
        ClaudeAgentSDKInstrumentor().instrument()
    except Exception:
        log.exception("could not start Langfuse tracing; running untraced")
        return False
    log.info("Langfuse tracing on")
    return True
