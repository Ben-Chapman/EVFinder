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

"""Static web bundle delivery, server-side head injection, preload hints and sitemap."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import logging
import mimetypes
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.routing import Match

from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.core.errors import ApiError
from evfinder.core.validation import validate_radius, validate_vin, validate_zip
from evfinder.schemas.models import MediaPrimary, VinDetailResponse
from evfinder.services.vin_detail import VinDetailService
from evfinder.settings import Settings, parse_map_style_origin

_log = logging.getLogger(__name__)
_VIN_PREVIEW_TIMEOUT_SECONDS = 3.0
_OG_IMAGE_TARGET_WIDTH = 1200

_HEAD_MARKER = "<!--evf:head-->"
_INLINE_SCRIPT_RE = re.compile(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", re.IGNORECASE)
_YEAR_RE = re.compile(r"^\d{4}$")
_CONTROL_CHARS_RE = re.compile(r"[\r\n\x00-\x1f\x7f]")

SITE_TITLE = "The EV Finder"
BRAND_NAME = "The EVFinder"
_DEFAULT_TITLE = f"{SITE_TITLE} | Find Your New Electric Vehicle"
_MAX_MODELS = 5
_DEFAULT_RADIUS = 25
# Prerendered pages requested without a query string are identical for every visitor, so Cloudflare
# may cache them for an hour; cloudbuild.yaml purges the zone on release. Browsers always revalidate.
# Query-string variants (results, legacy redirects) stay `no-cache` because they carry preload
# hints and per-request handling.
_EDGE_CACHE_CONTROL = "public, max-age=0, s-maxage=3600"

_NOT_FOUND_HTML = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="robots" content="noindex" />
<meta http-equiv="refresh" content="5;url=/" />
<title>Page Not Found | {SITE_TITLE}</title>
<style>
body{{margin:0;min-height:100dvh;display:grid;place-items:center;background:#f4f6f8;color:#0d1217;font-family:system-ui,-apple-system,sans-serif;padding:24px}}
@media(prefers-color-scheme:dark){{body{{background:#3d3d3d;color:#f5f7f9}}a{{color:#70e000}}}}
main{{max-width:46ch;text-align:center}}
h1{{font-size:1.5rem;margin:0 0 12px}}
p{{margin:0 0 16px;line-height:1.5}}
a{{font-weight:600;color:#1f7a00}}
</style>
</head>
<body>
<main>
<a href="/" aria-label="{BRAND_NAME} home"><img src="/brand/EVFinder-Logo.svg" alt="{BRAND_NAME} Logo" width="180" height="40" style="margin-bottom:16px" /></a>
<h1>{BRAND_NAME}</h1>
<p>Looks like you&#x27;ve taken a wrong turn and the page you&#x27;re looking for does not exist. Sending you to the home page shortly.</p>
<p><a href="/">Go to {BRAND_NAME} home page</a></p>
</main>
</body>
</html>"""


def _extract_inline_script_hashes(shell_html: str) -> tuple[str, ...]:
    """Compute SHA-256 CSP hashes for any inline bootstrap script in the built SPA shell."""
    hashes: list[str] = []
    for match in _INLINE_SCRIPT_RE.finditer(shell_html):
        body = match.group(1)
        if not body or not body.strip():
            continue
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        token = f"'sha256-{base64.b64encode(digest).decode('ascii')}'"
        if token not in hashes:
            hashes.append(token)
    return tuple(hashes)


_CARTO_BASEMAP_SUFFIX = "basemaps.cartocdn.com"
_CARTO_ASSET_SUBDOMAINS = ("tiles", "a", "b", "c", "d")


def map_csp_origins(*style_urls: str) -> tuple[str, ...]:
    """Derive exact CSP origins required by configured map style URLs.

    Empty strings and root-relative paths (e.g. self-hosted `/tiles/...`) add zero external hosts.
    Carto basemap styles additionally load vector tiles, glyphs, and sprites from
    `tiles.basemaps.cartocdn.com` and `{a-d}.basemaps.cartocdn.com`.
    """
    origins: list[str] = []

    def _add(origin: str) -> None:
        if origin not in origins:
            origins.append(origin)

    for raw in style_urls:
        try:
            origin = parse_map_style_origin(raw)
        except ValueError:
            continue
        if origin is None:
            continue
        _add(origin)
        parsed = urlsplit(origin)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        if host == _CARTO_BASEMAP_SUFFIX or host.endswith(f".{_CARTO_BASEMAP_SUFFIX}"):
            for sub in _CARTO_ASSET_SUBDOMAINS:
                _add(f"{scheme}://{sub}.{_CARTO_BASEMAP_SUFFIX}")

    return tuple(origins)


