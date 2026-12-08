"""Unit tests for formatters, color_family, geo resolution, and normalization pipeline ([RES-001], [RES-003], [UPS-007], [UPS-008], [UPS-011])."""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest

from evfinder.adapters.base import AdapterQuery, ParsedInventory, RawDealer, RawVehicle
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.color_family import classify_color_family, resolve_interior_swatch_hex
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    format_phone_display,
    format_phone_e164,
    normalize_hex_color,
    normalize_https_url,
    parse_iso_date,
    title_case,
)
from evfinder.normalize.geo import (
    GeoResolver,
    build_gzip_csv,
    derive_dealer_code,
    extract_city_state_from_address,
    extract_zip_from_address,
    haversine_miles,
    normalize_dealer_name,
)
from evfinder.normalize.pipeline import (
    filter_response_by_radius,
    normalize_inventory,
    resolve_search_origin,
)
from evfinder.schemas.models import Links, Media


def test_formatters() -> None:
    assert title_case("ATLAS WHITE") == "Atlas White"
    assert title_case("REAR WHEEL DRIVE") == "Rear Wheel Drive"
    assert title_case("ALL WHEEL DRIVE") == "All Wheel Drive"
    assert title_case("SEL") == "SEL"
    assert title_case("ONTARIO HYUNDAI") == "Ontario Hyundai"
    assert title_case("McGrath e-tron") == "McGrath e-tron"
    assert title_case("   ") is None

    assert format_currency(40545.0) == "$40,545"
    assert format_currency(1600) == "$1,600"
    assert format_currency(-500) == "-$500"
    assert format_currency(float("nan")) is None
    assert format_currency(None) is None

    assert format_phone_e164("7472337900") == "+17472337900"
    assert format_phone_e164("(310) 555-0100") == "+13105550100"
    assert format_phone_display("3105550100") == "(310) 555-0100"

    assert parse_iso_date("2026-06-30 07:00:00") == date(2026, 6, 30)
    assert parse_iso_date("2026-11-30T08:00:00") == date(2026, 11, 30)
    assert parse_iso_date("not-a-date") is None
    assert format_date(date(2026, 6, 30)) == "Jun 30 2026"
    assert format_date(date(2026, 11, 30)) == "Nov 30 2026"
    assert format_date(None) is None

    assert normalize_https_url("//s7d1.scene7.com/a/b") == "https://s7d1.scene7.com/a/b"
    assert normalize_https_url("www.example.com/vdp") == "https://www.example.com/vdp"
    assert normalize_https_url("http://insecure.example.com") is None
    assert normalize_https_url("javascript:alert(1)") is None

    assert normalize_hex_color("#203C40") == "#203c40"
    assert normalize_hex_color("nothex") is None


@pytest.mark.parametrize(
    ("exterior", "generic", "expected"),
    [
        (None, None, None),
        ("", "blue", None),
        ("Digital Teal", "blue", "BLUE"),
        ("Atlas White", None, "WHITE"),
        ("Ice White", None, "WHITE"),
        ("Abyss Black", None, "BLACK"),
        ("Cyber Gray", None, "GRAY"),
        ("Silver Frost", None, "SILVER"),
        ("Hyper Blue", None, "BLUE"),
        ("Ultimate Red", None, "RED"),
        ("Forest Green", None, "GREEN"),
        ("Desert Bronze", None, "BROWN"),
        ("Solar Orange", None, "ORANGE_YELLOW"),
        ("Cosmic Mystery", None, "OTHER"),
    ],
)
def test_color_family_classifier(
    exterior: str | None, generic: str | None, expected: str | None
) -> None:
    assert classify_color_family(exterior, generic_color=generic) == expected


