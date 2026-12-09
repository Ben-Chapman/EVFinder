"""Central adapter registry wiring (UPS-001).

Every manufacturer adapter registers in ``REGISTERED_ADAPTERS`` below (one line per adapter class
or brand factory). ``app.py``, ``probe_egress.py``, ``scripts/record_cassette.py``, and the
parametrized adapter conformance suite all discover adapters exclusively from this module.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from evfinder.adapters.base import Adapter, AdapterRegistry
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.adapters.kia import KiaAdapter
from evfinder.settings import Settings

AdapterFactory = type[Adapter] | Callable[[Settings], Adapter]

# Wave 1 lanes append their adapter class (or Settings -> Adapter factory) here in one line.
REGISTERED_ADAPTERS: tuple[AdapterFactory, ...] = (
    HyundaiAdapter,
    KiaAdapter,
)


def build_adapter(factory: AdapterFactory, cfg: Settings) -> Adapter:
    """Instantiate one registered adapter using ``from_settings(cfg)`` when available."""
    from_settings = getattr(factory, "from_settings", None)
    if callable(from_settings):
        return cast(Adapter, from_settings(cfg))
    if isinstance(factory, type):
        return cast(Adapter, factory())
    return factory(cfg)


def build_default_adapters(cfg: Settings) -> list[Adapter]:
    """Instantiate every registered adapter in ``REGISTERED_ADAPTERS`` order."""
    return [build_adapter(factory, cfg) for factory in REGISTERED_ADAPTERS]


def build_default_registry(cfg: Settings) -> AdapterRegistry:
    """Build the default ``AdapterRegistry`` from ``REGISTERED_ADAPTERS`` and ``Settings``."""
    return AdapterRegistry(build_default_adapters(cfg))
