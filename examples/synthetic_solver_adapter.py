"""Deterministic, nonphysical adapter used only to test the data pipeline."""

from __future__ import annotations

import json
from pathlib import Path
import sys


case_path = Path(sys.argv[1])
case = json.loads(case_path.read_text(encoding="utf-8"))
parameters = case.get("physical_parameters", {})
response = sum(
    (index + 1) * float(value)
    for index, value in enumerate(parameters.values())
)
boundary_bundle = case.get("boundary_conditions")
result = {
    "schema_version": "1.0",
    "case_id": case["case_id"],
    "solver_config_id": case["solver_config_id"],
    "execution_profile_id": case["execution_profile_id"],
    "status": "succeeded",
    "solver": {"name": "bladeatlas-synthetic", "version": "1.0"},
    "input_sha256": case["input_sha256"],
    "boundary_conditions_sha256": (
        boundary_bundle["manifest_sha256"] if boundary_bundle else None
    ),
    "quantities": [
        {"name": "synthetic_response", "value": response, "unit": "1"}
    ],
    "messages": ["NONPHYSICAL: software-pipeline validation only"],
}
(case_path.parent / "results.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    encoding="utf-8",
    newline="\n",
)