def build_csp_header(
    *,
    analytics_host: str,
    image_hosts: tuple[str, ...],
    script_hashes: tuple[str, ...] = (),
    map_origins: tuple[str, ...] = (),
    allow_blob_images: bool = False,
) -> str:
    """Build strict CSP header with zero unsafe-inline scripts."""
    analytics = analytics_host.strip().rstrip("/")
    script_parts = ["'self'", *script_hashes]
    connect_parts = ["'self'"]
    if analytics:
        script_parts.append(analytics)
        connect_parts.append(analytics)
    for origin in map_origins:
        if origin not in connect_parts:
            connect_parts.append(origin)

    img_parts = ["'self'", "data:"]
    if allow_blob_images:
        img_parts.append("blob:")
    for host in (*image_hosts, *map_origins):
        if host not in img_parts:
            img_parts.append(host)

    directives = [
        "default-src 'self'",
        f"script-src {' '.join(script_parts)}",
        "style-src 'self' 'unsafe-inline'",
        f"img-src {' '.join(img_parts)}",
        "font-src 'self'",
        f"connect-src {' '.join(connect_parts)}",
        "worker-src 'self' blob:",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "object-src 'none'",
    ]
    return "; ".join(directives)


def _security_headers(*, csp: str, is_production: bool) -> dict[str, str]:
    headers = {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Cache-Control": "no-cache",
    }
    if is_production:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


def _sanitize_query_for_redirect(raw_query: str) -> str:
    """Strip any CR/LF or control characters so redirect Location headers are never injectable."""
    if not raw_query:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub("", raw_query)
    return f"?{cleaned}" if cleaned else ""


def _home_description(catalog: Catalog) -> str:
    """Build the home meta description from current catalog models, preferring enabled makes."""
    ordered_makes = sorted(catalog.makes, key=lambda m: (not m.enabled, m.slug))
    lead = [
        f"{make.name} {model.display_name}"
        for make in ordered_makes
        if (model := next((m for m in make.models if m.lifecycle != "retired"), None)) is not None
    ]
    names = lead[:5]
    if names:
        sample = ", ".join(names)
        return (
            f"Search new electric vehicle inventory near you including {sample} and more "
            "with The EVFinder."
        )
    return (
        "Search new electric vehicle inventory from every major manufacturer near you. "
        "Compare up to five EVs at once with The EVFinder."
    )


def _models_description(catalog: Catalog) -> str:
    """Build the `/models` meta description from enabled makes and searchable models."""
    enabled_makes = [
        make
        for make in catalog.makes
        if make.enabled
        and any(model.enabled and model.lifecycle != "retired" for model in make.models)
    ]
    model_count = sum(
        1
        for make in enabled_makes
        for model in make.models
        if model.enabled and model.lifecycle != "retired"
    )
    if enabled_makes and model_count:
        return (
            f"Browse all {model_count} new electric vehicles across {len(enabled_makes)} "
            f"manufacturers searchable on {BRAND_NAME} for model years "
            f"{catalog.year_first}–{catalog.year_last}."
        )
    return f"Browse all new electric vehicles searchable on {BRAND_NAME}."


def _format_title(items: list[tuple[CatalogMake, CatalogModel]]) -> str:
    """Format the browser page title (SITE_TITLE is distinct from in-page BRAND_NAME)."""
    if not items:
        return _DEFAULT_TITLE
    names = [f"{mk.name} {md.display_name}" for mk, md in items]
    if len(names) == 1:
        return f"{names[0]} Inventory | {SITE_TITLE}"
    if len(names) == 2:
        return f"{names[0]} + {names[1]} Inventory | {SITE_TITLE}"
    return f"{names[0]}, {names[1]} + {len(names) - 2} More Inventory | {SITE_TITLE}"


