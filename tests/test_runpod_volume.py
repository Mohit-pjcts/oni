from pathlib import Path

import pytest

from oni.tools import runpod_volume_tools as rv
from oni.tools.server import build_server

from .test_tools import call, make_ctx


class FakeS3:
    def __init__(self, files):
        self.files, self.uploaded = files, []

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        c = [{"Key": k, "Size": len(v)} for k, v in self.files.items() if k.startswith(Prefix)]
        return {"Contents": c, "IsTruncated": False}

    def head_object(self, Bucket, Key):
        return {"ContentLength": len(self.files[Key])}

    def download_file(self, bucket, key, dest):
        Path(dest).write_bytes(self.files[key])

    def upload_file(self, src, bucket, key):
        self.uploaded.append((src, bucket, key))


async def server(tmp_path, monkeypatch, files):
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    fake = FakeS3(files)
    ctx.extras["runpod_s3"] = (fake, "vol123")
    return build_server(ctx), ctx, fake


async def test_ls_get_into_media_library(tmp_path, monkeypatch):
    srv, ctx, _ = await server(tmp_path, monkeypatch, {"outputs/a.png": b"\x89PNG", "models/x.safetensors": b"w"})
    assert "outputs/a.png" in await call(srv, "runpod_volume_ls", prefix="outputs/") and "x.safetensors" not in await call(srv, "runpod_volume_ls", prefix="outputs/")
    out = await call(srv, "runpod_volume_get", key="outputs/a.png", label="render")
    assert "Media Library" in out and ctx.media.list("image")[0].meta["source"] == "s3://vol123/outputs/a.png"
    assert ctx.media.list("image")[0].path.read_bytes() == b"\x89PNG"


async def test_traversal_size_limit_and_upload_confinement(tmp_path, monkeypatch):
    srv, ctx, fake = await server(tmp_path, monkeypatch, {"big.bin": b"x" * 10})
    assert "no '..'" in await call(srv, "runpod_volume_get", key="../etc/passwd")
    monkeypatch.setattr(rv, "MAX_BYTES", 5)
    assert "over the" in await call(srv, "runpod_volume_get", key="big.bin")
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    assert "only existing files inside" in await call(srv, "runpod_volume_put", local_path=str(outside), key="in/x.txt")
    ctx.settings.media_dir.mkdir(parents=True, exist_ok=True)
    ok = ctx.settings.media_dir / "train.png"
    ok.write_bytes(b"1")
    assert "Uploaded train.png" in await call(srv, "runpod_volume_put", local_path=str(ok), key="/in/train.png")
    assert fake.uploaded[0][2] == "in/train.png"


def test_missing_credentials_name_what_to_set(monkeypatch):
    for k in ("RUNPOD_S3_ACCESS_KEY_ID", "RUNPOD_S3_SECRET_ACCESS_KEY", "RUNPOD_NETWORK_VOLUME_ID", "RUNPOD_S3_DATACENTER", "RUNPOD_S3_ENDPOINT"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ValueError, match="RUNPOD_S3_ACCESS_KEY_ID.*RUNPOD_S3_DATACENTER"):
        rv._client()


async def test_errors_come_back_as_data(tmp_path, monkeypatch):
    for k in ("RUNPOD_S3_ACCESS_KEY_ID", "RUNPOD_S3_SECRET_ACCESS_KEY", "RUNPOD_NETWORK_VOLUME_ID"):
        monkeypatch.delenv(k, raising=False)
    ctx, _ = make_ctx(tmp_path, monkeypatch=monkeypatch)
    assert (await call(build_server(ctx), "runpod_volume_ls")).startswith("Error: set these in Oni's .env")
