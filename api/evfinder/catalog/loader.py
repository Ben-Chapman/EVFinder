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

"""Loads catalog/*.yaml, validating each file against catalog.schema.json."""

from __future__ import annotations

from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from jsonschema import Draft202012Validator

from .models import Capabilities, Catalog, CatalogMake, CatalogModel, Notice, Photo


class CatalogError(ValueError):
    pass


def _validator(schema: dict[str, Any], name: str) -> Draft202012Validator:
    from jsonschema import Draft202012Validator

    return Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": schema["$defs"]})


def _check(validator: Draft202012Validator, data: Any, path: Path) -> None:
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "(root)"
        raise CatalogError(f"{path.name}: {where}: {first.message}")


def _notice(raw: dict[str, Any] | None) -> Notice | None:
    return Notice(raw["title"], raw["body"], raw.get("url")) if raw else None


def load_catalog(directory: Path, *, validate: bool = True) -> Catalog:
    """Load ``directory``; ``validate=False`` skips JSON-schema validation (fast production start).

    The structural checks (slug matches file name, unique model slugs, year window, default model)
    always run; the schema is validated in CI and non-production environments.
    """
    config_path = directory / "config.yaml"
    config = yaml.safe_load(config_path.read_text())
    make_validator: Draft202012Validator | None = None
    if validate:
        import json

        schema = json.loads((directory / "catalog.schema.json").read_text())
        _check(_validator(schema, "config"), config, config_path)
        make_validator = _validator(schema, "make")
    window = config["modelYearWindow"]
    if window["first"] > window["last"]:
        raise CatalogError("config.yaml: modelYearWindow.first is after last")
    default_model_raw = config.get("defaultModel")
    default_model = (
        (default_model_raw["make"], default_model_raw["model"])
        if default_model_raw is not None
        else None
    )

    makes: list[CatalogMake] = []
    for path in sorted((directory / "makes").glob("*.yaml")):
        raw = yaml.safe_load(path.read_text())
        if make_validator is not None:
            _check(make_validator, raw, path)
        if raw["slug"] != path.stem:
            raise CatalogError(f"{path.name}: slug must match the file name")
        make_notice = _notice(raw["availability"].get("notice"))
        make_enabled = raw["availability"]["enabled"]
        models: list[CatalogModel] = []
        seen: set[str] = set()
        for m in raw["models"]:
            if m["slug"] in seen:
                raise CatalogError(f"{path.name}: duplicate model slug {m['slug']}")
            seen.add(m["slug"])
            availability = m.get("availability", {"enabled": True})
            caps = m.get("capabilities", {})
            models.append(
                CatalogModel(
                    make_slug=raw["slug"],
                    slug=m["slug"],
                    display_name=m["displayName"],
                    body_style=m["bodyStyle"],
                    lifecycle=m["lifecycle"],
                    commercial=m["commercial"],
                    supported_years=tuple(sorted(m["supportedYears"])),
                    aliases=tuple(m.get("aliases", ())),
                    showcase=tuple(
                        Photo(p["file"], p["focus"], p.get("zoom")) for p in m.get("showcase", ())
                    ),
                    enabled=availability["enabled"],
                    notice=_notice(availability.get("notice")),
                    upstream=MappingProxyType(dict(m.get("upstream", {}))),
                    capabilities=Capabilities(
                        has_detail=caps.get("hasDetail", False),
                        has_window_sticker=caps.get("hasWindowSticker", False),
                        has_dealer_vdp=caps.get("hasDealerVdp", False),
                        needs_geo=caps.get("needsGeo", False),
                        direct_sales=caps.get("directSales", False),
                    ),
                )
            )
        makes.append(
            CatalogMake(
                slug=raw["slug"],
                name=raw["name"],
                brand_color=raw["brandColor"],
                adapter=raw.get("adapter"),
                enabled=make_enabled,
                notice=make_notice,
                models=tuple(models),
            )
        )
    catalog = Catalog(
        year_first=window["first"],
        year_last=window["last"],
        radius_buckets=tuple(sorted(config["radiusBuckets"])),
        max_radius=config["maxRadius"],
        makes=tuple(makes),
        default_model=default_model,
    )
    if default_model is not None and catalog.model(*default_model) is None:
        raise CatalogError(
            "config.yaml: defaultModel must name a non-retired model of a catalog make"
        )
    return catalog
