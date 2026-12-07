"""Unit tests for catalog models and loader ([CAT-001], [CAT-002], [CAT-003], [CAT-005], [CAT-006])."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from evfinder.catalog.loader import CatalogError, load_catalog
from evfinder.catalog.models import Catalog
from tests.conftest import CATALOG_DIR


def test_catalog_loads_all_wave1_makes_in_alphabetical_order(catalog: Catalog) -> None:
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
        "hyundai",
        "kia",
        "volkswagen",
    ]


def test_hyundai_enabled_other_makes_disabled_via_cat005(catalog: Catalog) -> None:
    hyundai = catalog.make("hyundai")
    assert hyundai is not None
    assert hyundai.enabled is True
    assert hyundai.adapter == "hyundai"

    ioniq5 = hyundai.model("ioniq-5")
    assert ioniq5 is not None
    assert ioniq5.enabled is True
    assert ioniq5.upstream["code"] == "5004"
    assert catalog.years_in_window(ioniq5) == (2025, 2026, 2027)

    for make in catalog.makes:
        if make.slug != "hyundai":
            assert make.enabled is False
            assert make.notice is not None


def test_all_catalog_models_satisfy_cat001_and_cat003_invariants(catalog: Catalog) -> None:
    from dataclasses import replace

    from evfinder.routes.catalog import serialize_catalog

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

    # Shifting modelYearWindow filters supportedYears in serialized /api/v1/catalog (CAT-003).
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
    hyu.write_text(hyu.read_text().replace("slug: hyundai", "slug: wrong"))
    with pytest.raises(CatalogError, match="file name"):
        load_catalog(cat_dir)


def test_loader_rejects_duplicate_model_slug(tmp_path: Path) -> None:
    shutil.copytree(CATALOG_DIR, tmp_path / "cat")
    cat_dir = tmp_path / "cat"
    vw = cat_dir / "makes" / "volkswagen.yaml"
    vw.write_text(vw.read_text().replace('slug: "id.buzz"', 'slug: "id.4"'))
    with pytest.raises(CatalogError, match="duplicate model slug"):
        load_catalog(cat_dir)
