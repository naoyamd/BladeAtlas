"""Integrity auditing and research-facing campaign summaries."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

import numpy as np

from .models import BladeBaseline, BladeGeometry, VolumeMesh
from .study import case_id_from_shape_recipe
from .validation import validate_case


AUDIT_SCHEMA_VERSION = "1.0"
_CASE_ID_PATTERN = re.compile(r"^[0-9a-f]{16}$")


def file_sha256(path: str | Path) -> str:
    """Return the SHA-256 digest of a file without loading it all in memory."""

    digest = sha256()
    with Path(path).open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _escape_markdown(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _manifest_child(root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative:
        raise ValueError("manifest file path must be a non-empty string")
    normalized = relative.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"manifest file path escapes its root: {relative!r}")
    return root.joinpath(*path.parts)


@dataclass
class CampaignAudit:
    """Structured evidence that a generated campaign remains internally sound."""

    study_directory: str
    deep: bool
    passed: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    cases: list[dict[str, Any]] = field(default_factory=list)
    schema_version: str = AUDIT_SCHEMA_VERSION

    def add_error(self, message: str) -> None:
        self.errors.append(message)
        self.passed = False

    def add_warning(self, message: str) -> None:
        self.warnings.append(message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "study_directory": self.study_directory,
            "deep": self.deep,
            "passed": self.passed,
            "errors": self.errors,
            "warnings": self.warnings,
            "metrics": self.metrics,
            "cases": self.cases,
        }

    def to_markdown(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        lines = [
            "# BladeAtlas campaign audit",
            "",
            f"- Status: **{status}**",
            f"- Study: `{self.study_directory}`",
            f"- Deep geometry validation: `{str(self.deep).lower()}`",
            f"- Cases checked: {self.metrics.get('case_count', 0)}",
            f"- Errors: {len(self.errors)}",
            f"- Warnings: {len(self.warnings)}",
            "",
            "## Summary metrics",
            "",
            "| Metric | Value |",
            "|---|---:|",
        ]
        for name, value in sorted(self.metrics.items()):
            if isinstance(value, (dict, list)):
                continue
            lines.append(f"| `{_escape_markdown(name)}` | {_escape_markdown(value)} |")
        if self.errors:
            lines.extend(["", "## Errors", ""])
            lines.extend(f"- {_escape_markdown(message)}" for message in self.errors)
        if self.warnings:
            lines.extend(["", "## Warnings", ""])
            lines.extend(f"- {_escape_markdown(message)}" for message in self.warnings)
        lines.extend(
            [
                "",
                "## Per-case checks",
                "",
                "| case_id | status | files | min tetra quality | notes |",
                "|---|---|---:|---:|---|",
            ]
        )
        for case in self.cases:
            notes = case.get("errors", []) + case.get("warnings", [])
            lines.append(
                "| {case_id} | {status} | {files} | {quality} | {notes} |".format(
                    case_id=_escape_markdown(case.get("case_id", "?")),
                    status="PASS" if case.get("passed") else "FAIL",
                    files=case.get("verified_files", 0),
                    quality=_escape_markdown(case.get("min_tetra_quality", "")),
                    notes=_escape_markdown("; ".join(notes)),
                )
            )
        return "\n".join(lines) + "\n"

    def write_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return target

    def write_markdown(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_markdown(), encoding="utf-8", newline="\n")
        return target


def _verify_file(
    path: Path,
    expected: Any,
    *,
    label: str,
    errors: list[str],
) -> bool:
    if not path.is_file():
        errors.append(f"{label}: missing file {path}")
        return False
    valid = True
    if isinstance(expected, dict):
        expected_bytes = expected.get("bytes")
        if expected_bytes is not None and path.stat().st_size != int(expected_bytes):
            errors.append(
                f"{label}: byte count mismatch for {path.name}: "
                f"expected {expected_bytes}, got {path.stat().st_size}"
            )
            valid = False
        expected_hash = expected.get("sha256")
    else:
        expected_hash = expected
    if expected_hash and file_sha256(path) != str(expected_hash):
        errors.append(f"{label}: SHA-256 mismatch for {path}")
        return False
    return valid


def _deep_geometry_check(
    case_directory: Path,
    recipe: dict[str, Any],
    manifest: dict[str, Any],
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    metrics: dict[str, Any] = {}
    geometry_path = case_directory / "geometry" / "geometry.npz"
    if not geometry_path.is_file():
        return ["deep audit requires geometry/geometry.npz"], metrics
    try:
        with np.load(geometry_path, allow_pickle=False) as arrays:
            required = {
                "eta",
                "u",
                "surface_1",
                "surface_2",
                "points",
                "tetrahedra",
                "boundary_triangles",
                "boundary_ids",
            }
            missing = required - set(arrays.files)
            if missing:
                return [f"geometry.npz is missing arrays: {sorted(missing)}"], metrics
            geometry = BladeGeometry(
                eta=arrays["eta"],
                u=arrays["u"],
                surface_1=arrays["surface_1"],
                surface_2=arrays["surface_2"],
            )
            patch_names = {
                int(identifier): str(name)
                for identifier, name in manifest.get("boundary_tags", {}).items()
            }
            mesh = VolumeMesh(
                points=arrays["points"],
                tetrahedra=arrays["tetrahedra"],
                boundary_triangles=arrays["boundary_triangles"],
                boundary_ids=arrays["boundary_ids"],
                patch_names=patch_names,
            )
        baseline = BladeBaseline.from_dict(recipe["shape"]["baseline"]["definition"])
        report = validate_case(geometry, mesh, blade_count=baseline.blade_count)
        if not report.passed:
            errors.extend(f"deep geometry validation: {value}" for value in report.errors)
        metrics = {
            "node_count": len(mesh.points),
            "tetra_count": len(mesh.tetrahedra),
            "boundary_triangle_count": len(mesh.boundary_triangles),
            "min_tetra_quality": report.metrics.get("min_tetra_quality"),
        }
    except (KeyError, TypeError, ValueError, OSError) as error:
        errors.append(f"deep geometry validation raised {type(error).__name__}: {error}")
    return errors, metrics


def audit_campaign(study_directory: str | Path, *, deep: bool = False) -> CampaignAudit:
    """Verify campaign identities, hashes, recipes, quality gates, and meshes."""

    study = Path(study_directory).resolve()
    audit = CampaignAudit(study_directory=str(study), deep=deep)
    campaign_manifest_path = study / "manifest.json"
    design_matrix_path = study / "design_matrix.csv"
    if not campaign_manifest_path.is_file():
        audit.add_error(f"missing campaign manifest: {campaign_manifest_path}")
        return audit
    try:
        campaign_manifest = _read_json(campaign_manifest_path)
    except (json.JSONDecodeError, OSError) as error:
        audit.add_error(f"cannot read campaign manifest: {error}")
        return audit
    if not isinstance(campaign_manifest, dict):
        audit.add_error("campaign manifest root must be a JSON object")
        return audit

    campaign_files = campaign_manifest.get("files", {})
    if not isinstance(campaign_files, dict):
        audit.add_error("campaign manifest files must be an object")
        campaign_files = {}
    for relative, expected_hash in campaign_files.items():
        try:
            manifest_path = _manifest_child(study, relative)
        except ValueError as error:
            audit.add_error(f"campaign manifest: {error}")
            continue
        _verify_file(
            manifest_path,
            expected_hash,
            label="campaign manifest",
            errors=audit.errors,
        )
    if audit.errors:
        audit.passed = False

    design_rows: list[dict[str, str]] = []
    if design_matrix_path.is_file():
        try:
            with design_matrix_path.open("r", encoding="utf-8", newline="") as handle:
                design_rows = list(csv.DictReader(handle))
        except (OSError, csv.Error) as error:
            audit.add_error(f"cannot read design matrix: {error}")
    else:
        audit.add_error(f"missing design matrix: {design_matrix_path}")
    matrix_ids = [row.get("case_id", "") for row in design_rows]
    if len(matrix_ids) != len(set(matrix_ids)):
        audit.add_error("design_matrix.csv contains duplicate case_id values")

    accepted_raw = campaign_manifest.get("accepted_case_ids", [])
    if not isinstance(accepted_raw, list):
        audit.add_error("campaign manifest accepted_case_ids must be a list")
        accepted_raw = []
    accepted_ids = [str(value) for value in accepted_raw]
    if len(accepted_ids) != len(set(accepted_ids)):
        audit.add_error("campaign manifest contains duplicate accepted_case_ids")
    if set(matrix_ids) != set(accepted_ids):
        missing = sorted(set(accepted_ids) - set(matrix_ids))
        extra = sorted(set(matrix_ids) - set(accepted_ids))
        audit.add_error(
            f"design matrix/campaign case mismatch; missing={missing}, extra={extra}"
        )
    if campaign_manifest.get("accepted") != len(accepted_ids):
        audit.add_error("campaign manifest accepted count does not match accepted_case_ids")
    invalid_case_ids = sorted(
        case_id for case_id in set(matrix_ids + accepted_ids)
        if not _CASE_ID_PATTERN.fullmatch(case_id)
    )
    if invalid_case_ids:
        audit.add_error(f"invalid canonical case_id values: {invalid_case_ids}")

    total_verified_files = 0
    total_bytes = 0
    min_quality_values: list[tuple[float, str]] = []
    for case_id in accepted_ids:
        if not _CASE_ID_PATTERN.fullmatch(case_id):
            continue
        case_directory = study / "cases" / case_id
        case_errors: list[str] = []
        case_warnings: list[str] = []
        case_record: dict[str, Any] = {
            "case_id": case_id,
            "passed": True,
            "errors": case_errors,
            "warnings": case_warnings,
            "verified_files": 0,
        }
        manifest_path = case_directory / "manifest.json"
        recipe_path = case_directory / "recipe.json"
        quality_path = case_directory / "quality.json"
        try:
            case_manifest = _read_json(manifest_path)
            recipe = _read_json(recipe_path)
            quality = _read_json(quality_path)
        except (FileNotFoundError, json.JSONDecodeError, OSError) as error:
            case_errors.append(f"cannot read required case metadata: {error}")
            case_record["passed"] = False
            audit.cases.append(case_record)
            continue
        if not all(isinstance(value, dict) for value in (case_manifest, recipe, quality)):
            case_errors.append("case manifest, recipe, and quality roots must be objects")
            case_record["passed"] = False
            audit.add_error(f"case {case_id}: {case_errors[-1]}")
            audit.cases.append(case_record)
            continue

        if case_manifest.get("case_id") != case_id:
            case_errors.append("case manifest case_id does not match directory name")
        if recipe.get("case_id") != case_id:
            case_errors.append("recipe case_id does not match directory name")
        else:
            try:
                calculated = case_id_from_shape_recipe(recipe["shape"])
                if calculated != case_id:
                    case_errors.append("canonical recipe hash does not match case_id")
                baseline = BladeBaseline.from_dict(
                    recipe["shape"]["baseline"]["definition"]
                )
                if baseline.digest() != recipe["shape"]["baseline"]["sha256"]:
                    case_errors.append("embedded baseline checksum does not match definition")
            except (KeyError, TypeError, ValueError) as error:
                case_errors.append(f"invalid self-contained recipe: {error}")
        if not bool(quality.get("passed")):
            case_errors.append("quality.json does not record a passed geometry")
        quality_metrics = quality.get("metrics", {})
        if not isinstance(quality_metrics, dict):
            case_errors.append("quality metrics must be an object")
            quality_metrics = {}
        quality_metric = quality_metrics.get("min_tetra_quality")
        if isinstance(quality_metric, (int, float)):
            case_record["min_tetra_quality"] = float(quality_metric)
            min_quality_values.append((float(quality_metric), case_id))

        case_files = case_manifest.get("files", {})
        if not isinstance(case_files, dict):
            case_errors.append("case manifest files must be an object")
            case_files = {}
        for relative, expected in case_files.items():
            try:
                target = _manifest_child(case_directory, relative)
            except ValueError as error:
                case_errors.append(str(error))
                continue
            if _verify_file(
                target,
                expected,
                label=f"case {case_id}",
                errors=case_errors,
            ):
                case_record["verified_files"] += 1
                total_verified_files += 1
                total_bytes += target.stat().st_size

        transfer_path = case_directory / "geometry" / "solver_transfer.json"
        if transfer_path.is_file():
            try:
                transfer = _read_json(transfer_path)
                if not isinstance(transfer, dict):
                    raise TypeError("solver transfer root must be an object")
                transfer_tags = {
                    str(item["boundary_id"]): item["canonical_name"]
                    for item in transfer.get("boundaries", [])
                }
                if transfer_tags != case_manifest.get("boundary_tags", {}):
                    case_errors.append(
                        "solver_transfer.json boundary map differs from case manifest"
                    )
            except (KeyError, TypeError, json.JSONDecodeError, OSError) as error:
                case_errors.append(f"invalid solver_transfer.json: {error}")
        else:
            case_warnings.append("solver_transfer.json is absent")

        if deep:
            deep_errors, deep_metrics = _deep_geometry_check(
                case_directory, recipe, case_manifest
            )
            case_errors.extend(deep_errors)
            case_record.update(deep_metrics)
            recorded_tetra = quality_metrics.get("tetra_count")
            if (
                recorded_tetra is not None
                and deep_metrics.get("tetra_count") is not None
                and int(recorded_tetra) != int(deep_metrics["tetra_count"])
            ):
                case_errors.append("deep tetra count differs from quality.json")

        if case_errors:
            case_record["passed"] = False
            for message in case_errors:
                audit.add_error(f"case {case_id}: {message}")
        for message in case_warnings:
            audit.add_warning(f"case {case_id}: {message}")
        audit.cases.append(case_record)

    audit.metrics.update(
        {
            "case_count": len(accepted_ids),
            "design_matrix_rows": len(design_rows),
            "verified_file_count": total_verified_files,
            "verified_file_bytes": total_bytes,
            "campaign_rejected_count": int(campaign_manifest.get("rejected", 0)),
        }
    )
    if min_quality_values:
        quality, case_id = min(min_quality_values)
        audit.metrics["minimum_case_tetra_quality"] = quality
        audit.metrics["minimum_quality_case_id"] = case_id
        audit.metrics["median_case_min_tetra_quality"] = float(
            np.median([value for value, _ in min_quality_values])
        )
    coverage_path = study / "coverage.json"
    if coverage_path.is_file():
        try:
            coverage = _read_json(coverage_path)
            if not isinstance(coverage, dict):
                raise TypeError("coverage root must be an object")
            for name in (
                "dimension",
                "min_pairwise_distance",
                "mean_nearest_neighbor_distance",
                "rejection_fraction",
            ):
                if name in coverage:
                    audit.metrics[f"coverage_{name}"] = coverage[name]
        except (json.JSONDecodeError, OSError, TypeError) as error:
            audit.add_error(f"cannot read coverage.json: {error}")
    audit.passed = not audit.errors
    return audit
