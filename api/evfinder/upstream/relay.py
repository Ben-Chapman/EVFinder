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

"""Our Cloudflare Worker relay (relay/upstream-relay) for makes that refuse Google Cloud egress.

GM, Honda and Nissan answer ``403`` to Cloud Run (§9 Q41, Q43). An adapter given an
``UpstreamRelay`` swaps the manufacturer origin for ``f"{relay.url}/<route prefix>"`` and adds
``RELAY_KEY_HEADER: relay.key``; the Worker checks the key, never forwards it, and relays only
its fixed routes. Without a relay the adapter calls the manufacturer directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from evfinder.settings import Settings

RELAY_KEY_HEADER = "X-EVF-Relay-Key"


@dataclass(frozen=True, slots=True)
class UpstreamRelay:
    """Relay origin (no trailing slash) and the key the Worker requires."""

    url: str
    key: str = field(repr=False)

    def __post_init__(self) -> None:
        # Adapters append route paths; a trailing slash would make //paths the Worker 404s.
        object.__setattr__(self, "url", self.url.rstrip("/"))

    @classmethod
    def from_settings(cls, cfg: Settings) -> UpstreamRelay | None:
        if cfg.relay_url is None or cfg.relay_key is None:
            return None
        return cls(url=cfg.relay_url, key=cfg.relay_key.get_secret_value())
