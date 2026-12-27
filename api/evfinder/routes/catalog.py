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

"""GET /api/v1/catalog route."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Request, Response

from evfinder.catalog.models import Catalog, Notice
from evfinder.clock import Clock
from evfinder.core.http_cache import cached_json_response
from evfinder.schemas.models import (
    CatalogCapabilities,
    CatalogMakeOut,
    CatalogModelOut,
    CatalogNotice,
    CatalogPhoto,
    CatalogResponse,
    MapConfig,
    YearWindow,
)


def _to_notice(notice: Notice | None) -> CatalogNotice | None:
    if notice is None:
        return None
    return CatalogNotice(title=notice.title, body=notice.body, url=notice.url)


def serialize_catalog(
    catalog: Catalog,
    *,
    map_style_url_light: str = "",
    map_style_url_dark: str = "",
) -> CatalogResponse:
    makes_out: list[CatalogMakeOut] = []
    for make in catalog.makes:
        # Commercial models grouped after passenger models; retired models omitted.
        visible_models = [m for m in make.models if m.lifecycle != "retired"]
        visible_models.sort(key=lambda m: m.commercial)
        models_out = [
            CatalogModelOut(
                slug=m.slug,
                display_name=m.display_name,
                body_style=m.body_style,
                lifecycle=m.lifecycle,  # type: ignore[arg-type]
                commercial=m.commercial,
                supported_years=list(catalog.years_in_window(m)),
                aliases=list(m.aliases),
                showcase=[
                    CatalogPhoto(file=p.file, focus=p.focus, zoom=p.zoom) for p in m.showcase
                ],
                capabilities=CatalogCapabilities(
                    has_detail=m.capabilities.has_detail,
                    has_window_sticker=m.capabilities.has_window_sticker,
                    has_dealer_vdp=m.capabilities.has_dealer_vdp,
                    needs_geo=m.capabilities.needs_geo,
                    direct_sales=m.capabilities.direct_sales,
                ),
                enabled=make.enabled and m.enabled,
                notice=_to_notice(m.notice or (None if make.enabled else make.notice)),
            )
            for m in visible_models
        ]
        makes_out.append(
            CatalogMakeOut(
                slug=make.slug,
                name=make.name,
                brand_color=make.brand_color,
                enabled=make.enabled,
                notice=_to_notice(make.notice),
                models=models_out,
            )
        )
    light = map_style_url_light.strip() or None
    dark = map_style_url_dark.strip() or None
    map_cfg = MapConfig(style_light=light, style_dark=dark) if (light or dark) else None
    default_key: str | None = None
    if catalog.default_model is not None:
        make = catalog.make(catalog.default_model[0])
        default_model = catalog.model(*catalog.default_model)
        if (
            make is not None
            and make.enabled
            and default_model is not None
            and default_model.enabled
        ):
            default_key = f"{make.slug}/{default_model.slug}"
    return CatalogResponse(
        model_year_window=YearWindow(first=catalog.year_first, last=catalog.year_last),
        makes=makes_out,
        map=map_cfg,
        default_model_key=default_key,
    )


def build_catalog_router(
    *,
    catalog: Catalog,
    clock: Clock,
    ttl_seconds: int,
    started_at: datetime,
    map_style_url_light: str = "",
    map_style_url_dark: str = "",
) -> APIRouter:
    router = APIRouter()
    payload_bytes = (
        serialize_catalog(
            catalog,
            map_style_url_light=map_style_url_light,
            map_style_url_dark=map_style_url_dark,
        )
        .model_dump_json(by_alias=True)
        .encode("utf-8")
    )

    @router.get("/api/v1/catalog")
    async def get_catalog(request: Request) -> Response:
        now = clock.now()
        return cached_json_response(
            request=request,
            body=payload_bytes,
            fetched_at=started_at,
            expires_at=now + timedelta(seconds=ttl_seconds),
            now=now,
        )

    return router