@pytest.mark.parametrize(
    ("interior", "upstream_hex", "expected"),
    [
        (None, None, None),
        ("", None, None),
        ("   ", None, None),
        ("Dark Green", "#123456", "#123456"),
        (None, "#ABCDEF", "#abcdef"),
        ("Dark Green", "https://s7d1.scene7.com/is/image/hyundai/swatch", "#2f3d34"),
        ("Black", None, "#1c1d20"),
        ("Ebony", None, "#1c1d20"),
        ("Gray", None, "#8d9094"),
        ("Light Gray", None, "#b2b5b8"),
        ("Stone Grey Microfiber/Wool", None, "#b2b5b8"),
        ("Dark Gray", None, "#43464b"),
        ("Charcoal", None, "#43464b"),
        ("Jet Black/Gray", None, "#55575b"),
        ("Beige", None, "#c7b89e"),
        ("Cashmere", None, "#c7b89e"),
        ("Tan", None, "#7a5338"),
        ("Castanea Natural Leather", None, "#7a5338"),
        ("Mocha Sensafin", None, "#4e392d"),
        ("Espresso", None, "#4e392d"),
        ("Ivory", None, "#e5e1d8"),
        ("Saturn Black / Off-White Vegan SynTex", None, "#e5e1d8"),
        ("White", None, "#e5e1d8"),
        ("Navy", None, "#24344d"),
        ("Denim Blue", None, "#375375"),
        ("Burgundy", None, "#5c1f28"),
        ("Jet Black w/ Adrenaline Red accents", None, "#8a222b"),
        ("Olive", None, "#4a5c47"),
        ("Unclassified Trim Code XYZ", None, None),
    ],
)
def test_interior_swatch_hex_resolution(
    interior: str | None, upstream_hex: str | None, expected: str | None
) -> None:
    assert resolve_interior_swatch_hex(interior, upstream_hex=upstream_hex) == expected


def test_haversine_and_geo_ladder_and_sanity_demotion(
    tmp_path: Path, fixed_clock: FixedClock
) -> None:
    # UPS-008: LA <-> NYC within 2400-2500 mi; same point is 0.
    la_nyc = haversine_miles(34.0522, -118.2437, 40.7128, -74.0060)
    assert 2400 <= la_nyc <= 2500
    assert haversine_miles(34.0522, -118.2437, 34.0522, -118.2437) == pytest.approx(0.0)

    # Build offline geo dataset on disk.
    geo_dir = tmp_path / "geo"
    (geo_dir / "dealers").mkdir(parents=True)
    (geo_dir / "zip5.csv.gz").write_bytes(
        build_gzip_csv(
            [
                {"zip": "90210", "lat": "34.0901", "lon": "-118.4065"},
                {"zip": "91401", "lat": "34.1808", "lon": "-118.4489"},
            ],
            ["zip", "lat", "lon"],
        )
    )
    (geo_dir / "places.csv.gz").write_bytes(
        build_gzip_csv(
            [{"city": "Van Nuys", "state": "CA", "lat": "34.1867", "lon": "-118.4490"}],
            ["city", "state", "lat", "lon"],
        )
    )
    (geo_dir / "dealers" / "hyundai.json").write_text(
        json.dumps(
            {
                "hyundai:CA393": {"lat": 34.1743, "lon": -118.4482},
                "hyundai:BAD": {"lat": 40.7128, "lon": -74.0060},
            }
        )
    )

    resolver = GeoResolver.from_dir(geo_dir)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")

    # 1. EXACT wins over registry/ZIP/CITY
    g_exact = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:CA393",
        dealer=RawDealer(
            raw_code="CA393",
            name="Keyes",
            zip="91401",
            city="Van Nuys",
            state="CA",
            lat=34.17,
            lon=-118.44,
        ),
        geo_registry_allowed=True,
        search_zip="90210",
        reported_distance_miles=6.3,
        drift=drift,
    )
    assert g_exact.precision == "EXACT"

    # 2. ADDRESS from registry when no upstream lat/lon
    g_addr = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:CA393",
        dealer=RawDealer(raw_code="CA393", name="Keyes", zip="91401", city="Van Nuys", state="CA"),
        geo_registry_allowed=True,
        search_zip="90210",
        reported_distance_miles=6.3,
        drift=drift,
    )
    assert g_addr.precision == "ADDRESS"

    # Registry skipped when geo_registry_allowed=False (e.g. Ford) -> falls to ZIP.
    g_zip = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:CA393",
        dealer=RawDealer(raw_code="CA393", name="Keyes", zip="91401", city="Van Nuys", state="CA"),
        geo_registry_allowed=False,
        search_zip="90210",
        reported_distance_miles=6.3,
        drift=drift,
    )
    assert g_zip.precision == "ZIP"

    # 4. CITY when ZIP missing
    g_city = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:NOZIP",
        dealer=RawDealer(raw_code="NOZIP", name="Keyes", city="Van Nuys", state="CA"),
        geo_registry_allowed=True,
    )
    assert g_city.precision == "CITY"

    # 5. NONE when nothing resolves
    g_none = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:NONE",
        dealer=RawDealer(raw_code="NONE", name="Unknown"),
        geo_registry_allowed=True,
    )
    assert g_none.precision == "NONE" and g_none.lat is None and g_none.lon is None

    # Distance sanity check demotes mismatched ADDRESS coordinate (>400 mi off) to ZIP + raises 1 drift event.
    g_demoted = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:BAD",
        dealer=RawDealer(raw_code="BAD", name="Bad Reg", zip="91401"),
        geo_registry_allowed=True,
        search_zip="90210",
        reported_distance_miles=6.3,
        drift=drift,
    )
    assert g_demoted.precision == "ZIP"
    assert len(drift.events) == 1
    assert drift.events[0]["driftKind"] == "DEALER_GEO_MISMATCH"

    # Stable hash dealerCode when raw_code is absent.
    h1 = derive_dealer_code(
        "hyundai", RawDealer(raw_code=None, name="Test Dealer", city="LA", state="CA", zip="90210")
    )
    h2 = derive_dealer_code(
        "hyundai", RawDealer(raw_code=None, name="test dealer", city="la", state="ca", zip="90210")
    )
    assert h1 == h2 and h1.startswith("hyundai:h-")


