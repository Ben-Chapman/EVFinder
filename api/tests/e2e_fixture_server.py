"""Deterministic offline fixture-backed EVFinder server for Playwright E2E tests (TST-005, TST-006).

Runs the real FastAPI app (serving the built web bundle + real catalog + Hyundai adapter) backed by
the committed scrubbed Hyundai cassettes and a fixed UTC clock, with zero live upstream requests.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn

from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamStatusError

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CASSETTES = _REPO_ROOT / "api" / "tests" / "contract" / "cassettes" / "hyundai"

FIXED_NOW = datetime(2026, 12, 7, 15, 0, 0, tzinfo=UTC)


class CassetteFixtureTransport:
    """Offline UpstreamTransport replaying scrubbed Hyundai cassettes deterministically."""

    def __init__(self) -> None:
        self._p1_raw = (_CASSETTES / "ioniq5_90210_p1.json").read_bytes()
        self._p2_raw = (_CASSETTES / "ioniq5_90210_p2.json").read_bytes()
        self._metro_raw: dict[str, bytes] = {
            zip_code: (_CASSETTES / f"ioniq5_{zip_code}_p1.json").read_bytes()
            for zip_code in ("10001", "60601", "33101")
        }
        self._empty_raw = (_CASSETTES / "ioniq5_empty.json").read_bytes()
        self._vin_template: dict[str, Any] = json.loads(
            (_CASSETTES / "ioniq5_vin_detail.json").read_text(encoding="utf-8")
        )
        self._vin_not_found_raw = (_CASSETTES / "ioniq5_vin_not_found.json").read_bytes()

        # Index all vehicles in the cassettes so clicking any row opens a matching Window Sticker.
        self._by_vin: dict[str, dict[str, Any]] = {}
        for raw in (self._p1_raw, self._p2_raw, *self._metro_raw.values()):
            parsed = json.loads(raw.decode("utf-8"))
            for item in parsed.get("data", {}).get("items", []):
                vin = str(item.get("vin") or "").upper()
                if vin:
                    self._by_vin[vin] = item

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        del read_timeout
        if "papp-bsi-api.hyundaiusa.com" in request.url:
            body = request.json_body or {}
            zip_code = str(body.get("zipCode") or "")
            page = int(body.get("page") or 1)
            models = body.get("modelName")
            model_code = (
                str(models[0].get("code") or "")
                if isinstance(models, list) and models and isinstance(models[0], dict)
                else ""
            )
            if zip_code == "00501" or (model_code and model_code != "5004"):
                return UpstreamResponse(
                    status_code=200,
                    headers={"content-type": "application/json"},
                    body=self._empty_raw,
                )
            if zip_code == "99950":
                raise UpstreamStatusError(503, "Simulated upstream outage for E2E")
            if zip_code in self._metro_raw:
                return UpstreamResponse(
                    status_code=200,
                    headers={"content-type": "application/json"},
                    body=self._metro_raw[zip_code],
                )
            raw = self._p2_raw if page >= 2 else self._p1_raw
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=raw,
            )

        if "vehicleDetails.vin.json" in request.url:
            params = request.params or {}
            vin = str(params.get("vin") or "").upper()
            if vin == "KM8KRDDF0SU000503":
                raise UpstreamStatusError(503, "Simulated VIN detail outage")
            if vin == "7YAKR4DA8VY083865":
                return UpstreamResponse(
                    status_code=200,
                    headers={"content-type": "application/json"},
                    body=json.dumps(self._vin_template).encode("utf-8"),
                )
            inv_item = self._by_vin.get(vin)
            if inv_item is not None:
                return UpstreamResponse(
                    status_code=200,
                    headers={"content-type": "application/json"},
                    body=self._synthesize_detail(vin, inv_item),
                )
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=self._vin_not_found_raw,
            )

        raise UpstreamStatusError(404, f"No offline fixture for {request.url}")

    def _synthesize_detail(self, vin: str, item: dict[str, Any]) -> bytes:
        """Merge inventory item attributes into the scrubbed Hyundai detail template."""
        doc = copy.deepcopy(self._vin_template)
        veh = doc["data"][0]["vehicle"][0]
        veh["vin"] = vin
        if item.get("modelYear"):
            veh["modelYear"] = item["modelYear"]
        if item.get("trim"):
            veh["trimDesc"] = item["trim"]
        if item.get("msrp"):
            veh["msrp"] = item["msrp"]
        if item.get("dealerInternetPrice"):
            veh["DealerPrice"] = item["dealerInternetPrice"]
        if item.get("exteriorColor"):
            veh["extColorDesc"] = item["exteriorColor"]
        if item.get("interiorColor"):
            veh["intColorDesc"] = item["interiorColor"]
        if item.get("drivetrain"):
            veh["drivetrainDesc"] = item["drivetrain"]
        if item.get("dealerCode"):
            veh["dealerCd"] = item["dealerCode"]
        if item.get("inventoryStatusCode"):
            veh["inventoryStatus"] = item["inventoryStatusCode"]
        dealer = doc["data"][0]["dealer"][0]
        if item.get("dealerCode"):
            dealer["dealerCd"] = item["dealerCode"]
        if item.get("dealerName"):
            dealer["dealerNm"] = item["dealerName"]
        return json.dumps(doc).encode("utf-8")

    async def close(self) -> None:
        return None

    def is_ready(self) -> bool:
        return True


def build_fixture_app(host: str = "127.0.0.1", port: int = 18765):
    web_dir = _REPO_ROOT / "web" / "build"
    if not (web_dir / "index.html").is_file():
        raise FileNotFoundError(
            f"Built web bundle not found at {web_dir / 'index.html'}. "
            "Run `cd web && npm run build` before starting the E2E fixture server."
        )
    settings = Settings(
        env="test",
        version="2.0.0-e2e",
        catalog_dir=_REPO_ROOT / "catalog",
        web_dir=web_dir,
        edge_auth_enabled=False,
        site_origin=f"http://{host}:{port}",
        analytics_host="https://plausible.io",
        rate_limit_per_minute=100_000,
        rate_limit_burst=100_000,
    )
    return create_app(
        settings=settings,
        clock=FixedClock(FIXED_NOW),
        transport=CassetteFixtureTransport(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline E2E fixture server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    app = build_fixture_app(host=args.host, port=args.port)
    # Pre-cache the cold standalone Window Sticker VIN before any parallel worker runs an inventory
    # search, keeping visual.spec.ts deterministic regardless of Playwright worker ordering (TST-006).
    standalone_ref = (
        base64.urlsafe_b64encode(
            json.dumps({"m": "ioniq-5", "y": 2027, "dc": "CA393"}).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    asyncio.run(
        app.state.container.vin_detail_service.get_detail(
            make_slug="hyundai",
            vin="7YAKR4DA8VY083865",
            raw_ref=standalone_ref,
            request_id="e2e-standalone-prewarm",
        )
    )
    uvicorn.run(app, host=args.host, port=args.port, ws="none", log_level="warning")


if __name__ == "__main__":
    main()
