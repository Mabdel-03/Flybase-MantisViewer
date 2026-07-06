#!/usr/bin/env python3
"""Generate schemas/*.schema.json from the Pydantic §5 models.

The Pydantic models (flybase_shared/schemas.py) are the single source of truth;
this writes their JSON Schema so gen_ts_types.sh can produce matching TS types.
Run from the repo root: `python scripts/gen_schemas.py`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "packages" / "flybase_shared"))

from flybase_shared.schemas import CORE_MODELS  # noqa: E402


def main() -> int:
    out_dir = REPO / "schemas"
    out_dir.mkdir(exist_ok=True)
    written = []
    for name, model in CORE_MODELS.items():
        schema = model.model_json_schema()
        schema["$schema"] = "http://json-schema.org/draft-07/schema#"
        schema["title"] = model.__name__
        path = out_dir / f"{name}.schema.json"
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(path.name)
    print(f"wrote {len(written)} schemas: {', '.join(written)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