def test_pipeline_year_window_drift_dedup_and_radius_filtering(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    adapter = HyundaiAdapter()
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")

    def mk_raw(vin: str, year: int, dist: float | None, dealer_cd: str = "CA1") -> RawVehicle:
        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim="Limited",
            exterior_color="ATLAS WHITE",
            exterior_generic_color="white",
            exterior_swatch_hex="#ffffff",
            interior_color="BLACK",
            drivetrain="RWD",
            drivetrain_label="Rear Wheel Drive",
            msrp=48000.0,
            advertised_price=47000.0,
            availability_status="IN_STOCK",
            availability_label="Available Now",
            availability_date=None,
            seller_type="DEALER",
            dealer=RawDealer(raw_code=dealer_cd, name="Test Hyundai"),
            distance_miles=dist,
            upstream_days_on_lot=None,
            media=Media(hotlink_only=True),
            links=Links(),
            detail_ref="ref",
        )

    parsed = ParsedInventory(
        vehicles=(
            mk_raw("7YAKR4DA8VY000001", 2024, 5.0),  # below window -> dropped
            mk_raw("7YAKR4DA8VY000002", 2026, 8.0, "CA1"),  # kept
            mk_raw("7YAKR4DA8VY000002", 2026, 9.0, "CA2"),  # duplicate VIN -> dropped
            mk_raw("7YAKR4DA8VY000003", 2028, 12.0, "CA3"),  # unlisted >= 2025 -> kept + drift
            mk_raw("7YAKR4DA8VY000004", 2027, 45.0, "CA4"),  # beyond bucket 25 -> dropped
            mk_raw("7YAKR4DA8VY000005", 2027, None, "CA5"),  # unknown distance -> kept, sorted last
        ),
        total_reported=6,
    )
    query = AdapterQuery(model=model, years=(2025, 2026, 2027), zip="90210", radius_mi=25)
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=query,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    assert [v.vin for v in resp.vehicles] == [
        "7YAKR4DA8VY000002",
        "7YAKR4DA8VY000003",
        "7YAKR4DA8VY000005",
    ]
    assert set(resp.dealers.keys()) == {"hyundai:CA1", "hyundai:CA3", "hyundai:CA5"}
    assert len(drift.events) == 1
    assert drift.events[0]["driftKind"] == "UNLISTED_MODEL_YEAR"

    # Radius filter to 10 mi drops the 12 mi vehicle and its dealer, keeps unknown distance.
    narrowed = filter_response_by_radius(resp, radius=10)
    assert [v.vin for v in narrowed.vehicles] == ["7YAKR4DA8VY000002", "7YAKR4DA8VY000005"]
    assert set(narrowed.dealers.keys()) == {"hyundai:CA1", "hyundai:CA5"}
    assert narrowed.query.radius == 10
    assert narrowed.meta.returned == 2
    assert narrowed.meta.origin is None

    # With ZIP centroids loaded, meta.origin carries {zip, lat, lng} and survives radius filtering (VIEW-004).
    geo_with_zip = GeoResolver(zip5={"90210": (34.100517, -118.41463)})
    with_origin = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=query,
        geo_resolver=geo_with_zip,
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    assert with_origin.meta.origin is not None
    assert with_origin.meta.origin.zip == "90210"
    assert with_origin.meta.origin.lat == pytest.approx(34.10052)
    assert with_origin.meta.origin.lng == pytest.approx(-118.41463)

    narrowed_with_origin = filter_response_by_radius(with_origin, radius=10)
    assert narrowed_with_origin.meta.origin == with_origin.meta.origin

    assert resolve_search_origin(geo_with_zip, "90210") == with_origin.meta.origin
    assert resolve_search_origin(geo_with_zip, "00501") is None


