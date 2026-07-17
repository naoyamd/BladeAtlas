"""Solver result validation, collection, and surrogate-dataset assembly."""

from __future__ import annotations

import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable

from .analysis import load_analysis_plan
from .audit import file_sha256
from .splits import load_split_assignments


RESULT_SCHEMA_VERSION = "1.0"
DATASET_SCHEMA_VERSION = "1.0"
RESULT_STATUSES = {"succeeded", "failed", "skipped"}


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _identifier(value: Any) -> str:
    return sha256(_canonical_json(value).encode("ascii")).hexdigest()[:16]


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _messages(document: dict[str, Any]) -> str:
    values = document.get("messages", [])
    if not isinstance(values, list):
        return str(values)
    return " | ".join(str(value) for value in values)


def validate_result_document(
    document: dict[str, Any],
    case_document: dict[str, Any],
    plan: dict[str, Any],
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Validate one solver-adapter result and return quantities keyed by name."""

    errors: list[str] = []
    if document.get("schema_version") != RESULT_SCHEMA_VERSION:
        errors.append("unsupported or missing result schema_version")
    for name, expected in (
        ("case_id", case_document["case_id"]),
        ("solver_config_id", plan["analysis"]["solver_config_id"]),
        ("execution_profile_id", plan["analysis"]["execution_profile_id"]),
        ("input_sha256", case_document["input_sha256"]),
    ):
        if document.get(name) != expected:
            errors.append(f"{name} does not match the analysis plan")
    status = document.get("status")
    if status not in RESULT_STATUSES:
        errors.append(f"status must be one of {sorted(RESULT_STATUSES)}")
    solver = document.get("solver")
    if not isinstance(solver, dict) or not str(solver.get("name", "")).strip():
        errors.append("solver.name is required")
    elif solver.get("name") != plan["analysis"]["analysis"]["solver"]:
        errors.append("solver.name does not match the analysis plan")
    if isinstance(solver, dict) and (
        not str(solver.get("version", "")).strip()
        or solver.get("version") == "REPLACE_ME"
    ):
        errors.append("solver.version must record the actual solver or adapter version")
    boundary_bundle = case_document.get("boundary_conditions")
    expected_boundary_hash = (
        boundary_bundle.get("manifest_sha256") if boundary_bundle else None
    )
    if document.get("boundary_conditions_sha256") != expected_boundary_hash:
        errors.append("boundary_conditions_sha256 does not match the analysis plan")

    quantities: dict[str, dict[str, Any]] = {}
    raw_quantities = document.get("quantities", [])
    if not isinstance(raw_quantities, list):
        errors.append("quantities must be a list")
        raw_quantities = []
    for index, item in enumerate(raw_quantities):
        if not isinstance(item, dict):
            errors.append(f"quantity {index} must be an object")
            continue
        name = str(item.get("name", ""))
        unit = str(item.get("unit", ""))
        value = item.get("value")
        if not name:
            errors.append(f"quantity {index} has no name")
            continue
        if name in quantities:
            errors.append(f"duplicate quantity name: {name}")
            continue
        if not unit:
            errors.append(f"quantity {name} has no unit")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            if status == "succeeded":
                errors.append(f"quantity {name} must have a scalar numeric value")
        elif not math.isfinite(float(value)):
            errors.append(f"quantity {name} must be finite")
        quantities[name] = {"name": name, "unit": unit, "value": value}

    expected_outputs = {
        item["name"]: item for item in case_document.get("expected_outputs", [])
    }
    if status == "succeeded":
        for name, expected in expected_outputs.items():
            if expected.get("required", True) and name not in quantities:
                errors.append(f"missing required quantity: {name}")
            if name in quantities and quantities[name]["unit"] != expected["unit"]:
                errors.append(
                    f"quantity {name} unit mismatch: expected {expected['unit']!r}, "
                    f"got {quantities[name]['unit']!r}"
                )
    return errors, quantities


def collect_results(
    plan_directory: str | Path,
    output_csv: str | Path,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Collect all job results into a long table while retaining failures."""

    plan_root, plan = load_analysis_plan(plan_directory)
    expected_outputs = plan["analysis"]["outputs"]
    rows: list[dict[str, Any]] = []
    case_status_counts: dict[str, int] = {}
    validation_errors: list[dict[str, Any]] = []
    result_file_hashes: dict[str, str] = {}
    for job in plan["jobs"]:
        case_file = (plan_root / job["case_file"]).resolve()
        run_directory = case_file.parent
        case_document = _read_json(case_file)
        state_path = run_directory / "state.json"
        state = _read_json(state_path) if state_path.is_file() else {"status": "missing"}
        results_path = run_directory / case_document["paths"]["results_file"]
        document: dict[str, Any] | None = None
        errors: list[str] = []
        quantities: dict[str, dict[str, Any]] = {}
        if results_path.is_file():
            try:
                document = _read_json(results_path)
                if not isinstance(document, dict):
                    errors.append("result file root must be an object")
                else:
                    errors, quantities = validate_result_document(
                        document, case_document, plan
                    )
                result_file_hashes[
                    str(results_path.relative_to(plan_root)).replace("\\", "/")
                ] = file_sha256(results_path)
            except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
                errors.append(f"cannot parse result file: {error}")
        else:
            errors.append("results.json is missing")

        result_status = str(document.get("status")) if document else "missing"
        if errors:
            collected_status = "invalid" if results_path.is_file() else "missing"
            validation_errors.append({"case_id": job["case_id"], "errors": errors})
        else:
            collected_status = result_status
        case_status_counts[collected_status] = (
            case_status_counts.get(collected_status, 0) + 1
        )
        message = _messages(document) if document else ""
        if errors:
            message = " | ".join(errors + ([message] if message else []))

        names = [item["name"] for item in expected_outputs]
        names.extend(name for name in quantities if name not in set(names))
        for name in names:
            expected = next(
                (item for item in expected_outputs if item["name"] == name), None
            )
            quantity = quantities.get(name, {})
            value = quantity.get("value", "")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value_out: object = f"{float(value):.17g}"
            else:
                value_out = ""
            rows.append(
                {
                    "case_id": job["case_id"],
                    "split": job.get("split") or "",
                    "solver_config_id": plan["analysis"]["solver_config_id"],
                    "execution_profile_id": plan["analysis"][
                        "execution_profile_id"
                    ],
                    "analysis_name": plan["analysis"]["analysis"]["name"],
                    "analysis_type": plan["analysis"]["analysis"][
                        "analysis_type"
                    ],
                    "mesh_level": plan["analysis"]["analysis"]["mesh_level"],
                    "status": collected_status,
                    "execution_status": state.get("status", "missing"),
                    "execution_return_code": state.get("return_code", ""),
                    "quantity": name,
                    "value": value_out,
                    "unit": quantity.get("unit", expected.get("unit", "") if expected else ""),
                    "required": (
                        int(bool(expected.get("required", True))) if expected else 0
                    ),
                    "result_file": (
                        str(results_path.relative_to(plan_root)).replace("\\", "/")
                        if results_path.is_file()
                        else ""
                    ),
                    "message": message,
                }
            )
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0])
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    manifest_core = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "plan_id": plan["plan_id"],
        "solver_config_id": plan["analysis"]["solver_config_id"],
        "execution_profile_id": plan["analysis"]["execution_profile_id"],
        "case_count": len(plan["jobs"]),
        "row_count": len(rows),
        "case_status_counts": case_status_counts,
        "expected_outputs": expected_outputs,
        "source_plan_sha256": file_sha256(plan_root / "plan.json"),
        "result_file_hashes": result_file_hashes,
        "validation_errors": validation_errors,
    }
    manifest = {
        **manifest_core,
        "collection_id": _identifier(manifest_core),
        "files": {target.name: file_sha256(target)},
        "complete": not validation_errors,
    }
    _write_json(target.with_suffix(".manifest.json"), manifest)
    if strict and validation_errors:
        raise ValueError(
            f"{len(validation_errors)} result files are missing or invalid; "
            f"see {target.with_suffix('.manifest.json')}"
        )
    return manifest