def _format_description(items: list[tuple[CatalogMake, CatalogModel]], catalog: Catalog) -> str:
    """Format the meta description for one or more selected models."""
    if not items:
        return _home_description(catalog)
    names = [f"{mk.name} {md.display_name}" for mk, md in items]
    all_direct = all(md.capabilities.direct_sales for _, md in items)
    if len(names) == 1:
        if all_direct:
            return (
                f"Browse available new {names[0]} inventory for direct delivery to your ZIP "
                "with the EVFinder."
            )
        return (
            "Easily search hundreds of car dealers in your area to find your perfect new "
            f"{names[0]} with the EVFinder."
        )
    if len(names) == 2:
        joined = f"{names[0]} and {names[1]}"
    else:
        joined = f"{', '.join(names[:-1])} and {names[-1]}"
    if all_direct:
        return (
            f"Browse available new {joined} inventory for direct delivery to your ZIP "
            "with the EVFinder."
        )
    return (
        "Easily search hundreds of car dealers in your area to compare new "
        f"{joined} with the EVFinder."
    )


def _build_head_markup(
    *,
    title: str,
    description: str,
    canonical: str,
    robots: str | None = None,
    og_image: str | None = None,
) -> str:
    """Escape every attribute and element value for HTML context."""
    esc_title = html.escape(title, quote=True)
    esc_site = html.escape(SITE_TITLE, quote=True)
    esc_desc = html.escape(description, quote=True)
    esc_canon = html.escape(canonical, quote=True)
    lines = [
        f"<title>{esc_title}</title>",
        f'<meta name="description" content="{esc_desc}" />',
        f'<link rel="canonical" href="{esc_canon}" />',
        f'<meta property="og:site_name" content="{esc_site}" />',
        f'<meta property="og:title" content="{esc_title}" />',
        f'<meta property="og:description" content="{esc_desc}" />',
        '<meta property="og:type" content="website" />',
        f'<meta property="og:url" content="{esc_canon}" />',
        '<meta name="twitter:card" content="summary_large_image" />',
        f'<meta name="twitter:title" content="{esc_title}" />',
        f'<meta name="twitter:description" content="{esc_desc}" />',
    ]
    if og_image:
        esc_img = html.escape(og_image, quote=True)
        lines.append(f'<meta property="og:image" content="{esc_img}" />')
        lines.append(f'<meta name="twitter:image" content="{esc_img}" />')
    if robots:
        esc_robots = html.escape(robots, quote=True)
        lines.append(f'<meta name="robots" content="{esc_robots}" />')
    return "\n\t\t".join(lines)


def _vehicle_preview(
    detail: VinDetailResponse,
) -> tuple[str, str, str | None]:
    """Share-card title, description and image for a single VIN (link-preview unfurls)."""
    listing = detail.listing
    name = " ".join(
        part
        for part in (str(listing.model_year), listing.make, listing.model, listing.trim)
        if part
    )
    color = listing.exterior_color
    is_direct = getattr(getattr(listing, "seller", None), "type", None) == "MANUFACTURER_DIRECT"
    dealer = listing.dealer
    where = dealer.name if dealer is not None and getattr(dealer, "kind", None) != "HUB" else None
    description = f"{color} {name}" if color else name
    if where:
        description += f" at {where}"
    elif is_direct:
        description += f" direct from {listing.make}"
    if is_direct:
        description += ". See pricing, delivery availability and build details on The EVFinder."
    else:
        description += (
            ". See pricing, availability, window sticker and dealer details on The EVFinder."
        )
    primary: MediaPrimary | None = (detail.media.primary if detail.media else None) or (
        listing.media.primary
    )
    image: str | None = None
    if primary is not None:
        image = primary.url
        if primary.variants:
            ordered = sorted(primary.variants, key=lambda v: v.width)
            image = next((v for v in ordered if v.width >= _OG_IMAGE_TARGET_WIDTH), ordered[-1]).url
    if image is not None and not image.startswith("https://"):
        image = None
    return f"{name} | {SITE_TITLE}", description, image


def _inject_head(shell_html: str, head_markup: str) -> str:
    if _HEAD_MARKER in shell_html:
        return shell_html.replace(_HEAD_MARKER, head_markup, 1)
    return shell_html.replace("</head>", f"{head_markup}\n</head>", 1)