def test_committed_offline_zip5_dataset_loads_major_us_zips() -> None:
    """SRCH-007 / VIEW-004: committed offline US Census ZCTA dataset resolves search origins."""
    geo_dir = Path(__file__).resolve().parents[3] / "data" / "geo"
    resolver = GeoResolver.from_dir(geo_dir)
    assert (geo_dir / "zip5.csv.gz").is_file()

    bh = resolver.lookup_zip("90210")
    assert bh is not None and bh.precision == "ZIP"
    assert bh.lat is not None and bh.lon is not None
    assert 34.0 <= bh.lat <= 34.2
    assert -118.5 <= bh.lon <= -118.3

    # Leading-zero ZIPs preserve exact 5-digit keys.
    ma = resolver.lookup_zip("01010")
    assert ma is not None and ma.lat is not None and ma.lon is not None
    assert 42.0 <= ma.lat <= 42.3

    nyc = resolver.lookup_zip("10036")
    assert nyc is not None and nyc.lat is not None and nyc.lon is not None
    assert 40.7 <= nyc.lat <= 40.85

    # Non-ZCTA USPS unique ZIP returns None cleanly (never crashes).
    assert resolver.lookup_zip("00501") is None


@pytest.mark.parametrize(
    ("address", "expected_zip"),
    [
        ("5746 Van Nuys Blvd, Van Nuys, CA 91401", "91401"),
        ("5746 Van Nuys Blvd, Van Nuys, CA 91401-1234", "91401"),
        ("123 Main St, Holtsville, NY 00501, USA", "00501"),
        ("123 Main St, Beverly Hills, 90210", "90210"),
        ("123 Main St, Beverly Hills, 90210-4321, United States", "90210"),
        # 5-digit house numbers and suite numbers must NEVER be misread as ZIP codes.
        ("20433 Hawthorne Blvd", None),
        ("10919 Sepulveda Blvd", None),
        ("10901 183rd St", None),
        ("123 Main St, Suite 10001", None),
        ("123 Main St, XX 90210", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_zip_from_address(address: str | None, expected_zip: str | None) -> None:
    assert extract_zip_from_address(address) == expected_zip


@pytest.mark.parametrize(
    ("address", "expected_place"),
    [
        ("5746 Van Nuys Blvd, Van Nuys, CA 91401", ("Van Nuys", "CA")),
        ("801 Santa Monica Blvd, Santa Monica, CA", ("Santa Monica", "CA")),
        ("801 Santa Monica Blvd, Santa Monica, CA 90401, USA", ("Santa Monica", "CA")),
        ("100 Congress Ave, Austin TX 78701", ("Austin", "TX")),
        ("Austin, TX", ("Austin", "TX")),
        ("5746 Van Nuys Blvd", None),
        ("123 Main St, Nowhere, ZZ 99999", None),
        ("", None),
        (None, None),
    ],
)
def test_extract_city_state_from_address(
    address: str | None, expected_place: tuple[str, str] | None
) -> None:
    assert extract_city_state_from_address(address) == expected_place


@pytest.mark.parametrize(
    ("case_id", "dealer_code", "dealer", "geo_registry_allowed", "expected_precision"),
    [
        (
            "exact_wins_over_all",
            "hyundai:CA393",
            RawDealer(
                raw_code="CA393",
                name="Keyes Hyundai",
                address="5746 Van Nuys Blvd, Van Nuys, CA 91401",
                city="Los Angeles",
                state="CA",
                zip="91401",
                lat=34.174,
                lon=-118.448,
            ),
            True,
            "EXACT",
        ),
        (
            "address_from_canonical_registry",
            "hyundai:CA393",
            RawDealer(raw_code="CA393", name="Keyes Hyundai", address="5746 Van Nuys Blvd"),
            True,
            "ADDRESS",
        ),
        (
            "address_from_bare_code_and_lng_key",
            "hyundai:BARE1",
            RawDealer(raw_code="BARE1", name="Bare Code Hyundai", address="100 Main St"),
            True,
            "ADDRESS",
        ),
        (
            "zip_from_structured_field_when_registry_disallowed",
            "hyundai:CA393",
            RawDealer(
                raw_code="CA393",
                name="Ford-like Dealer",
                zip="91401",
                city="Los Angeles",
                state="CA",
            ),
            False,
            "ZIP",
        ),
        (
            "zip_extracted_from_address_when_zip_field_missing",
            "hyundai:ADDRZIP",
            RawDealer(
                raw_code="ADDRZIP",
                name="Address ZIP Dealer",
                address="801 Santa Monica Blvd, Santa Monica, CA 90401",
            ),
            True,
            "ZIP",
        ),
        (
            "city_from_structured_fields_when_zip_absent",
            "hyundai:CITYONLY",
            RawDealer(raw_code="CITYONLY", name="City Dealer", city="Santa Monica", state="CA"),
            True,
            "CITY",
        ),
        (
            "city_extracted_from_address_when_zip_and_city_fields_absent",
            "hyundai:ADDRCITY",
            RawDealer(
                raw_code="ADDRCITY",
                name="Address City Dealer",
                address="801 Santa Monica Blvd, Santa Monica, CA",
            ),
            True,
            "CITY",
        ),
        (
            "street_only_5digit_house_number_resolves_none",
            "hyundai:STREETONLY",
            RawDealer(
                raw_code="STREETONLY",
                name="South Bay Hyundai",
                address="20433 Hawthorne Blvd",
            ),
            True,
            "NONE",
        ),
        (
            "invalid_upstream_lat_falls_down_ladder",
            "hyundai:BADLAT",
            RawDealer(
                raw_code="BADLAT",
                name="Bad Lat Dealer",
                address="801 Santa Monica Blvd, Santa Monica, CA 90401",
                lat=999.0,
                lon=-118.5,
            ),
            True,
            "ZIP",
        ),
    ],
)
def test_ups011_geo_ladder_all_rungs(
    tmp_path: Path,
    case_id: str,
    dealer_code: str,
    dealer: RawDealer,
    geo_registry_allowed: bool,
    expected_precision: str,
) -> None:
    """UPS-011: table-driven verification of every ladder rung (EXACT, ADDRESS, ZIP, CITY, NONE)."""
    del case_id
    geo_dir = tmp_path / "geo"
    (geo_dir / "dealers").mkdir(parents=True)
    (geo_dir / "zip5.csv.gz").write_bytes(
        build_gzip_csv(
            [
                {"zip": "90210", "lat": "34.10052", "lon": "-118.41463"},
                {"zip": "90401", "lat": "34.01480", "lon": "-118.49390"},
                {"zip": "91401", "lat": "34.18080", "lon": "-118.44890"},
            ],
            ["zip", "lat", "lon"],
        )
    )
    (geo_dir / "places.csv.gz").write_bytes(
        build_gzip_csv(
            [
                {"city": "Los Angeles", "state": "CA", "lat": "34.01939", "lon": "-118.41083"},
                {"city": "Santa Monica", "state": "CA", "lat": "34.01091", "lon": "-118.49824"},
            ],
            ["city", "state", "lat", "lon"],
        )
    )
    (geo_dir / "dealers" / "hyundai.json").write_text(
        json.dumps(
            {
                "hyundai:CA393": {"lat": 34.17473, "lon": -118.44861},
                "BARE1": {"lat": 34.01547, "lng": -118.49635},
            }
        ),
        encoding="utf-8",
    )

    resolver = GeoResolver.from_dir(geo_dir)
    geo = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code=dealer_code,
        dealer=dealer,
        geo_registry_allowed=geo_registry_allowed,
        search_zip="90210",
        reported_distance_miles=6.3,
    )
    assert geo.precision == expected_precision
    if expected_precision == "NONE":
        assert geo.lat is None and geo.lon is None
    else:
        assert geo.lat is not None and geo.lon is not None


def test_committed_offline_places_and_dealer_registry_hygiene() -> None:
    """UPS-011: committed places.csv.gz and dealers/*.json validate, exclude Ford, and carry no PII."""
    geo_dir = Path(__file__).resolve().parents[3] / "data" / "geo"
    places_path = geo_dir / "places.csv.gz"
    dealers_dir = geo_dir / "dealers"
    assert places_path.is_file()
    assert dealers_dir.is_dir()

    dealer_files = sorted(dealers_dir.glob("*.json"))
    assert any(p.name == "hyundai.json" for p in dealer_files)
    assert all(p.stem.lower() != "ford" for p in dealer_files)

    allowed_fields = {"dealerCode", "name", "address", "city", "state", "zip", "lat", "lon"}
    for path in dealer_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and len(data) > 0
        for code, entry in data.items():
            assert not code.lower().startswith("ford:")
            assert isinstance(entry, dict)
            assert set(entry.keys()).issubset(allowed_fields)
            assert entry.get("dealerCode") == code
            assert -90.0 <= float(entry["lat"]) <= 90.0
            assert -180.0 <= float(entry["lon"]) <= 180.0

    resolver = GeoResolver.from_dir(geo_dir)
    # Registry lookup resolves seeded LA Hyundai dealer at ADDRESS precision.
    ca393 = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:CA393",
        dealer=RawDealer(
            raw_code="CA393", name="Keyes Hyundai Of Van Nuys", address="5746 Van Nuys Blvd"
        ),
        geo_registry_allowed=True,
        search_zip="90210",
        reported_distance_miles=6.3,
    )
    assert ca393.precision == "ADDRESS"
    assert ca393.lat == pytest.approx(34.17473)
    assert ca393.lon == pytest.approx(-118.44861)

    # Committed Census places.csv.gz resolves city/state dealers offline at CITY precision.
    for city, state in [
        ("Santa Monica", "CA"),
        ("Austin", "TX"),
        ("Salt Lake City", "UT"),
        ("New York", "NY"),
    ]:
        g_city = resolver.resolve_dealer(
            make_slug="hyundai",
            dealer_code="hyundai:UNLISTED",
            dealer=RawDealer(
                raw_code="UNLISTED",
                name="Sample Dealer",
                address=f"100 Main St, {city}, {state}",
            ),
            geo_registry_allowed=True,
        )
        assert g_city.precision == "CITY", f"Expected CITY precision for {city}, {state}"
        assert g_city.lat is not None and g_city.lon is not None

    # Committed Overture offline registries validate, exclude Ford, and resolve non-LA dealers offline.
    overture_files = sorted(dealers_dir.glob("*.overture.json.gz"))
    assert any(p.name == "hyundai.overture.json.gz" for p in overture_files)
    assert all(not p.name.lower().startswith("ford.") for p in overture_files)
    for path in overture_files:
        payload = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        assert payload["schemaVersion"] == 1
        assert "CDLA-Permissive-2.0" in payload["licenses"]
        assert payload["count"] == len(payload["dealers"]) > 500

    # Non-LA dealer resolved from hyundai.overture.json.gz (not in LA override file).
    nyc_dealer = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:NY110",
        dealer=RawDealer(
            raw_code="NY110", name="Advantage Hyundai", address="430-440 Plainview Road"
        ),
        geo_registry_allowed=True,
        search_zip="10001",
        reported_distance_miles=25.9,
    )
    assert nyc_dealer.precision == "ADDRESS"
    assert nyc_dealer.lat == pytest.approx(40.76977, abs=0.01)
    assert nyc_dealer.lon == pytest.approx(-73.50312, abs=0.01)

    # Hand-kept override IL098 resolves Castle Hyundai Downers Grove even though absent from Overture.
    il098 = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:IL098",
        dealer=RawDealer(
            raw_code="IL098", name="Castle Hyundai Downers Grove", address="1866 Ogden Ave"
        ),
        geo_registry_allowed=True,
        search_zip="60601",
        reported_distance_miles=22.0,
    )
    assert il098.precision == "ADDRESS"
    assert il098.lat == pytest.approx(41.80773, abs=0.01)
    assert il098.lon == pytest.approx(-88.03403, abs=0.01)


