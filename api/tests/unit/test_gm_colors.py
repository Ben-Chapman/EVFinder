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

"""Unit tests for GM RPO paint/trim color resolution ([MFR-CHE], [MFR-GMC], [MFR-CAD], [RES-001], [UPS-007]).

Ports all pinned color behaviors from legacy ``cadillacMappings.test.js`` and ``gmc.test.js``
to canonical server-side color resolution (``None`` instead of ``"N/A"`` or raw option codes).
"""

from __future__ import annotations

import pytest

from evfinder.adapters.base import DriftObservation
from evfinder.adapters.gm_colors import (
    CADILLAC_EXTERIOR_COLORS,
    CADILLAC_INTERIOR_COLORS,
    GMC_INTERIOR_BY_TRIM,
    GmColorFacets,
    extract_gm_image_codes,
    resolve_gm_colors,
)

ESCALADE_IQ_IMAGE_URL = (
    "https://cgi.cadillac.com/mmgprod-us/dynres/prove/image.gen?i=2025/6T35726/6T35726__1SF/"
    "GAB_0ST_1NF_1SF_1SZ_2NF_2ST_3ST_41T_4NK_4ST_5A7_5AV_5FC_5RC_5ST_5ZC_65C_6X1_7X1_8X2_9L3_"
    "9X2_A2X_A45_A7K_AGG_AHV_AKO_AL0_AQ9_ARU_AS1_AS2_AS8_ASD_ATH_ATN_AU3_AVI_AVK_AVU_AXP_AZA_"
    "B30_B7K_BKL_BOY_BTT_BTV_C24_C25_C49_C69_C7G_CAV_CE1_CLR_CMO_CPL_CTB_CTT_CWA_D07_D75_DEA_"
    "DEH_DRZ_EF7_EMI_EN0_EPH_ETN_F47_FJP_FX3_GIC_H7D_HD7_HS1_IKP_IVE_J26_J77_JAD_JCF_JL1_JSZ_"
    "K28_K6J_K7B_KAM_KCD_KD4_KEJ_KI3_KI4_KPB_KRV_KSG_KTI_KU9_KV9_KWP_LHD_LPA_MAH_MF1_N06_N38_"
    "N50_NAM_NCG_NDC_NF6_NKF_NKR_NWM_NYS_NYU_P8N_PDB_PDF_PSC_PZ8_QMP_R6Y_R9M_R9N_RFD_RIA_RIK_"
    "RJJ_RSR_RYO_S0M_S3I_S80_SF7_SFE_SLM_SP9_T7Z_T87_T95_TAU_TCP_TDM_TGC_TLG_TQ5_TR7_U2K_U5G_"
    "UBC_UCB_UCV_UE1_UEN_UEU_UFB_UG1_UGN_UH5_UH6_UJN_UK3_UKI_UKK_UKL_UKT_UKZ_ULM_UMN_UOW_UQP_"
    "URB_URX_USK_UTJ_UTR_UTU_UTV_UTW_UUQ_UV2_UV6_UVX_UVZ_UW9_V8D_VGC_VK3_VRD_VRF_VRG_VRH_VRK_"
    "VRL_VRM_VRN_VRR_VSX_VV4_WLE_WMI_WNO_XFD_XL8_XRJ_YF5_YM8_Z75_Z82_Z95gmds4.jpg"
    "&v=deg43&std=true&country=US"
)


