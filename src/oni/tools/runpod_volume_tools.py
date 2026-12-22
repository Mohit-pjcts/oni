"""RunPod network-volume storage through RunPod's S3-compatible API (separate credentials from the API key).

Needs, in Oni's .env: ``RUNPOD_S3_ACCESS_KEY_ID`` (``user_...``), ``RUNPOD_S3_SECRET_ACCESS_KEY`` (``rps_...``),
``RUNPOD_S3_DATACENTER`` (e.g. ``EUR-IS-1``; the endpoint is ``https://s3api-<datacenter>.runpod.io``, override with
``RUNPOD_S3_ENDPOINT``) and ``RUNPOD_NETWORK_VOLUME_ID`` (the S3 "bucket"). Use it to pull results, LoRAs and
models a pod wrote to the volume into the Media Library, and to push inputs or models up. Storage is billed by
RunPod per GB-month on the volume itself, not per call, so these calls never touch the spend Ledger; every tool
name starts with ``runpod_`` so the taint gate still asks on a tainted turn. Requires ``boto3`` (``.[runpod]``).
Never verified against a live volume: no S3 keys existed when this was written.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from oni.tools.context import ToolContext
from oni.tools.runpod_tools import _kind

MAX_BYTES = int(os.environ.get("RUNPOD_S3_MAX_MB", "500")) * 1_000_000
MAX_LIST = 100


def _client() -> tuple[Any, str]:
    """(boto3 S3 client, bucket) from the environment, or raises ValueError with what is missing."""
    names = ("RUNPOD_S3_ACCESS_KEY_ID", "RUNPOD_S3_SECRET_ACCESS_KEY", "RUNPOD_NETWORK_VOLUME_ID")
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    dc = os.environ.get("RUNPOD_S3_DATACENTER", "").strip()
    endpoint = os.environ.get("RUNPOD_S3_ENDPOINT", "").strip() or (f"https://s3api-{dc.lower()}.runpod.io" if dc else "")
    if not endpoint:
        missing.append("RUNPOD_S3_DATACENTER (or RUNPOD_S3_ENDPOINT)")
    if missing:
        raise ValueError("set these in Oni's .env: " + ", ".join(missing))
    try:
        import boto3
    except ImportError as exc:
        raise ValueError("boto3 is not installed (pip install -e '.[runpod]')") from exc
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name=dc or "us-east-1",
        aws_access_key_id=os.environ["RUNPOD_S3_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["RUNPOD_S3_SECRET_ACCESS_KEY"].strip(),
    )
    return client, os.environ["RUNPOD_NETWORK_VOLUME_ID"].strip()


def _safe_key(key: str) -> str:
    key = key.strip().lstrip("/")
    if not key or ".." in Path(key).parts:
        raise ValueError("give a file path on the volume, e.g. outputs/img_001.png (no '..').")
    return key


def register(server: MCPServer, ctx: ToolContext) -> None:
    def s3() -> tuple[Any, str]:
        return ctx.extras.get("runpod_s3") or _client()

    @server.tool()
    async def runpod_volume_ls(prefix: str = "") -> str:
        """List files on Mohit's RunPod network volume (S3), optionally under a folder prefix like `outputs/`.
        Shows up to 100 entries with sizes. Use before runpod_volume_get."""
        try:
            client, bucket = s3()
            resp = await asyncio.to_thread(client.list_objects_v2, Bucket=bucket, Prefix=prefix.lstrip("/"), MaxKeys=MAX_LIST)
        except Exception as exc:  # noqa: BLE001 - tool errors are data; boto3 is optional, so its types can't be named here
            return f"Error: {exc}"
        items = resp.get("Contents") or []
        if not items:
            return "No files under that prefix."
        lines = [f"- {o['Key']} ({o['Size'] / 1e6:.1f} MB)" for o in items]
        more = "\n(more exist; narrow the prefix)" if resp.get("IsTruncated") else ""
        return "\n".join(lines) + more

    @server.tool()
    async def runpod_volume_get(key: str, label: str = "") -> str:
        """Download one file from the RunPod volume into the Media Library (images, audio, video and .safetensors
        models are filed by kind) and return its local path. Refuses files over the size limit (500 MB default)."""
        try:
            key = _safe_key(key)
            client, bucket = s3()
            head = await asyncio.to_thread(client.head_object, Bucket=bucket, Key=key)
            if head["ContentLength"] > MAX_BYTES:
                return f"Error: {key} is {head['ContentLength'] / 1e6:.0f} MB, over the {MAX_BYTES / 1e6:.0f} MB limit."
            tmp = ctx.settings.data_dir / "scratch" / f"s3-{Path(key).name}"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(client.download_file, bucket, key, str(tmp))
            item = ctx.media.adopt(_kind(key), label or Path(key).stem, tmp, engine="runpod", source=f"s3://{bucket}/{key}")
            tmp.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - tool errors are data; boto3 is optional, so its types can't be named here
            return f"Error: {exc}"
        return f"Saved to the Media Library: {item.path}"

    @server.tool()
    async def runpod_volume_put(local_path: str, key: str) -> str:
        """Upload one local file (under Mohit's Media Library or Oni's scratch folder only) to the RunPod volume at
        `key`, e.g. training images or a model a pod will use. Overwrites an existing file at that key."""
        try:
            key = _safe_key(key)
            src = Path(local_path).expanduser().resolve()
            allowed = [ctx.settings.media_dir.resolve(), (ctx.settings.data_dir / "scratch").resolve()]
            if not any(src.is_relative_to(a) for a in allowed) or not src.is_file():
                return "Error: only existing files inside the Media Library or Oni's scratch folder can be uploaded."
            if src.stat().st_size > MAX_BYTES:
                return f"Error: file is over the {MAX_BYTES / 1e6:.0f} MB limit."
            client, bucket = s3()
            await asyncio.to_thread(client.upload_file, str(src), bucket, key)
        except Exception as exc:  # noqa: BLE001 - tool errors are data; boto3 is optional, so its types can't be named here
            return f"Error: {exc}"
        return f"Uploaded {src.name} to the volume as {key}."