def test_overture_name_normalization_tiebreaks_sanity_fallback_and_unmatched_drift(
    tmp_path: Path, fixed_clock: FixedClock
) -> None:
    """UPS-011 / Q37: name-primary matching, tie-breakers, candidate fallback, and privacy-safe drift."""
    tokens, full_norm, compact = normalize_dealer_name(
        "AutoNation Hyundai O'Hare, LLC", make_slug="hyundai"
    )
    assert tokens == frozenset({"autonation", "ohare"})
    assert "hyundai" in full_norm
    assert compact == "autonationohare"

    tokens_st, _, _ = normalize_dealer_name("St. Paul Hyu Motors Inc.", make_slug="hyundai")
    assert tokens_st == frozenset({"paul", "saint"})

    geo_dir = tmp_path / "geo"
    (geo_dir / "dealers").mkdir(parents=True)
    (geo_dir / "zip5.csv.gz").write_bytes(
        build_gzip_csv(
            [
                {"zip": "33101", "lat": "25.77976", "lon": "-80.19876"},
                {"zip": "60601", "lat": "41.88515", "lon": "-87.62151"},
                {"zip": "33317", "lat": "26.13500", "lon": "-80.20300"},
            ],
            ["zip", "lat", "lon"],
        )
    )
    (geo_dir / "dealers" / "hyundai.json").write_text(
        json.dumps({"hyundai:FL999": {"lat": 25.80000, "lon": -80.20000}}),
        encoding="utf-8",
    )

    overture_payload = {
        "schemaVersion": 1,
        "make": "hyundai",
        "release": "2026-11-18.0",
        "licenses": ["CDLA-Permissive-2.0"],
        "count": 7,
        "dealers": [
            # Override precedence check: same name in Overture at different coord; hyundai.json must win.
            {
                "id": "ov-override-loser",
                "name": "Override Hyundai",
                "tokens": ["override"],
                "street": "1 Override St",
                "city": "Miami",
                "state": "FL",
                "zip5": "33101",
                "lat": 25.90000,
                "lon": -80.30000,
                "domain": None,
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            # Tie-break #1 (street): two identical-score "Rick Case Hyundai" entries in FL.
            {
                "id": "ov-rc-davie",
                "name": "Rick Case Hyundai Davie",
                "tokens": ["case", "davie", "rick"],
                "street": "3550 Weston Rd",
                "city": "Davie",
                "state": "FL",
                "zip5": "33331",
                "lat": 26.07606,
                "lon": -80.36168,
                "domain": "rickcasehyundaidavie.com",
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            {
                "id": "ov-rc-plantation",
                "name": "Rick Case Hyundai Plantation",
                "tokens": ["case", "plantation", "rick"],
                "street": "925 N State Rd 7",
                "city": "Plantation",
                "state": "FL",
                "zip5": "33317",
                "lat": 26.13470,
                "lon": -80.20311,
                "domain": "ftlauderdalehyundai.com",
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            # Tie-break #2 (domain): two identical-name entries with no matching street.
            {
                "id": "ov-dom-wrong",
                "name": "Bayview Hyundai",
                "tokens": ["bayview"],
                "street": "10 First St",
                "city": "Miami",
                "state": "FL",
                "zip5": "33101",
                "lat": 25.78500,
                "lon": -80.21000,
                "domain": "otherbayview.com",
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            {
                "id": "ov-dom-right",
                "name": "Bayview Hyundai",
                "tokens": ["bayview"],
                "street": "20 Second St",
                "city": "Miami",
                "state": "FL",
                "zip5": "33101",
                "lat": 25.81000,
                "lon": -80.19500,
                "domain": "bayviewhyundai.com",
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            # Distance sanity check fallback: higher name match is 150 mi away -> demoted, tries next candidate!
            {
                "id": "ov-sanity-far",
                "name": "Gerald Hyundai Of Countryside",
                "tokens": ["countryside", "gerald"],
                "street": "999 Far Rd",
                "city": "Springfield",
                "state": "IL",
                "zip5": "62701",
                "lat": 39.78172,
                "lon": -89.65015,
                "domain": None,
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
            {
                "id": "ov-sanity-near",
                "name": "Gerald Hyundai",
                "tokens": ["gerald"],
                "street": "5631 S Lagrange Rd",
                "city": "Countryside",
                "state": "IL",
                "zip5": "60525",
                "lat": 41.78734,
                "lon": -87.86787,
                "domain": None,
                "category": "auto_dealer",
                "release": "2026-11-18.0",
            },
        ],
    }
    (geo_dir / "dealers" / "hyundai.overture.json.gz").write_bytes(
        gzip.compress(json.dumps(overture_payload).encode("utf-8"))
    )

    resolver = GeoResolver.from_dir(geo_dir)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")

    # 1. Override by dealerCode beats Overture name match.
    g_ovr = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:FL999",
        dealer=RawDealer(raw_code="FL999", name="Override Hyundai"),
        geo_registry_allowed=True,
        search_zip="33101",
        reported_distance_miles=1.4,
        drift=drift,
    )
    assert g_ovr.precision == "ADDRESS"
    assert g_ovr.lat == pytest.approx(25.80000)

    # 2. Street tie-breaker separates equal-name Rick Case Plantation vs Davie.
    g_st = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:FL005",
        dealer=RawDealer(
            raw_code="FL005", name="Rick Case Hyundai", address="925 North State Road 7"
        ),
        geo_registry_allowed=True,
        search_zip="33101",
        reported_distance_miles=24.6,
        drift=drift,
    )
    assert g_st.precision == "ADDRESS"
    assert g_st.lat == pytest.approx(26.13470)

    # 3. Domain tie-breaker via vdp_url separates identical-name Bayview Hyundai entries.
    g_dom = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:FL009",
        dealer=RawDealer(raw_code="FL009", name="Bayview Hyundai", address="999 Unknown Way"),
        geo_registry_allowed=True,
        search_zip="33101",
        reported_distance_miles=2.0,
        vdp_url="https://www.bayviewhyundai.com/inventory/new-123",
        drift=drift,
    )
    assert g_dom.precision == "ADDRESS"
    assert g_dom.lat == pytest.approx(25.81000)

    # 4. geo_registry_allowed=False (e.g. Ford policy) skips BOTH override and Overture -> falls to ZIP.
    g_no_reg = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:FL005",
        dealer=RawDealer(
            raw_code="FL005",
            name="Rick Case Hyundai",
            address="925 North State Road 7, Plantation, FL 33317",
        ),
        geo_registry_allowed=False,
        search_zip="33101",
        reported_distance_miles=24.6,
        drift=drift,
    )
    assert g_no_reg.precision == "ZIP"

    # 5. Distance sanity failure on top Overture candidate demotes it and tries the next candidate!
    g_fb = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:IL104",
        dealer=RawDealer(
            raw_code="IL104",
            name="Gerald Hyundai Of Countryside",
            address="5631 S Lagrange Road",
        ),
        geo_registry_allowed=True,
        search_zip="60601",
        reported_distance_miles=14.5,
        drift=drift,
    )
    assert g_fb.precision == "ADDRESS"
    assert g_fb.lat == pytest.approx(41.78734)
    assert any(
        ev["driftKind"] == "DEALER_GEO_MISMATCH" and ev["driftValue"] == "hyundai:IL104"
        for ev in drift.events
    )

    # 6. Unmatched dealer logs DEALER_GEO_UNMATCHED with code + name ONLY (never user ZIP!).
    g_miss = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:TX777",
        dealer=RawDealer(raw_code="TX777", name="Nonexistent Lone Star Hyundai"),
        geo_registry_allowed=True,
        search_zip="33101",
        reported_distance_miles=12.0,
        drift=drift,
    )
    assert g_miss.precision == "NONE"
    unmatched_events = [ev for ev in drift.events if ev["driftKind"] == "DEALER_GEO_UNMATCHED"]
    assert len(unmatched_events) == 1
    assert unmatched_events[0]["driftValue"] == "hyundai:TX777"
    assert "Nonexistent Lone Star Hyundai" in (unmatched_events[0].get("detail") or "")
    assert "33101" not in json.dumps(unmatched_events[0])

    # 7. Unmatched dealer with ZIP fallback still records DEALER_GEO_UNMATCHED (zero user ZIP).
    g_zip_drift = resolver.resolve_dealer(
        make_slug="hyundai",
        dealer_code="hyundai:FL888",
        dealer=RawDealer(
            raw_code="FL888",
            name="Brand New Coral Hyundai",
            address="100 Miracle Mile, Plantation, FL 33317",
        ),
        geo_registry_allowed=True,
        search_zip="33101",
        reported_distance_miles=24.6,
        drift=drift,
    )
    assert g_zip_drift.precision == "ZIP"
    unmatched_events = [ev for ev in drift.events if ev["driftKind"] == "DEALER_GEO_UNMATCHED"]
    assert len(unmatched_events) == 2
    assert unmatched_events[1]["driftValue"] == "hyundai:FL888"
    assert "Brand New Coral Hyundai" in (unmatched_events[1].get("detail") or "")
    assert "33101" not in json.dumps(unmatched_events[1])