def test_extract_gm_image_codes_handles_long_short_and_empty_urls() -> None:
    assert extract_gm_image_codes(None) == ()
    assert extract_gm_image_codes("") == ()
    assert extract_gm_image_codes("https://example.com/no-underscores.jpg") == ()

    codes = extract_gm_image_codes(ESCALADE_IQ_IMAGE_URL)
    assert "GAB" in codes
    assert "1SF" in codes
    assert "H7D" in codes
    # Trailing gmds4 suffix stripped cleanly from final RPO token Z95.
    assert "Z95" in codes
    assert len(codes) > 50

    short_codes = extract_gm_image_codes("https://example.com/image/6T35726_1SC_GBA_H7D_test.jpg")
    assert short_codes == ("6T35726", "1SC", "GBA", "H7D", "test")

    # Single-character tokens are filtered out (ported cadillacMappings.test.js).
    filtered = extract_gm_image_codes("https://example.com/test_A_BC_DEF_GHIJ.jpg")
    assert "A" not in filtered
    assert filtered == ("test", "BC", "DEF", "GHIJ")

    # GMC prove/image.gen URL where model__trim segment precedes paint_options segment.
    gmc_url = (
        "https://cgi.gmc.com/mmgprod-us/dynres/prove/image.gen"
        "?i=2026/TT35743/TT35743__3VL/GBA_0ST_1NF.jpg"
    )
    assert extract_gm_image_codes(gmc_url) == ("GBA", "0ST", "1NF")

    # Percent-encoded %2F query parameter (emitted by URL scrubbers / query encoders).
    encoded_url = (
        "https://cgi.cadillac.com/mmgprod-us/dynres/prove/image.gen"
        "?i=2027%2F6MR26%2F6MR26__2SV%2FG3Y_0ST_EKH_YM8gmds4.jpg&v=deg43&std=true"
    )
    assert extract_gm_image_codes(encoded_url) == ("G3Y", "0ST", "EKH", "YM8")


def test_gm_color_facets_supports_alternate_shapes_and_strips_material_suffixes() -> None:
    empty = GmColorFacets.from_payload(None)
    assert empty.exterior == {}
    assert empty.interior == {}

    facets = GmColorFacets.from_payload(
        {
            "data": {
                "exteriorColor": [
                    {"values": "GBA", "displayValue": "Black Raven"},
                    {"value": ["GAB"], "displayValue": "Black Cherry Tintcoat"},
                    {"code": "GAI", "name": "Deep Space Metallic"},
                    {"values": ["G1", "G2"], "displayValue": "Shared Paint"},
                    {
                        "values": ["GBL"],
                        "displayValue": "Magnus Gray Matte – Not Available To Order",
                    },
                    {
                        "values": ["G7X"],
                        "displayValue": "Tide Metallic (no Longer Available To Order)",
                    },
                    {
                        "values": ["G3Y"],
                        "displayValue": "Deep Ocean Tintcoat (late And Extremely Limited Availability)",
                    },
                ],
                "interiorColor": [
                    {
                        "code": ["H7D"],
                        "label": "Black with Santorini Blue accents, Inteluxe seats with perforated inserts",
                    },
                    {
                        "values": ["EKV"],
                        "displayValue": "Black, Cloth seat trim",
                    },
                    {
                        "values": ["E2H"],
                        "displayValue": "Jet Black seat trim",
                    },
                ],
            }
        }
    )
    assert facets.exterior["GBA"] == "Black Raven"
    assert facets.exterior["GAB"] == "Black Cherry Tintcoat"
    assert facets.exterior["GAI"] == "Deep Space Metallic"
    assert facets.exterior["G1"] == "Shared Paint"
    assert facets.exterior["G2"] == "Shared Paint"
    assert facets.exterior["GBL"] == "Magnus Gray Matte"
    assert facets.exterior["G7X"] == "Tide Metallic"
    assert facets.exterior["G3Y"] == "Deep Ocean Tintcoat"
    assert facets.interior["H7D"] == "Black with Santorini Blue accents"
    assert facets.interior["EKV"] == "Black"
    assert facets.interior["E2H"] == "Jet Black"


