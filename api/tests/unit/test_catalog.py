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

"""Unit tests for catalog models and loader."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from evfinder.adapters.registry import build_default_adapters
from evfinder.catalog.loader import CatalogError, load_catalog
from evfinder.catalog.models import Catalog
from evfinder.routes.catalog import serialize_catalog
from tests.conftest import CATALOG_DIR, make_test_settings


def test_catalog_loads_all_makes_in_alphabetical_order(catalog: Catalog) -> None:
    slugs = [m.slug for m in catalog.makes]
    assert slugs == sorted(slugs)
    assert slugs == [
        "audi",
        "bmw",
        "cadillac",
        "chevrolet",
        "ford",
        "genesis",
        "gmc",
        "honda",
        "hyundai",
        "kia",
        "lucid",
        "mercedes-benz",
        "mini",
        "nissan",
        "rivian",
        "subaru",
        "volkswagen",
        "volvo",
    ]


def test_hyundai_ioniq5_remains_enabled_in_catalog(catalog: Catalog) -> None:
    hyundai = catalog.make("hyundai")
    assert hyundai is not None
    assert hyundai.enabled is True
    assert hyundai.adapter == "hyundai"

    ioniq5 = hyundai.model("ioniq-5")
    assert ioniq5 is not None
    assert ioniq5.enabled is True
    assert ioniq5.upstream["code"] == "5004"
    assert catalog.years_in_window(ioniq5) == (2025, 2026, 2027)


def test_lucid_catalog_models_and_upcoming_notices(catalog: Catalog) -> None:
    lucid = catalog.make("lucid")
    assert lucid is not None
    assert lucid.enabled is True
    assert lucid.adapter == "lucid"
    assert [m.slug for m in lucid.models] == ["air", "gravity", "cosmos", "earth"]

    air = lucid.model("air")
    gravity = lucid.model("gravity")
    cosmos = lucid.model("cosmos")
    earth = lucid.model("earth")
    assert air is not None and gravity is not None and cosmos is not None and earth is not None

    assert air.enabled is True
    assert air.upstream == {"model": "air"}
    assert air.capabilities.needs_geo is True
    assert air.capabilities.direct_sales is True
    assert air.capabilities.has_detail is True
    assert catalog.years_in_window(air) == (2025, 2026, 2027)

    assert gravity.enabled is True
    assert gravity.upstream == {"model": "gravity"}
    assert gravity.capabilities.needs_geo is True
    assert gravity.capabilities.direct_sales is True
    assert gravity.capabilities.has_detail is True
    assert catalog.years_in_window(gravity) == (2026, 2027)

    for upcoming in (cosmos, earth):
        assert upcoming.enabled is False
        assert upcoming.capabilities.direct_sales is True
        assert upcoming.capabilities.has_detail is False
        assert upcoming.notice is not None
        assert upcoming.notice.url is not None and upcoming.notice.url.startswith("https://")


def test_enabled_makes_registered_disabled_makes_have_notice(catalog: Catalog) -> None:
    registered = {adapter.id for adapter in build_default_adapters(make_test_settings())}
    for make in catalog.makes:
        if make.enabled:
            assert make.adapter in registered, (
                f"{make.slug} is enabled without a registered adapter"
            )
        else:
            assert make.notice is not None, f"{make.slug} is disabled without a notice"


def test_all_catalog_models_satisfy_invariants(catalog: Catalog) -> None:
    models_dir = CATALOG_DIR.parent / "web" / "static" / "img" / "models"
    for make in catalog.makes:
        for model in make.models:
            if model.lifecycle == "retired":
                continue
            assert model.supported_years, f"{make.slug}/{model.slug} missing supportedYears"
            for year in model.supported_years:
                assert catalog.year_first <= year <= catalog.year_last, (
                    f"{make.slug}/{model.slug} year {year} outside window"
                )
            if make.enabled and model.enabled:
                assert len(model.showcase) >= 1, f"{make.slug}/{model.slug} missing showcase photo"
                assert model.upstream, f"{make.slug}/{model.slug} missing upstream mapping"
            for photo in model.showcase:
                for width in (480, 960, 1600):
                    rendition = models_dir / f"{photo.file}-{width}.webp"
                    assert rendition.is_file(), f"{make.slug}/{model.slug} missing {rendition.name}"

    # Shifting modelYearWindow filters supportedYears in serialized /api/v1/catalog.
    shifted = replace(catalog, year_first=2026, year_last=2028)
    pub = serialize_catalog(shifted)
    hyu_out = next(m for m in pub.makes if m.slug == "hyundai")
    ioniq5_out = next(m for m in hyu_out.models if m.slug == "ioniq-5")
    ioniq6_out = next(m for m in hyu_out.models if m.slug == "ioniq-6")
    assert ioniq5_out.supported_years == [2026, 2027]
    assert ioniq6_out.supported_years == []


def test_retired_models_present_in_catalog_files(catalog: Catalog) -> None:
    chevy = catalog.make("chevrolet")
    ford = catalog.make("ford")
    genesis = catalog.make("genesis")
    assert chevy is not None and ford is not None and genesis is not None
    bolt = chevy.model("bolt-ev")
    lightning = ford.model("f-150-lightning")
    g80 = genesis.model("electrified-g80")
    assert bolt is not None and bolt.lifecycle == "retired"
    assert lightning is not None and lightning.lifecycle == "retired"
    assert g80 is not None and g80.lifecycle == "retired"


def test_radius_bucket_and_cap(catalog: Catalog) -> None:
    assert catalog.radius_bucket(1) == 25
    assert catalog.radius_bucket(10) == 25
    assert catalog.radius_bucket(25) == 25
    assert catalog.radius_bucket(30) == 50
    assert catalog.radius_bucket(40) == 50
    assert catalog.radius_bucket(100) == 100
    assert catalog.radius_bucket(250) == 250
    assert catalog.radius_bucket(250, adapter_max=100) == 100


def test_loader_rejects_bad_window_and_mismatched_slug(tmp_path: Path) -> None:
    shutil.copytree(CATALOG_DIR, tmp_path / "cat")
    cat_dir = tmp_path / "cat"

    (cat_dir / "config.yaml").write_text(
        "modelYearWindow:\n  first: 2028\n  last: 2026\nradiusBuckets: [25]\nmaxRadius: 250\n"
    )
    with pytest.raises(CatalogError, match="after last"):
        load_catalog(cat_dir)

    shutil.rmtree(cat_dir)
    shutil.copytree(CATALOG_DIR, cat_dir)
    hyu = cat_dir / "makes" / "hyundai.yaml"
    hyu_data = yaml.safe_load(hyu.read_text())
    assert isinstance(hyu_data, dict)
    hyu_data["slug"] = "wrong"
    hyu.write_text(yaml.safe_dump(hyu_data))
    with pytest.raises(CatalogError, match="file name"):
        load_catalog(cat_dir)


def test_loader_rejects_duplicate_model_slug(tmp_path: Path) -> None:
    shutil.copytree(CATALOG_DIR, tmp_path / "cat")
    cat_dir = tmp_path / "cat"
    vw = cat_dir / "makes" / "volkswagen.yaml"
    vw_data = yaml.safe_load(vw.read_text())
    assert isinstance(vw_data, dict)
    vw_data["models"][1]["slug"] = vw_data["models"][0]["slug"]
    vw.write_text(yaml.safe_dump(vw_data))
    with pytest.raises(CatalogError, match="duplicate model slug"):
        load_catalog(cat_dir)


def _serialized_default_key(catalog: Catalog) -> str | None:
    body = json.loads(serialize_catalog(catalog).model_dump_json(by_alias=True))
    return body.get("defaultModelKey")


def test_configured_default_model_is_exposed_only_while_selectable(catalog: Catalog) -> None:
    assert catalog.default_model == ("hyundai", "ioniq-5")
    assert _serialized_default_key(catalog) == "hyundai/ioniq-5"

    def _disable(slug: str, *, make_enabled: bool = True) -> Catalog:
        return replace(
            catalog,
            makes=tuple(
                replace(
                    m,
                    enabled=make_enabled,
                    models=tuple(
                        replace(mod, enabled=False) if mod.slug == slug else mod for mod in m.models
                    ),
                )
                if m.slug == "hyundai"
                else m
                for m in catalog.makes
            ),
        )

    # A disabled model (or make) is never preselected; the API omits the field.
    assert _serialized_default_key(_disable("ioniq-5")) is None
    assert _serialized_default_key(_disable("ioniq-5", make_enabled=False)) is None


@pytest.mark.parametrize(
    ("make", "model"),
    [("hyundai", "nope"), ("nope", "ioniq-5"), ("chevrolet", "bolt-ev")],
)
def test_loader_rejects_default_model_that_is_missing_or_retired(
    tmp_path: Path, make: str, model: str
) -> None:
    shutil.copytree(CATALOG_DIR, tmp_path / "cat")
    cat_dir = tmp_path / "cat"
    cfg_path = cat_dir / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text())
    assert isinstance(cfg, dict)
    cfg["defaultModel"] = {"make": make, "model": model}
    cfg_path.write_text(yaml.safe_dump(cfg))
    with pytest.raises(CatalogError, match="defaultModel"):
        load_catalog(cat_dir)


def test_load_catalog_without_schema_validation_matches_validated_load() -> None:
    assert load_catalog(CATALOG_DIR, validate=False) == load_catalog(CATALOG_DIR, validate=True)


def test_showcase_zoom_is_published_only_when_set() -> None:
    catalog = load_catalog(CATALOG_DIR)
    make = next(m for m in catalog.makes if m.slug == "hyundai")
    model = next(m for m in make.models if m.slug == "ioniq-5")
    zoomed = replace(
        model, showcase=(replace(model.showcase[0], zoom=1.5), replace(model.showcase[0]))
    )
    patched = replace(
        catalog,
        makes=tuple(
            replace(mk, models=tuple(zoomed if md is model else md for md in mk.models))
            if mk is make
            else mk
            for mk in catalog.makes
        ),
    )
    out = next(
        m
        for mk in serialize_catalog(patched).makes
        if mk.slug == "hyundai"
        for m in mk.models
        if m.slug == "ioniq-5"
    )
    assert out.showcase[0].model_dump(by_alias=True)["zoom"] == 1.5
    assert "zoom" not in out.showcase[1].model_dump(by_alias=True)
