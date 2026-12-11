# Copyright (C) 2023 - 2026 Ben Chapman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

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
