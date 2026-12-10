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

"""Offline unit tests for scripts/geo/build_dealer_registry.py (UPS-011, zero network in CI)."""

from __future__ import annotations

import csv
import gzip
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "geo" / "build_dealer_registry.py"
_CONFIG_PATH = _REPO_ROOT / "scripts" / "geo" / "makes.json"


def _load_build_module() -> Any:
    spec = importlib.util.spec_from_file_location("build_dealer_registry", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sample_rows() -> list[dict[str, Any]]:
    return [
        # 1. Valid Hyundai auto_dealer with ISO-3166-2 state & ZIP+4
        {
            "id": "ov-ny-1",
            "name": "Advantage Hyundai",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "open",
            "confidence": 0.95,
            "street": "430 Plainview Rd",
            "city": "Hicksville",
            "state": "US-NY",
            "postcode": "11801-4372",
            "country": "US",
            "website": "https://www.advantagehyundai.com/",
            "lat": "40.76977",
            "lon": "-73.50312",
        },
        # 2. Duplicate same-name automotive_service within 0.05 mi -> must dedupe keeping auto_dealer
        {
            "id": "ov-ny-1-svc",
            "name": "Advantage Hyundai Service",
            "brand_name": "Hyundai",
            "basic_category": "automotive_service",
            "tax_primary": "automotive_service",
            "operating_status": "open",
            "confidence": 0.99,
            "street": "430 Plainview Rd",
            "city": "Hicksville",
            "state": "US-NY",
            "postcode": "11801",
            "country": "US",
            "website": "https://www.hyundaiusa.com/",
            "lat": "40.76990",
            "lon": "-73.50300",
        },
        # 3. Valid Hyundai in vehicle_parts_store (no auto_dealer duplicate) + apostrophe O'Hare
        {
            "id": "ov-il-1",
            "name": "AutoNation Hyundai O'Hare",
            "brand_name": "Hyundai",
            "basic_category": "vehicle_parts_store",
            "tax_primary": "auto_parts_store",
            "operating_status": "open",
            "confidence": 0.88,
            "street": "1509 S River Rd",
            "city": "Des Plaines",
            "state": "US-IL",
            "postcode": "60018",
            "country": "US",
            "website": "https://www.hyundaiusa.com/",
            "lat": "42.02586",
            "lon": "-87.87711",
        },
        # 4. Excluded: permanently_closed
        {
            "id": "ov-closed",
            "name": "Closed Hyundai",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "permanently_closed",
            "confidence": 0.9,
            "street": "1 Old Rd",
            "city": "Austin",
            "state": "US-TX",
            "postcode": "78701",
            "country": "US",
            "website": "",
            "lat": "30.2672",
            "lon": "-97.7431",
        },
        # 5. Excluded: excludeNamePatterns ("Hyundai Technology")
        {
            "id": "ov-tech",
            "name": "Hyundai Technology, Inc.",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "open",
            "confidence": 0.9,
            "street": "1964 W Corporate Way",
            "city": "Anaheim",
            "state": "US-CA",
            "postcode": "92801",
            "country": "US",
            "website": "",
            "lat": "33.8366",
            "lon": "-117.9518",
        },
        # 6. Excluded: non-US country
        {
            "id": "ov-ca-intl",
            "name": "Toronto Hyundai",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "open",
            "confidence": 0.9,
            "street": "2460 Dufferin St",
            "city": "Toronto",
            "state": "ON",
            "postcode": "M6B3P8",
            "country": "CA",
            "website": "",
            "lat": "43.7001",
            "lon": "-79.4163",
        },
        # 7. Excluded: forklift_dealer taxonomy
        {
            "id": "ov-forklift",
            "name": "Hyundai Forklift West",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "forklift_dealer",
            "operating_status": "open",
            "confidence": 0.9,
            "street": "100 Industrial Way",
            "city": "Phoenix",
            "state": "US-AZ",
            "postcode": "85001",
            "country": "US",
            "website": "",
            "lat": "33.4484",
            "lon": "-112.0740",
        },
        # 8. Ford dealer (config include=false by default; works when explicitly enabled)
        {
            "id": "ov-ford-1",
            "name": "Galpin Ford",
            "brand_name": "Ford",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "open",
            "confidence": 0.95,
            "street": "15505 Roscoe Blvd",
            "city": "North Hills",
            "state": "US-CA",
            "postcode": "91343",
            "country": "US",
            "website": "https://www.galpinford.com",
            "lat": "34.2216",
            "lon": "-118.4701",
        },
    ]


def test_build_dealer_registry_csv_fixture_dedupe_determinism_diff_and_ford_gating(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bdr = _load_build_module()

    csv_path = tmp_path / "fixture.csv"
    rows = _sample_rows()
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    out_dir = tmp_path / "out"

    # Verify committed config enables both hyundai and ford (Q39 Wave 1 Overture decision).
    real_cfg = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    by_slug = {m["slug"]: m for m in real_cfg["makes"]}
    assert by_slug["hyundai"]["include"] is True
    assert by_slug["ford"]["include"] is True

    # Local config with hyundai enabled and ford disabled tests include gating deterministically.
    test_cfg = {
        **real_cfg,
        "makes": [{**m, "include": False} if m["slug"] == "ford" else m for m in real_cfg["makes"]],
    }
    test_cfg_path = tmp_path / "makes.json"
    test_cfg_path.write_text(json.dumps(test_cfg), encoding="utf-8")

    # 1. Default run builds ONLY config include=true makes (hyundai; disabled make excluded).
    rc = bdr.main(
        [
            "--config",
            str(test_cfg_path),
            "--input",
            str(csv_path),
            "--out-dir",
            str(out_dir),
            "--release",
            "2026-11-18.0",
        ]
    )
    assert rc == 0
    hyu_path = out_dir / "hyundai.overture.json.gz"
    ford_path = out_dir / "ford.overture.json.gz"
    assert hyu_path.is_file()
    assert not ford_path.is_file()

    first_bytes = hyu_path.read_bytes()
    payload = json.loads(gzip.decompress(first_bytes).decode("utf-8"))
    assert payload["make"] == "hyundai"
    assert payload["release"] == "2026-11-18.0"
    assert payload["count"] == 2
    assert "CDLA-Permissive-2.0" in payload["licenses"]

    by_id = {d["id"]: d for d in payload["dealers"]}
    assert set(by_id.keys()) == {"ov-il-1", "ov-ny-1"}
    # Dedupe kept auto_dealer over higher-confidence automotive_service within 0.25 mi.
    assert by_id["ov-ny-1"]["category"] == "auto_dealer"
    assert by_id["ov-ny-1"]["state"] == "NY"
    assert by_id["ov-ny-1"]["zip5"] == "11801"
    assert by_id["ov-ny-1"]["domain"] == "advantagehyundai.com"
    assert by_id["ov-ny-1"]["tokens"] == ["advantage"]
    # Generic hyundaiusa.com domain stripped to None; O'Hare folded to `ohare`.
    assert by_id["ov-il-1"]["domain"] is None
    assert by_id["ov-il-1"]["tokens"] == ["autonation", "ohare"]

    # 2. Re-running on identical input produces byte-identical gzip output (mtime=0, sorted keys).
    rc2 = bdr.main(
        [
            "--config",
            str(test_cfg_path),
            "--input",
            str(csv_path),
            "--out-dir",
            str(out_dir),
            "--release",
            "2026-11-18.0",
        ]
    )
    assert rc2 == 0
    assert hyu_path.read_bytes() == first_bytes
    out_text = capsys.readouterr().out
    assert "+0 added, -0 removed, ~0 moved" in out_text

    # 3. Diff summary detects added, removed, and moved entries when fixture updates.
    rows_v2 = [
        {**rows[0], "lat": "40.78000", "lon": "-73.50312"},  # moved ~0.71 mi
        # ov-il-1 removed; new FL entry added
        {
            "id": "ov-fl-new",
            "name": "Braman Hyundai",
            "brand_name": "Hyundai",
            "basic_category": "auto_dealer",
            "tax_primary": "auto_dealer",
            "operating_status": "open",
            "confidence": 0.92,
            "street": "2001 NE 2nd Ave",
            "city": "Miami",
            "state": "US-FL",
            "postcode": "33137",
            "country": "US",
            "website": "https://www.bramanmiamihyundai.com",
            "lat": "25.79595",
            "lon": "-80.19063",
        },
    ]
    json_v2 = tmp_path / "fixture_v2.json"
    json_v2.write_text(json.dumps(rows_v2), encoding="utf-8")
    rc3 = bdr.main(
        [
            "--config",
            str(test_cfg_path),
            "--input",
            str(json_v2),
            "--out-dir",
            str(out_dir),
            "--dry-run",
        ]
    )
    assert rc3 == 0
    diff_out = capsys.readouterr().out
    assert "+1 added, -1 removed, ~1 moved" in diff_out
    assert "Braman Hyundai" in diff_out

    # 4. A disabled make cannot be built without --include-disabled, and builds when explicitly enabled.
    rc_ford_blocked = bdr.main(
        [
            "--config",
            str(test_cfg_path),
            "--make",
            "ford",
            "--input",
            str(csv_path),
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc_ford_blocked == 2
    assert not ford_path.is_file()

    rc_ford_ok = bdr.main(
        [
            "--config",
            str(test_cfg_path),
            "--make",
            "ford",
            "--include-disabled",
            "--input",
            str(csv_path),
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc_ford_ok == 0
    assert ford_path.is_file()
    ford_payload = json.loads(gzip.decompress(ford_path.read_bytes()).decode("utf-8"))
    assert ford_payload["count"] == 1
    assert ford_payload["dealers"][0]["name"] == "Galpin Ford"


def test_census_check_flags_disagreements_without_dropping() -> None:
    bdr = _load_build_module()
    entries = [
        bdr.DealerRegistryEntry(
            id="good-1",
            name="Advantage Hyundai",
            tokens=("advantage",),
            street="430 Plainview Rd",
            city="Hicksville",
            state="NY",
            zip5="11801",
            lat=40.76977,
            lon=-73.50312,
            domain="advantagehyundai.com",
            category="auto_dealer",
            release="2026-11-18.0",
        ),
        bdr.DealerRegistryEntry(
            id="dirty-1",
            name="South Shore Hyundai",
            tokens=("shore", "south"),
            street="360 W. Sunrise Highway",
            city="Valley Stream",
            state="NY",
            zip5="11581",
            lat=40.65630,
            lon=-73.59544,
            domain=None,
            category="auto_dealer",
            release="2026-11-18.0",
        ),
    ]

    def fake_census_post(_csv_bytes: bytes) -> str:
        return (
            '"good-1","430 Plainview Rd, Hicksville, NY, 11801","Match","Exact",'
            '"430 PLAINVIEW RD, HICKSVILLE, NY, 11801","-73.50310,40.76980","1","L"\n'
            '"dirty-1","360 W. Sunrise Highway, Valley Stream, NY, 11581","Match","Exact",'
            '"360 W SUNRISE HWY, VALLEY STREAM, NY, 11581","-73.71412,40.66289","2","R"\n'
        )

    report = bdr.run_census_check(entries, threshold_miles=1.0, post_fn=fake_census_post)
    assert report["checked"] == 2
    assert report["censusMatched"] == 2
    assert report["flaggedCount"] == 1
    assert report["flagged"][0]["id"] == "dirty-1"
    assert report["flagged"][0]["deltaMiles"] > 5.0
    # Entries list is untouched (flag only, never auto-drop).
    assert len(entries) == 2


def test_build_dealer_registry_local_parquet_fixture_when_duckdb_available(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")
    bdr = _load_build_module()

    csv_path = tmp_path / "seed.csv"
    pq_path = tmp_path / "seed.parquet"
    rows = _sample_rows()
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    con = duckdb.connect()
    con.execute(
        f"COPY (SELECT id, name, brand_name, basic_category, tax_primary, operating_status, "
        f"CAST(confidence AS DOUBLE) AS confidence, street, city, state, postcode, country, "
        f"website, CAST(lat AS DOUBLE) AS lat, CAST(lon AS DOUBLE) AS lon "
        f"FROM read_csv_auto('{csv_path}', all_varchar=true)) TO '{pq_path}' (FORMAT PARQUET)"
    )
    con.close()

    out_dir = tmp_path / "out_pq"
    rc = bdr.main(
        [
            "--config",
            str(_CONFIG_PATH),
            "--input",
            str(pq_path),
            "--out-dir",
            str(out_dir),
            "--release",
            "2026-11-18.0",
        ]
    )
    assert rc == 0
    payload = json.loads(
        gzip.decompress((out_dir / "hyundai.overture.json.gz").read_bytes()).decode("utf-8")
    )
    assert payload["count"] == 2
    assert {d["id"] for d in payload["dealers"]} == {"ov-il-1", "ov-ny-1"}
