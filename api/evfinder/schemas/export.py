"""Generates the published JSON Schema the web client's types are built from.

uv run python -m evfinder.schemas.export          # writes api/schema/api.schema.json
uv run python -m evfinder.schemas.export --check  # fails if the committed file is stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic.json_schema import models_json_schema

from . import models

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema" / "api.schema.json"
ROOTS = (
    models.CatalogResponse,
    models.InventoryResponse,
    models.VinDetailResponse,
    models.ErrorEnvelope,
    models.VersionResponse,
    models.ClientErrorIn,
    models.ClientErrorAccepted,
)


def build() -> str:
    _, defs = models_json_schema(
        [(m, "serialization") for m in ROOTS],
        ref_template="#/$defs/{model}",
        title="EVFinder API",
    )
    defs["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return json.dumps(defs, indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    text = build()
    if "--check" in argv:
        if not SCHEMA_PATH.exists() or SCHEMA_PATH.read_text() != text:
            print("api/schema/api.schema.json is stale; run: python -m evfinder.schemas.export")
            return 1
        return 0
    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