def _safe_column(name: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    return value or "target"


def assemble_surrogate_dataset(
    study_directory: str | Path,
    results_csv: str | Path,
    output_csv: str | Path,
    *,
    targets: Iterable[str] | None = None,
    split_file: str | Path | None = None,
    include_incomplete: bool = False,
    include_descriptors: bool = True,
) -> dict[str, Any]:
    """Join shape factors and validated scalar responses into a wide ML table."""

    study = Path(study_directory).resolve()
    result_path = Path(results_csv).resolve()
    with (study / "design_matrix.csv").open(
        "r", encoding="utf-8", newline=""
    ) as handle:
        design_reader = csv.DictReader(handle)
        design_rows = list(design_reader)
        design_fields = design_reader.fieldnames or []
    with result_path.open("r", encoding="utf-8", newline="") as handle:
        result_rows = list(csv.DictReader(handle))
    if not design_rows or not result_rows:
        raise ValueError("design matrix and results table must both be non-empty")
    observed_targets = sorted({row["quantity"] for row in result_rows if row["quantity"]})
    selected_targets = list(targets) if targets is not None else observed_targets
    if not selected_targets:
        raise ValueError("no target quantities were selected")
    missing_targets = sorted(set(selected_targets) - set(observed_targets))
    if missing_targets:
        raise ValueError(f"requested targets are absent from results: {missing_targets}")

    values: dict[tuple[str, str], float] = {}
    units: dict[str, set[str]] = {name: set() for name in selected_targets}
    statuses: dict[tuple[str, str], str] = {}
    for row in result_rows:
        name = row["quantity"]
        if name not in units:
            continue
        key = (row["case_id"], name)
        if key in statuses:
            raise ValueError(f"duplicate result row for case/quantity {key}")
        statuses[key] = row["status"]
        if row["unit"]:
            units[name].add(row["unit"])
        if row["status"] == "succeeded" and row["value"] != "":
            value = float(row["value"])
            if not math.isfinite(value):
                raise ValueError(f"non-finite result value for {key}")
            values[key] = value
    inconsistent = {name: sorted(value) for name, value in units.items() if len(value) != 1}
    if inconsistent:
        raise ValueError(f"target units are missing or inconsistent: {inconsistent}")
    assignments = load_split_assignments(split_file) if split_file else {}
    design_ids = [row["case_id"] for row in design_rows]
    if assignments and set(assignments) != set(design_ids):
        raise ValueError("split file case IDs do not exactly match the design matrix")

    metadata_fields = ["case_id", "split", "is_baseline"]
    input_fields = [
        name
        for name in design_fields
        if name not in {"accepted_order", "case_id", "is_baseline"}
    ]
    descriptor_names: list[str] = []
    descriptors_by_case: dict[str, dict[str, Any]] = {}
    if include_descriptors:
        descriptor_union: set[str] = set()
        for case_id in design_ids:
            parameters_path = study / "cases" / case_id / "parameters.json"
            parameters = _read_json(parameters_path)
            descriptors = dict(parameters.get("descriptors", {}))
            descriptors_by_case[case_id] = descriptors
            descriptor_union.update(descriptors)
        descriptor_names = sorted(descriptor_union)
    descriptor_fields = [f"descriptor_{name}" for name in descriptor_names]
    target_columns: dict[str, str] = {}
    used_columns: set[str] = set()
    for target_name in selected_targets:
        base = f"target_{_safe_column(target_name)}"
        column = base
        suffix = 2
        while column in used_columns:
            column = f"{base}_{suffix}"
            suffix += 1
        used_columns.add(column)
        target_columns[target_name] = column

    rows_out: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for design in design_rows:
        case_id = design["case_id"]
        missing = [
            name for name in selected_targets if (case_id, name) not in values
        ]
        if missing and not include_incomplete:
            excluded.append(
                {
                    "case_id": case_id,
                    "missing_targets": missing,
                    "statuses": {
                        name: statuses.get((case_id, name), "missing") for name in missing
                    },
                }
            )
            continue
        row: dict[str, Any] = {
            "case_id": case_id,
            "split": assignments.get(case_id, ""),
            "is_baseline": design["is_baseline"],
        }
        row.update({name: design[name] for name in input_fields})
        for name, field_name in zip(descriptor_names, descriptor_fields, strict=True):
            value = descriptors_by_case.get(case_id, {}).get(name, "")
            row[field_name] = f"{float(value):.17g}" if value != "" else ""
        for name, column in target_columns.items():
            value = values.get((case_id, name))
            row[column] = f"{value:.17g}" if value is not None else ""
        rows_out.append(row)
    if not rows_out:
        raise ValueError("no complete cases remain for the surrogate dataset")

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = metadata_fields + input_fields + descriptor_fields + list(
        target_columns.values()
    )
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_out)
    source_hashes = {
        "design_matrix_sha256": file_sha256(study / "design_matrix.csv"),
        "results_sha256": file_sha256(result_path),
        "split_sha256": file_sha256(split_file) if split_file else None,
    }
    core = {
        "schema_version": DATASET_SCHEMA_VERSION,
        "sources": source_hashes,
        "case_count": len(rows_out),
        "excluded_case_count": len(excluded),
        "include_incomplete": include_incomplete,
        "features": {
            "normalized_and_physical": input_fields,
            "descriptors": descriptor_fields,
        },
        "targets": [
            {
                "name": name,
                "column": target_columns[name],
                "unit": next(iter(units[name])),
            }
            for name in selected_targets
        ],
        "split_column": "split" if assignments else None,
    }
    manifest = {
        **core,
        "dataset_id": _identifier(core),
        "excluded_cases": excluded,
        "files": {target.name: file_sha256(target)},
    }
    _write_json(target.with_suffix(".manifest.json"), manifest)
    schema = {
        "schema_version": DATASET_SCHEMA_VERSION,
        "columns": {
            **{name: {"role": "metadata"} for name in metadata_fields},
            **{name: {"role": "feature", "source": "design_matrix"} for name in input_fields},
            **{name: {"role": "feature", "source": "geometry_descriptor"} for name in descriptor_fields},
            **{
                target_columns[name]: {
                    "role": "target",
                    "quantity": name,
                    "unit": next(iter(units[name])),
                }
                for name in selected_targets
            },
        },
    }
    _write_json(target.with_suffix(".schema.json"), schema)
    return manifest