def _preload_links(
    request: Request,
    items: list[tuple[CatalogMake, CatalogModel]],
    *,
    max_radius: int,
) -> list[str]:
    """Emit preload Link headers only when zip, radius and models are valid."""
    raw_zip = request.query_params.get("zip")
    if raw_zip is None:
        raw_zip = request.query_params.get("zipcode")
    trimmed_zip = (raw_zip or "").strip()
    if not trimmed_zip:
        return []
    try:
        valid_zip = validate_zip(trimmed_zip)
    except ValueError, ApiError:
        return []

    raw_radius = request.query_params.get("radius")
    trimmed_radius = (raw_radius or "").strip()
    if not trimmed_radius:
        valid_radius = _DEFAULT_RADIUS
    else:
        try:
            valid_radius = validate_radius(trimmed_radius, max_radius=max_radius)
        except ValueError, ApiError:
            return []

    links: list[str] = []
    for mk, md in items:
        if not (mk.enabled and md.enabled) or md.lifecycle == "retired":
            continue
        href = (
            f"/api/v1/inventory/{quote(mk.slug, safe='')}/{quote(md.slug, safe='')}"
            f"?zip={valid_zip}&radius={valid_radius}"
        )
        links.append(f"<{href}>; rel=preload; as=fetch; crossorigin")
    return links


def _showcase_og_image(
    items: list[tuple[CatalogMake, CatalogModel]],
    site_origin: str,
) -> str | None:
    for _mk, md in items:
        if md.showcase:
            filename = quote(md.showcase[0].file, safe="-_.")
            return f"{site_origin}/img/models/{filename}-960.webp"
    return None


def _render_sitemap(catalog: Catalog, *, site_origin: str) -> str:
    """Render an XML sitemap listing `/`, `/models`, and every enabled, non-retired model."""
    urls = [
        (
            f"  <url>\n"
            f"    <loc>{html.escape(site_origin + '/', quote=False)}</loc>\n"
            f"    <priority>1.0</priority>\n"
            f"  </url>"
        ),
        (f"  <url>\n    <loc>{html.escape(site_origin + '/models', quote=False)}</loc>\n  </url>"),
    ]
    for make in catalog.makes:
        if not make.enabled:
            continue
        for model in make.models:
            if not model.enabled or model.lifecycle == "retired":
                continue
            loc = f"{site_origin}/inventory/{make.slug}/{model.slug}"
            urls.append(f"  <url>\n    <loc>{html.escape(loc, quote=False)}</loc>\n  </url>")
    body = "\n".join(urls)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n"
        "</urlset>\n"
    )


def _resolve_static_file(web_root: Path, rel_path: str) -> Path | None:
    """Safely resolve a file inside ``web_root`` (rejecting traversal and directories)."""
    stripped = rel_path.lstrip("/")
    if not stripped or ".." in Path(stripped).parts:
        return None
    candidate = (web_root / stripped).resolve()
    if not candidate.is_relative_to(web_root) or not candidate.is_file():
        return None
    return candidate


def _lookup_model(
    catalog: Catalog, make_slug: str, model_slug: str
) -> tuple[CatalogMake, CatalogModel] | None:
    mk = catalog.make(make_slug)
    if mk is None:
        return None
    md = mk.model(model_slug)
    if md is None:
        return None
    return (mk, md)


