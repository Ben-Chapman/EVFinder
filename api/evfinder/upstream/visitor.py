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

"""Request-scoped visitor User-Agent (UPS-002, §9 Q42).

The API binds the searching visitor's ``User-Agent`` for the duration of an incoming request.
The upstream transport reads it only for requests whose adapter declared
``TermsPolicy.forward_user_agent`` (``UpstreamRequest.forward_user_agent``). Nothing else from
the visitor (IP, cookies, other headers) is ever carried. Requests with no visitor behind them
(warm-up, background refresh, probes, cassette recording) see ``None`` and the transport sends
the configured desktop browser UA instead.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# Current desktop Chrome on Windows; overridden by EVF_BROWSER_USER_AGENT.
DEFAULT_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36"
)
MAX_USER_AGENT_LENGTH = 512
# Printable ASCII and inner spaces only: a value httpx2 can send as-is and no header injection.
_SENDABLE_UA_RE = re.compile(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?")

_visitor_user_agent: ContextVar[str | None] = ContextVar("visitor_user_agent", default=None)


def sendable_user_agent(raw: str | None) -> str | None:
    """Return ``raw`` stripped when it is a sendable UA of bounded length, else ``None``."""
    if raw is None:
        return None
    value = raw.strip(" \t")  # RFC 9110 optional whitespace; other edge characters reject.
    if len(value) > MAX_USER_AGENT_LENGTH or not _SENDABLE_UA_RE.fullmatch(value):
        return None
    return value


def visitor_user_agent() -> str | None:
    """The bound visitor's UA, or ``None`` when no visitor is behind the current task."""
    return _visitor_user_agent.get()


@contextmanager
def bind_visitor_user_agent(raw: str | None) -> Iterator[None]:
    """Bind the visitor's UA for the enclosed block; unusable values bind ``None``."""
    token = _visitor_user_agent.set(sendable_user_agent(raw))
    try:
        yield
    finally:
        _visitor_user_agent.reset(token)