def test_cadillac_color_resolution_ports_all_legacy_mapping_cases() -> None:
    # Verify static tables retain all pinned legacy codes.
    for ext_code in ("GBA", "GAB", "GAI", "GB8", "GXD"):
        assert ext_code in CADILLAC_EXTERIOR_COLORS
    for int_code in ("1SC", "1SF", "1SD", "EMY", "ENK", "H7D"):
        assert int_code in CADILLAC_INTERIOR_COLORS
    assert CADILLAC_EXTERIOR_COLORS["GBA"] == "Black Raven"
    assert CADILLAC_INTERIOR_COLORS["1SC"] == "Noir with Santorini Blue Accents"
    assert CADILLAC_INTERIOR_COLORS["H7D"] == "Backen Black with Santorini Accents"

    # 1. Empty input -> None (never "N/A"), or base color fallbacks when provided.
    drift: list[DriftObservation] = []
    assert resolve_gm_colors(
        brand="cadillac",
        image_url=None,
        facets=GmColorFacets(),
        drift=drift,
    ) == (None, None)

    assert resolve_gm_colors(
        brand="cadillac",
        image_url=None,
        facets=GmColorFacets(),
        base_exterior="Custom Exterior",
        base_interior="Custom Interior",
        drift=drift,
    ) == ("Custom Exterior", "Custom Interior")

    # 2. Package codes alone -> interior resolved from static table.
    assert resolve_gm_colors(
        brand="cadillac",
        image_url=None,
        facets=GmColorFacets(),
        package_codes=("1SF", "PDB"),
        drift=drift,
    ) == (None, "Noir with Santorini Blue Accents")

    # 3. Image URL resolves when package codes are unknown/missing.
    assert resolve_gm_colors(
        brand="cadillac",
        image_url="https://example.com/image/GBA_H7D_test.jpg",
        facets=GmColorFacets(),
        package_codes=("UNKNOWN",),
        drift=drift,
    ) == ("Black Raven", "Backen Black with Santorini Accents")

    # 4. Facets override static table.
    dynamic_facets = GmColorFacets.from_payload(
        {
            "facets": {
                "data": {
                    "exteriorColor": [
                        {"values": ["GBA"], "displayValue": "Dynamic Color From Facets"}
                    ]
                }
            }
        }
    )
    assert resolve_gm_colors(
        brand="cadillac",
        image_url=None,
        facets=dynamic_facets,
        package_codes=("GBA",),
        drift=drift,
    ) == ("Dynamic Color From Facets", None)

    # 5. ESCALADE IQ scenario: package 1SF overridden by specific H7D interior + GAB exterior in facets.
    esc_facets = GmColorFacets.from_payload(
        {
            "data": {
                "exteriorColor": [{"values": ["GAB"], "displayValue": "Black Cherry Tintcoat"}],
                "interiorColor": [
                    {"values": ["H7D"], "displayValue": "Backen Black with Santorini Accents"}
                ],
            }
        }
    )
    assert resolve_gm_colors(
        brand="cadillac",
        image_url=ESCALADE_IQ_IMAGE_URL,
        facets=esc_facets,
        package_codes=("1SF", "PDB", "PDF"),
        base_exterior="Red",
        drift=drift,
    ) == ("Black Cherry Tintcoat", "Backen Black with Santorini Accents")

    # 6. Combine package interior (1SC) + image exterior (GBA) with no facets.
    assert resolve_gm_colors(
        brand="cadillac",
        image_url="https://example.com/image/GBA_test.jpg",
        facets=GmColorFacets(),
        package_codes=("1SC",),
        drift=drift,
    ) == ("Black Raven", "Noir with Santorini Blue Accents")


@pytest.mark.parametrize(
    ("trim_name", "expected_interior"),
    [
        ("Elevation Standard Range", "After Dark (Black)"),
        ("Elevation Extended Range", "After Dark (Black)"),
        ("Denali Standard Range", "After Dark (Black)"),
        ("Denali Extended Range", "After Dark (Black)"),
        ("Extended Range Denali", "After Dark (Black)"),
        ("Max Range Denali", "After Dark (Black)"),
        ("AT4 Extended Range", "Forest Storm"),
        ("AT4 Max Range", "Forest Storm"),
        ("Denali Max Range", "Desert Dune"),
        ("2X", "Granite Drift"),
        ("3X", "Lunar Horizon (Jet Black/Light Grey)"),
    ],
)
def test_gmc_color_resolution_ports_trim_table_and_prefers_facets(
    trim_name: str, expected_interior: str
) -> None:
    assert trim_name in GMC_INTERIOR_BY_TRIM
    facets = GmColorFacets.from_payload(
        {
            "data": {
                "exteriorColor": [
                    {"displayValue": "Onyx Black", "values": ["GBA"]},
                    {"displayValue": "Deep Ocean Metallic", "values": ["GAI"]},
                ],
                "interiorColor": [],
            }
        }
    )
    drift: list[DriftObservation] = []
    ext, intr = resolve_gm_colors(
        brand="gmc",
        image_url="https://cgi.gmc.com/mmgprod-us/dynres/prove/image.gen?i=2026/TT35743/TT35743__3VL/GBA_0ST_1NF.jpg",
        facets=facets,
        trim=trim_name,
        base_exterior="Black",
        drift=drift,
    )
    assert ext == "Onyx Black"
    assert intr == expected_interior
    assert drift == []


