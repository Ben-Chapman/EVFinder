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

"""Central adapter registry wiring.

Every manufacturer adapter registers in ``REGISTERED_ADAPTERS`` below (one line per adapter class
or brand factory). ``app.py``, ``probe_egress.py``, ``scripts/record_cassette.py``, and the
parametrized adapter conformance suite all discover adapters exclusively from this module.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any, cast

from evfinder.adapters.audi import AudiAdapter
from evfinder.adapters.base import Adapter, AdapterRegistry
from evfinder.adapters.bmw import BmwAdapter
from evfinder.adapters.ford import FordAdapter
from evfinder.adapters.genesis import GenesisAdapter
from evfinder.adapters.gm_aec import CadillacAdapter, ChevroletAdapter, GmcAdapter
from evfinder.adapters.honda import HondaAdapter
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.adapters.kia import KiaAdapter
from evfinder.adapters.lucid import LucidAdapter
from evfinder.adapters.mercedes_benz import MercedesBenzAdapter
from evfinder.adapters.mini import MiniAdapter
from evfinder.adapters.nissan import NissanAdapter
from evfinder.adapters.rivian import RivianAdapter
from evfinder.adapters.subaru import SubaruAdapter
from evfinder.adapters.volkswagen import VolkswagenAdapter
from evfinder.adapters.volvo import VolvoAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import Clock
from evfinder.settings import Settings, SettingsError

AdapterFactory = type[Adapter] | Callable[[Settings], Adapter]

# Registered adapter classes (or Settings -> Adapter factories).
REGISTERED_ADAPTERS: tuple[AdapterFactory, ...] = (
    AudiAdapter,
    BmwAdapter,
    CadillacAdapter,
    ChevroletAdapter,
    FordAdapter,
    GenesisAdapter,
    GmcAdapter,
    HondaAdapter,
    HyundaiAdapter,
    KiaAdapter,
    LucidAdapter,
    MercedesBenzAdapter,
    MiniAdapter,
    NissanAdapter,
    RivianAdapter,
    SubaruAdapter,
    VolkswagenAdapter,
    VolvoAdapter,
)


def _accepts_clock(target: Callable[..., Any]) -> bool:
    """True when ``target`` declares a ``clock`` keyword (or forwards ``**kwargs``)."""
    try:
        params = inspect.signature(target).parameters
    except TypeError, ValueError:
        return False
    return any(
        param.kind is inspect.Parameter.VAR_KEYWORD or name == "clock"
        for name, param in params.items()
    )


def _construct(target: Callable[..., Any], *args: Any, clock: Clock | None) -> Any:
    """Call ``target`` with ``clock`` only when it declares the keyword, preserving signatures."""
    if clock is not None and _accepts_clock(target):
        return target(*args, clock=clock)
    return target(*args)


def build_adapter(factory: AdapterFactory, cfg: Settings, *, clock: Clock | None = None) -> Adapter:
    """Instantiate one registered adapter using ``from_settings(cfg)`` when available.

    ``clock`` is injected only into factories that declare it, so time-dependent adapters share
    the application clock while other factories keep their existing signatures and behavior.
    """
    from_settings = getattr(factory, "from_settings", None)
    if callable(from_settings):
        return cast(Adapter, _construct(from_settings, cfg, clock=clock))
    if isinstance(factory, type):
        return cast(Adapter, _construct(factory, clock=clock))
    return cast(Adapter, _construct(factory, cfg, clock=clock))


def build_default_adapters(cfg: Settings, *, clock: Clock | None = None) -> list[Adapter]:
    """Instantiate every registered adapter in ``REGISTERED_ADAPTERS`` order."""
    return [build_adapter(factory, cfg, clock=clock) for factory in REGISTERED_ADAPTERS]


def build_default_registry(cfg: Settings, *, clock: Clock | None = None) -> AdapterRegistry:
    """Build the default ``AdapterRegistry`` from ``REGISTERED_ADAPTERS`` and ``Settings``."""
    return AdapterRegistry(build_default_adapters(cfg, clock=clock))


def require_relay_for_enabled_makes(
    registry: AdapterRegistry, catalog: Catalog, cfg: Settings
) -> None:
    """Refuse to start a deployed env when an enabled make needs the relay and none is configured.

    Adapters opt in with ``capabilities.requires_relay``. ``local`` and ``test`` call makers directly.
    """
    if cfg.env not in ("dev", "production") or cfg.relay_url:
        return
    needing = [
        make.slug
        for make in catalog.makes
        if make.enabled
        and (adapter := registry.get(make.adapter)) is not None
        and adapter.capabilities.requires_relay
    ]
    if needing:
        raise SettingsError(
            f"EVF_ENV={cfg.env} needs the Cloudflare relay for {', '.join(needing)}: those makes "
            "are blocked from cloud egress. Set EVF_RELAY_URL and EVF_RELAY_KEY."
        )
