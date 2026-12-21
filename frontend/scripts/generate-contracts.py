"""Generate TS types before the batch routes are exposed. Run with the backend venv."""

import json
from pathlib import Path
import subprocess
import sys

from pydantic.json_schema import models_json_schema

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from backend.service import contracts as c  # noqa: E402

models = (
    c.BatchCreate,
    c.ImportBatch,
    c.ImportDocument,
    c.ImportManifest,
    c.EventSchedule,
    c.EventFields,
    c.EventCandidate,
    c.ApplySelection,
    c.CalendarConflict,
    c.ConflictDecision,
    c.ConflictReminders,
    c.ConflictNotification,
)
_, schema = models_json_schema(
    [(model, "validation") for model in models],
    ref_template="#/components/schemas/{model}",
)
spec = {
    "openapi": "3.1.0",
    "info": {"title": "Media Intel", "version": "1"},
    "paths": {},
    "components": {"schemas": schema["$defs"]},
}
result = subprocess.run(
    [
        "npx",
        "--yes",
        "openapi-typescript@7.10.1",
        "--root-types",
        "--root-types-no-schema-prefix",
        "--default-non-nullable",
        "false",
    ],
    cwd=root / "frontend",
    input=json.dumps(spec),
    capture_output=True,
    text=True,
)
if result.returncode or "interface components" not in result.stdout:
    raise SystemExit(result.stderr or result.stdout)
(root / "frontend/src/product/contracts.generated.ts").write_text(result.stdout)