def test_gmc_color_fallbacks_and_unknown_trim_drift() -> None:
    facets_with_interior = GmColorFacets.from_payload(
        {
            "data": {
                "exteriorColor": [{"displayValue": "Interstellar White", "values": ["GAZ"]}],
                "interiorColor": [
                    {
                        "displayValue": "Stealth Eclipse, Premium leather-alternative seating surfaces",
                        "values": ["HR5"],
                    }
                ],
            }
        }
    )
    drift: list[DriftObservation] = []
    # Live GMC facet interior code HR5 wins over static trim table for 2X ("Granite Drift").
    assert resolve_gm_colors(
        brand="gmc",
        image_url="https://cgi.gmc.com/mmgprod-us/dynres/prove/image.gen?i=2026/TT35743/TT35743__1SC/GAZ_0ST_HR5_Z88gmds4.jpg",
        facets=facets_with_interior,
        trim="2X",
        base_exterior="White",
        drift=drift,
    ) == ("Interstellar White", "Stealth Eclipse")

    # Missing paint code in facets falls back to baseExteriorColor (never raw "GXX") and emits drift.
    drift.clear()
    ext, intr = resolve_gm_colors(
        brand="gmc",
        image_url="https://cgi.gmc.com/.../GXX_0ST.jpg",
        facets=GmColorFacets(),
        trim="Unknown Future Trim",
        base_exterior="Gray",
        drift=drift,
    )
    assert ext == "Gray"
    assert intr is None
    kinds = {(d.kind, d.value) for d in drift}
    assert ("UNMAPPED_COLOR_CODE", "GXX") in kinds
    assert ("UNMAPPED_TRIM_INTERIOR", "Unknown Future Trim") in kinds

    # Missing facets and missing baseExteriorColor -> None (not "N/A" or raw code).
    drift.clear()
    assert resolve_gm_colors(
        brand="gmc",
        image_url=None,
        facets=GmColorFacets(),
        trim=None,
        base_exterior=None,
        drift=drift,
    ) == (None, None)


def test_chevrolet_color_resolution_with_facets_present_and_absent() -> None:
    chevy_url = (
        "https://cgi.chevrolet.com/mmgprod-us/dynres/prove/image.gen"
        "?i=2026/1MB48/1MB48__2LT/GXD_0ST_1MP_EKV_YM8gmds4.jpg&v=deg43"
    )
    facets = GmColorFacets.from_payload(
        {
            "data": {
                "exteriorColor": [{"displayValue": "Sterling Gray Metallic", "values": ["GXD"]}],
                "interiorColor": [{"displayValue": "Black, Cloth seat trim", "values": ["EKV"]}],
            }
        }
    )
    drift: list[DriftObservation] = []
    assert resolve_gm_colors(
        brand="chevrolet",
        image_url=chevy_url,
        facets=facets,
        base_exterior="Gray",
        drift=drift,
    ) == ("Sterling Gray Metallic", "Black")
    assert drift == []

    # Without facets: exterior falls back to baseExteriorColor ("Gray", never raw "GXD") and
    # interior resolves EKV from Chevrolet static interior table.
    drift.clear()
    ext, intr = resolve_gm_colors(
        brand="chevrolet",
        image_url=chevy_url,
        facets=GmColorFacets(),
        base_exterior="Gray",
        drift=drift,
    )
    assert ext == "Gray"
    assert intr == "Black"
    assert DriftObservation(kind="UNMAPPED_COLOR_CODE", value="GXD") in drift