# Explicit legacy pre-path `m=` API codes mapped to canonical (make_slug, model_slug).
_LEGACY_API_MODEL_MAP: dict[str, tuple[str, str]] = {
    "etrongt": ("audi", "etron-gt"),
    "rsetrongt": ("audi", "rs-etron-gt"),
    "q4": ("audi", "q4-etron"),
    "q6etron": ("audi", "q6-etron"),
    "q8etron": ("audi", "q8-etron"),
    "sq6etron": ("audi", "sq6-etron"),
    "sq8etron": ("audi", "sq8-etron"),
    "i4": ("bmw", "i4"),
    "i5": ("bmw", "i5"),
    "i7": ("bmw", "i7"),
    "9": ("bmw", "ix"),
    "escalade iq": ("cadillac", "escalade-iq"),
    "lyriq": ("cadillac", "lyriq"),
    "optiq": ("cadillac", "optiq"),
    "vistiq": ("cadillac", "vistiq"),
    "blazer ev": ("chevrolet", "blazer-ev"),
    "bolt ev": ("chevrolet", "bolt-ev"),
    "bolt euv": ("chevrolet", "bolt-euv"),
    "equinox ev": ("chevrolet", "equinox-ev"),
    "silverado ev": ("chevrolet", "silverado-ev"),
    "f-150 lightning": ("ford", "f-150-lightning"),
    "mache": ("ford", "mustang-mach-e"),
    "electrified-g80": ("genesis", "electrified-g80"),
    "gv60": ("genesis", "gv60"),
    "electrified-gv70": ("genesis", "electrified-gv70"),
    "hummer ev pickup": ("gmc", "hummer-ev-pickup"),
    "hummer ev suv": ("gmc", "hummer-ev-suv"),
    "sierra ev": ("gmc", "sierra-ev"),
    "ioniq 5": ("hyundai", "ioniq-5"),
    "ioniq-5-n": ("hyundai", "ioniq-5n"),
    "ioniq 6": ("hyundai", "ioniq-6"),
    "ioniq 9": ("hyundai", "ioniq-9"),
    "kona ev": ("hyundai", "kona-ev"),
    "n": ("kia", "ev6"),
    "p": ("kia", "ev9"),
    "v": ("kia", "niro-ev"),
    "id.4": ("volkswagen", "id.4"),
    "id. buzz": ("volkswagen", "id.buzz"),
}


def _lookup_legacy_model_param(
    catalog: Catalog, raw_m: str
) -> tuple[CatalogMake, CatalogModel] | None:
    """Resolve legacy pre-path `m=` parameter (including double-encoded values)."""
    decoded = unquote(unquote(raw_m)).strip()
    if not decoded:
        return None
    low = decoded.lower()

    # Authoritative legacy API code table first (never collides with picker aliases).
    mapped = _LEGACY_API_MODEL_MAP.get(low)
    if mapped is not None:
        return _lookup_model(catalog, mapped[0], mapped[1])

    # Fallback: exact match on catalog slug, display name, or upstream code.
    for mk in catalog.makes:
        for md in mk.models:
            candidates = {
                md.slug.lower(),
                md.display_name.lower(),
                *(v.lower() for v in md.upstream.values()),
            }
            if low in candidates:
                return (mk, md)
    return None


