"""The search models come from this Mac; the network is asked only for one that is not here."""

from __future__ import annotations

from typing import Any

import pytest

from oni.vault.embed import from_disk


def test_a_model_on_this_mac_is_loaded_without_the_network() -> None:
    calls: list[dict[str, Any]] = []

    def make(name: str, **options: Any) -> str:
        calls.append(options)
        return name

    assert from_disk(make, "some/model", max_length=512) == "some/model"
    assert calls == [{"local_files_only": True, "max_length": 512}]


@pytest.mark.parametrize("missing", [OSError, ValueError])
def test_a_model_that_is_missing_is_downloaded(missing: type[Exception]) -> None:
    def make(name: str, **options: Any) -> str:
        if options.get("local_files_only"):
            raise missing("not in the cache")
        return f"downloaded {name}"

    assert from_disk(make, "some/model") == "downloaded some/model"
