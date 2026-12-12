"""Deterministic OpenAPI 3.1 export for the frozen contract.

The spec is committed at ``docs/architecture/API_SPEC.json`` and kept byte-stable:
sorted keys, 2-space indent, UTF-8, trailing newline. A stale file is a contract
test failure, so regenerate with ``python3 scripts/export_openapi.py`` after any
intentional contract revision.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SPEC_PATH = ROOT / "docs" / "architecture" / "API_SPEC.json"


def render_spec(spec: dict[str, Any]) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generate_spec() -> dict[str, Any]:
    from backend.api.main import create_app

    app = create_app(seed=False)
    return app.openapi()


def write_spec(path: Path | str = DEFAULT_SPEC_PATH) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_spec(generate_spec()), encoding="utf-8")
    return target