def build_pages_router(
    *,
    catalog: Catalog,
    image_hosts: tuple[str, ...],
    settings: Settings,
    web_dir: Path,
    vin_service: VinDetailService | None = None,
) -> APIRouter:
    """Mount static web bundle delivery, head injection, sitemap and 404 handling."""
    router = APIRouter()
    web_root = web_dir.resolve()
    site_origin = settings.site_origin.rstrip("/")
    is_production = settings.env == "production"

    shell_path = web_root / "200.html"
    if not shell_path.is_file():
        shell_path = web_root / "index.html"
    if not shell_path.is_file():
        raise FileNotFoundError(f"Built SPA shell not found in {web_root}")

    shell_html = shell_path.read_text(encoding="utf-8")
    script_hashes = _extract_inline_script_hashes(shell_html)
    map_origins = map_csp_origins(settings.map_style_url_light, settings.map_style_url_dark)
    has_map_style = bool(
        settings.map_style_url_light.strip() or settings.map_style_url_dark.strip()
    )
    csp = build_csp_header(
        analytics_host=settings.analytics_host,
        image_hosts=image_hosts,
        script_hashes=script_hashes,
        map_origins=map_origins,
        allow_blob_images=has_map_style,
    )
    html_headers = _security_headers(csp=csp, is_production=is_production)

    # Prerendered, crawlable pages (`/` and `/inventory/{make}/{model}`). Each embeds its own serialized
    # page data in an inline script, so each needs its own CSP script hash.
    prerendered: dict[str, tuple[str, dict[str, str]]] = {}

    def _load_prerendered(route: str, file: Path) -> None:
        if not file.is_file():
            return
        page_html = file.read_text(encoding="utf-8")
        page_csp = build_csp_header(
            analytics_host=settings.analytics_host,
            image_hosts=image_hosts,
            script_hashes=_extract_inline_script_hashes(page_html),
            map_origins=map_origins,
            allow_blob_images=has_map_style,
        )
        prerendered[route] = (
            page_html,
            _security_headers(csp=page_csp, is_production=is_production),
        )

    _load_prerendered("/", web_root / "index.html")
    _load_prerendered("/models", web_root / "models.html")
    for _mk in catalog.makes:
        for _md in _mk.models:
            _load_prerendered(
                f"/inventory/{_mk.slug}/{_md.slug}",
                web_root / "inventory" / _mk.slug / f"{_md.slug}.html",
            )
    not_found_csp = build_csp_header(
        analytics_host="",
        image_hosts=(),
        script_hashes=(),
    )
    not_found_headers = _security_headers(csp=not_found_csp, is_production=is_production)

    def _html_page(
        *,
        title: str,
        description: str,
        canonical: str,
        robots: str | None = None,
        og_image: str | None = None,
        preload: list[str] | None = None,
        route: str | None = None,
        edge_cacheable: bool = False,
    ) -> HTMLResponse:
        markup = _build_head_markup(
            title=title,
            description=description,
            canonical=canonical,
            robots=robots,
            og_image=og_image,
        )
        prerendered_page = prerendered.get(route or "")
        page_html, page_headers = prerendered_page or (shell_html, html_headers)
        if prerendered_page is not None and edge_cacheable:
            page_headers = {**page_headers, "Cache-Control": _EDGE_CACHE_CONTROL}
        body = _inject_head(page_html, markup)
        resp = HTMLResponse(content=body, status_code=200, headers=page_headers)
        if preload:
            for link in preload:
                resp.headers.append("Link", link)
        return resp

    def _redirect_301(target: str) -> RedirectResponse:
        safe_target = _CONTROL_CHARS_RE.sub("", target)
        return RedirectResponse(
            url=safe_target,
            status_code=301,
            headers={"Cache-Control": "no-cache"},
        )

    def _not_found_response() -> HTMLResponse:
        return HTMLResponse(
            content=_NOT_FOUND_HTML,
            status_code=404,
            headers=not_found_headers,
        )

    def _noindex_model_page(
        mk: CatalogMake,
        md: CatalogModel,
        *,
        include_og_image: bool,
    ) -> HTMLResponse:
        items = [(mk, md)]
        return _html_page(
            title=_format_title(items),
            description=_format_description(items, catalog),
            canonical=f"{site_origin}/inventory/{mk.slug}/{md.slug}",
            robots="noindex,follow",
            og_image=_showcase_og_image(items, site_origin) if include_og_image else None,
        )

    @router.api_route("/sitemap.xml", methods=["GET", "HEAD"])
    async def sitemap_xml() -> Response:
        xml = _render_sitemap(catalog, site_origin=site_origin)
        return Response(
            content=xml,
            status_code=200,
            media_type="application/xml; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.api_route("/", methods=["GET", "HEAD"])
    async def home_page(request: Request) -> Response:
        # Legacy pre-path scheme `/?y={year}&m={model}&z={zip}&r={radius}` -> canonical 301.
        raw_m = request.query_params.get("m")
        if raw_m is not None:
            found = _lookup_legacy_model_param(catalog, raw_m)
            if found is None:
                return _redirect_301("/")
            mk, md = found
            params: list[tuple[str, str]] = []
            raw_z = request.query_params.get("z")
            if raw_z is not None:
                cleaned_z = _CONTROL_CHARS_RE.sub("", raw_z).strip()
                if cleaned_z:
                    params.append(("zip", cleaned_z))
            raw_r = request.query_params.get("r")
            if raw_r is not None:
                cleaned_r = _CONTROL_CHARS_RE.sub("", raw_r).strip()
                if cleaned_r:
                    params.append(("radius", cleaned_r))
            raw_y = request.query_params.get("y")
            if raw_y is not None and _YEAR_RE.fullmatch(raw_y.strip()):
                year_int = int(raw_y.strip())
                if catalog.year_first <= year_int <= catalog.year_last:
                    params.append(("years", str(year_int)))
            qs = f"?{urlencode(params)}" if params else ""
            return _redirect_301(f"/inventory/{mk.slug}/{md.slug}{qs}")

        return _html_page(
            title=_DEFAULT_TITLE,
            description=_home_description(catalog),
            canonical=f"{site_origin}/",
            route="/",
            edge_cacheable=not request.url.query,
        )

    @router.api_route("/{full_path:path}", methods=["GET", "HEAD"])
    async def catch_all_pages(full_path: str, request: Request) -> Response:
        # API routes are mounted ahead of this router; preserve standard JSON 404/405 envelopes.
        if full_path == "api" or full_path.startswith("api/"):
            partial_hit = False
            allowed_methods: set[str] = set()
            for route in request.app.routes:
                if getattr(route, "path", None) == "/{full_path:path}":
                    continue
                match, _ = route.matches(request.scope)
                if match == Match.PARTIAL:
                    partial_hit = True
                    direct = getattr(route, "methods", None)
                    if direct:
                        allowed_methods.update(direct)
                    nested_router = getattr(route, "original_router", None)
                    for sub in getattr(nested_router, "routes", ()):
                        sub_match, _ = sub.matches(request.scope)
                        if sub_match == Match.PARTIAL:
                            allowed_methods.update(getattr(sub, "methods", None) or ())
            if partial_hit:
                headers = {"Allow": ", ".join(sorted(allowed_methods))} if allowed_methods else None
                raise ApiError(
                    405,
                    "METHOD_NOT_ALLOWED",
                    "The HTTP method is not allowed for this route.",
                    headers=headers,
                )
            raise ApiError(404, "NOT_FOUND", "The requested resource was not found.")

        # 1. Static asset files from web_dir (never expose the raw SPA shell templates directly).
        # Prerendered `*.html` pages are only served through their routes, with head injection.
        if not full_path.endswith(".html"):
            static_file = _resolve_static_file(web_root, full_path)
            if static_file is not None:
                is_immutable = full_path.startswith("_app/immutable/")
                cache_ctrl = (
                    "public, max-age=31536000, immutable"
                    if is_immutable
                    else "public, max-age=86400"
                )
                media_type, _ = mimetypes.guess_type(str(static_file))
                return FileResponse(
                    path=static_file,
                    media_type=media_type or "application/octet-stream",
                    headers={
                        "Cache-Control": cache_ctrl,
                        "X-Content-Type-Options": "nosniff",
                    },
                )

        # 2. Compute normalized segments for app paths without redirecting yet so every
        # redirect resolves to its final canonical destination in a single hop, and unknown
        # /inventory/* paths return a real 404 directly (never 301-to-home soft 404s).
        stripped = full_path.rstrip("/")
        lowered = stripped.lower()
        segments = [seg for seg in lowered.split("/") if seg]
        normalized_path = "/".join(segments)

        def _normalize_redirect() -> RedirectResponse | None:
            if full_path == normalized_path:
                return None
            qs = _sanitize_query_for_redirect(request.url.query)
            return _redirect_301(f"/{normalized_path}{qs}")

        # 3. /models directory page
        if len(segments) == 1 and segments[0] == "models":
            if (redirect := _normalize_redirect()) is not None:
                return redirect
            return _html_page(
                title=f"Supported Electric Vehicles | {SITE_TITLE}",
                description=_models_description(catalog),
                canonical=f"{site_origin}/models",
                route="/models",
                edge_cacheable=not request.url.query,
            )

        # 4. /inventory/{make}/{model} and /inventory/{year}/{make}/{model}
        if segments and segments[0] == "inventory":
            if len(segments) == 3:
                make_slug, model_slug = segments[1], segments[2]
                found = _lookup_model(catalog, make_slug, model_slug)
                if found is None:
                    return _not_found_response()
                mk, md = found
                if (redirect := _normalize_redirect()) is not None:
                    return redirect
                if md.lifecycle == "retired":
                    return _noindex_model_page(mk, md, include_og_image=False)
                if not (mk.enabled and md.enabled):
                    return _noindex_model_page(mk, md, include_og_image=True)
                items = [(mk, md)]
                preload = _preload_links(request, items, max_radius=catalog.max_radius)
                return _html_page(
                    title=_format_title(items),
                    description=_format_description(items, catalog),
                    canonical=f"{site_origin}/inventory/{mk.slug}/{md.slug}",
                    og_image=_showcase_og_image(items, site_origin),
                    preload=preload,
                    # A runnable search (valid ZIP and radius) gets the lightweight client shell without
                    # the prerendered SEO markup; bare model links and invalid queries keep the prerendered page.
                    route=None if preload else f"/inventory/{mk.slug}/{md.slug}",
                    edge_cacheable=not request.url.query,
                )

            if len(segments) == 4:
                year_seg, make_slug, model_slug = segments[1], segments[2], segments[3]
                if not _YEAR_RE.fullmatch(year_seg):
                    return _not_found_response()
                found = _lookup_model(catalog, make_slug, model_slug)
                if found is None:
                    return _not_found_response()
                mk, md = found
                if md.lifecycle == "retired":
                    if (redirect := _normalize_redirect()) is not None:
                        return redirect
                    return _noindex_model_page(mk, md, include_og_image=False)
                year_int = int(year_seg)
                in_window = catalog.year_first <= year_int <= catalog.year_last
                if not in_window or not request.url.query:
                    qs = _sanitize_query_for_redirect(request.url.query)
                    return _redirect_301(f"/inventory/{mk.slug}/{md.slug}{qs}")
                if (redirect := _normalize_redirect()) is not None:
                    return redirect
                if not (mk.enabled and md.enabled):
                    return _noindex_model_page(mk, md, include_og_image=True)
                items = [(mk, md)]
                return _html_page(
                    title=_format_title(items),
                    description=_format_description(items, catalog),
                    canonical=f"{site_origin}/inventory/{mk.slug}/{md.slug}",
                    og_image=_showcase_og_image(items, site_origin),
                    preload=_preload_links(request, items, max_radius=catalog.max_radius),
                )

            return _not_found_response()

        # 4. /search?models=... or /search?vin=...
        if len(segments) == 1 and segments[0] == "search":
            raw_models = request.query_params.get("models", "")
            items: list[tuple[CatalogMake, CatalogModel]] = []
            seen_keys: set[str] = set()
            for token in raw_models.split(","):
                cleaned = token.strip().lower()
                if not cleaned or cleaned in seen_keys or "/" not in cleaned:
                    continue
                mk_slug, md_slug = cleaned.split("/", 1)
                found = _lookup_model(catalog, mk_slug, md_slug)
                if found is not None and found[1].lifecycle != "retired":
                    seen_keys.add(cleaned)
                    items.append(found)
                    if len(items) >= _MAX_MODELS:
                        break

            if items:
                if (redirect := _normalize_redirect()) is not None:
                    return redirect
                if len(items) == 1:
                    canonical = f"{site_origin}/inventory/{items[0][0].slug}/{items[0][1].slug}"
                else:
                    canonical_models = ",".join(f"{mk.slug}/{md.slug}" for mk, md in items)
                    canonical = f"{site_origin}/search?models={canonical_models}"
                return _html_page(
                    title=_format_title(items),
                    description=_format_description(items, catalog),
                    canonical=canonical,
                    robots="noindex,follow",
                    og_image=_showcase_og_image(items, site_origin),
                    preload=_preload_links(request, items, max_radius=catalog.max_radius),
                )

            # Standalone vehicle link — generic home head, noindex, no preload.
            raw_vin = request.query_params.get("vin")
            if raw_vin is not None:
                raw_make = (request.query_params.get("make") or "").strip().lower()
                try:
                    if vin_service is not None and raw_make and catalog.make(raw_make) is not None:
                        vin = vin_service.validate_listing_id(raw_make, raw_vin)
                    else:
                        vin = validate_vin(raw_vin)
                except ValueError, ApiError:
                    return _redirect_301("/")
                if (redirect := _normalize_redirect()) is not None:
                    return redirect
                title, description = _DEFAULT_TITLE, _home_description(catalog)
                og_image: str | None = None
                if vin_service is not None and raw_make:
                    # Link-preview crawlers read only this HTML: put the vehicle's image in og:image.
                    try:
                        result = await asyncio.wait_for(
                            vin_service.get_detail(
                                make_slug=raw_make,
                                vin=vin,
                                raw_ref=request.query_params.get("ref"),
                                request_id="share-preview",
                            ),
                            timeout=_VIN_PREVIEW_TIMEOUT_SECONDS,
                        )
                        title, description, og_image = _vehicle_preview(result.response)
                    except ApiError, TimeoutError, ValueError:
                        pass
                    except Exception:  # noqa: BLE001 - preview is best-effort; never fail the page
                        _log.warning("vin share preview failed", exc_info=True)
                return _html_page(
                    title=title,
                    description=description,
                    canonical=f"{site_origin}/",
                    robots="noindex,follow",
                    og_image=og_image,
                )

            return _redirect_301("/")

        # 5. Unknown non-app paths return real HTTP 404 without loading the app bundle.
        return _not_found_response()

    return router
