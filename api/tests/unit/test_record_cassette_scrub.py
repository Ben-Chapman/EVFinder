"""scripts/record_cassette.py scrubber keeps opaque pagination cursors but still drops secrets."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

_RECORDER_PATH = Path(__file__).resolve().parents[3] / "scripts" / "record_cassette.py"


def _load_recorder_module() -> Any:
    spec = importlib.util.spec_from_file_location("record_cassette_scrub_mod", _RECORDER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_scrub_keeps_next_page_token_but_drops_secret_keys_containing_token() -> None:
    rec = _load_recorder_module()
    scrubbed = rec.scrub_payload(
        {
            "data": {
                "count": 57,
                "pagination": {
                    "size": 20,
                    "nextPageToken": "opaque-cursor-abc123",
                    "pageToken": "other-cursor",
                },
                "hits": [{"id": "1GT4EBDD5TU601848"}],
                "accessToken": "secret-access",
                "refresh_token": "secret-refresh",
                "token": "secret-bare",
                "authorization": "Bearer abc",
            }
        }
    )
    data = scrubbed["data"]
    assert data["pagination"] == {"size": 20, "nextPageToken": "opaque-cursor-abc123"}
    assert data["hits"] == [{"id": "1GT4EBDD5TU601848"}]
    for secret_key in ("accessToken", "refresh_token", "token", "authorization"):
        assert secret_key not in data
