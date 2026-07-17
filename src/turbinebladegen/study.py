"""Campaign orchestration, provenance, and recipe-based reconstruction."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
from typing import Any, Iterable, Mapping

import numpy as np

from . import __version__
from .baselines import load_baseline
from .config import StudyConfig
from .doe import DesignPoint, coverage_metrics, design_candidates
from .exporters import export_case
from .mesh import build_volume_mesh
from .models import BladeBaseline
from .parameterization import generate_geometry, geometry_descriptors
from .validation import QualityReport, validate_case


PARAMETERIZATION_ID = "physical-span-modes-v1"
RECIPE_SCHEMA_VERSION = "1.0"


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _shape_recipe(
    baseline: BladeBaseline,
    physical_parameters: Mapping[str, float],
    *,
    n_span: int,
    n_chord: int,
    n_thickness: int,
) -> dict[str, Any]:
    """Return the canonical information that fully determines mesh coordinates."""

    return {
        "schema_version": RECIPE_SCHEMA_VERSION,
        "generator": {"name": "turbinebladegen", "version": __version__},
        "parameterization": {"id": PARAMETERIZATION_ID},
        "baseline": {
            "name": baseline.name,
            "sha256": baseline.digest(),
            # Intentional duplication makes every case recipe self-contained.
            "definition": baseline.to_dict(),
        },
        "physical_parameters": {name: float(value) for name, value in sorted(physical_parameters.items())},
        "resolution": {
            "n_span": int(n_span),
            "n_chord": int(n_chord),
            "n_thickness": int(n_thickness),
        },
        "coordinate_system": {
            "axes": ["axial_x", "radial_y_at_theta_0", "circumferential_z"],
            "linear_unit": "m",
            "angular_unit": "rad",
        },
    }


def case_id_from_shape_recipe(shape_recipe: Mapping[str, Any]) -> str:
    return sha256(_canonical_json(shape_recipe).encode("ascii")).hexdigest()[:16]


def build_case_recipe(
    baseline: BladeBaseline,
    point: DesignPoint | None,
    physical_parameters: Mapping[str, float],
    config: StudyConfig,
) -> dict[str, Any]:
    shape = _shape_recipe(
        baseline,
        physical_parameters,
        n_span=config.n_span,
        n_chord=config.n_chord,
        n_thickness=config.n_thickness,
    )
    identifier = case_id_from_shape_recipe(shape)
    doe: dict[str, Any] = {
        "seed": config.seed,
        "method": "random-shift-halton-greedy-maximin-v1",
    }
    if point is not None:
        doe.update(
            {
                "accepted_order": point.index,
                "unit_coordinates": point.unit.tolist(),
                "parameter_order": list(config.parameter_names),
                "is_neutral_baseline": point.is_baseline,
            }
        )
    return {"case_id": identifier, "shape": shape, "doe": doe}


def _generate_and_validate(
    baseline: BladeBaseline,
    parameters: Mapping[str, float],
    config: StudyConfig,
) -> tuple[Any, Any, QualityReport, dict[str, float]]:
    geometry = generate_geometry(
        baseline,
        parameters,
        n_span=config.n_span,
        n_chord=config.n_chord,
    )
    mesh = build_volume_mesh(geometry, n_thickness=config.n_thickness)
    report = validate_case(geometry, mesh, blade_count=baseline.blade_count)
    descriptors = geometry_descriptors(geometry)
    return geometry, mesh, report, descriptors


def _write_case(
    directory: Path,
    baseline: BladeBaseline,
    recipe: Mapping[str, Any],
    geometry: Any,
    mesh: Any,
    report: QualityReport,
    descriptors: Mapping[str, float],
    formats: Iterable[str],
) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    recipe_path = directory / "recipe.json"
    _write_json(recipe_path, recipe)
    _write_json(
        directory / "parameters.json",
        {
            "case_id": recipe["case_id"],
            "parameterization": recipe["shape"]["parameterization"],
            "physical": recipe["shape"]["physical_parameters"],
            "unit": recipe.get("doe", {}).get("unit_coordinates"),
            "parameter_order": recipe.get("doe", {}).get("parameter_order"),
            "descriptors": dict(descriptors),
        },
    )
    _write_json(directory / "quality.json", report.to_dict())
    written = export_case(directory / "geometry", geometry, mesh, formats)
    provenance = {
        "case_id": recipe["case_id"],
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_name": baseline.name,
        "baseline_sha256": baseline.digest(),
        "baseline_provenance": dict(baseline.provenance),
        "generator": recipe["shape"]["generator"],
        "parameterization": recipe["shape"]["parameterization"],
        "python": platform.python_version(),
        "platform": platform.platform(),
        "numpy": np.__version__,
        "limitations": [
            "hub-cut idealized solid; no platform, fillet, disk, prestress, or material",
            "Rotor 67 source shape is design-speed hot aerodynamic geometry",
            "CFD fluid domain and boundary-layer mesh are not generated by the solid exporter",
        ],
    }
    _write_json(directory / "provenance.json", provenance)
    files = [recipe_path, directory / "parameters.json", directory / "quality.json", directory / "provenance.json", *written]
    manifest = {
        "case_id": recipe["case_id"],
        "passed": report.passed,
        "files": {
            str(path.relative_to(directory)).replace("\\", "/"): {
                "bytes": path.stat().st_size,
                "sha256": _file_sha256(path),
            }
            for path in sorted(files)
        },
        "boundary_tags": {str(identifier): name for identifier, name in sorted(mesh.patch_names.items())},
        "volume_region": {"1": "blade_solid"},
    }
    _write_json(directory / "manifest.json", manifest)
    return manifest


def generate_single_case(
    baseline: BladeBaseline | str | Path,
    parameters: Mapping[str, float],
    output_directory: str | Path,
    *,
    n_span: int = 17,
    n_chord: int = 49,
    n_thickness: int = 4,
    formats: tuple[str, ...] = ("npz", "stl", "vtu", "msh", "inp", "bdf", "csv"),
) -> dict[str, Any]:
    model = load_baseline(baseline) if isinstance(baseline, (str, Path)) else baseline
    config = StudyConfig(
        baseline=model.name,
        n_cases=1,
        n_span=n_span,
        n_chord=n_chord,
        n_thickness=n_thickness,
        formats=formats,
    )
    full = config.neutral_parameters
    full.update({name: float(value) for name, value in parameters.items()})
    recipe = build_case_recipe(model, None, full, config)
    geometry, mesh, report, descriptors = _generate_and_validate(model, full, config)
    if not report.passed:
        raise ValueError("invalid geometry: " + "; ".join(report.errors))
    _write_case(Path(output_directory), model, recipe, geometry, mesh, report, descriptors, formats)
    return recipe


def reconstruct_case(
    recipe_path: str | Path,
    output_directory: str | Path,
    *,
    formats: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Rebuild a case from its self-contained recipe and verify its case id."""

    source = Path(recipe_path)
    recipe = json.loads(source.read_text(encoding="utf-8"))
    shape = recipe["shape"]
    if shape["parameterization"]["id"] != PARAMETERIZATION_ID:
        raise ValueError("recipe uses an unsupported parameterization version")
    baseline = BladeBaseline.from_dict(shape["baseline"]["definition"])
    if baseline.digest() != shape["baseline"]["sha256"]:
        raise ValueError("embedded baseline does not match the recipe checksum")
    expected_id = case_id_from_shape_recipe(shape)
    if recipe["case_id"] != expected_id:
        raise ValueError("recipe case_id does not match its canonical shape content")
    resolution = shape["resolution"]
    selected_formats = formats or ("npz", "stl", "vtu", "msh", "inp", "bdf", "csv")
    config = StudyConfig(
        baseline=baseline.name,
        n_cases=1,
        seed=int(recipe.get("doe", {}).get("seed", 6701)),
        n_span=int(resolution["n_span"]),
        n_chord=int(resolution["n_chord"]),
        n_thickness=int(resolution["n_thickness"]),
        formats=selected_formats,
    )
    geometry, mesh, report, descriptors = _generate_and_validate(
        baseline, shape["physical_parameters"], config
    )
    if not report.passed:
        raise ValueError("reconstructed geometry is invalid: " + "; ".join(report.errors))
    _write_case(
        Path(output_directory),
        baseline,
        recipe,
        geometry,
        mesh,
        report,
        descriptors,
        selected_formats,
    )
    return recipe


def _study_identity(config: StudyConfig, baseline: BladeBaseline) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "config": config.to_dict(),
        "baseline_sha256": baseline.digest(),
        "parameterization_id": PARAMETERIZATION_ID,
        "generator_version": __version__,
    }


def generate_campaign(config: StudyConfig, output_directory: str | Path) -> dict[str, Any]:
    """Generate a screened, reproducible, space-filling campaign."""

    baseline = load_baseline(config.baseline)
    target = Path(output_directory).resolve()
    target.mkdir(parents=True, exist_ok=True)
    identity = _study_identity(config, baseline)
    identity_path = target / "study.resolved.json"
    if identity_path.exists():
        existing = json.loads(identity_path.read_text(encoding="utf-8"))
        if existing != identity:
            raise ValueError(
                "output directory contains a different resolved study; choose a new directory"
            )
    else:
        _write_json(identity_path, identity)
    baseline.write_json(target / "baseline.snapshot.json")

    pool_count = config.n_cases * config.candidate_pool_factor
    candidates = design_candidates(
        config.parameters,
        count=pool_count,
        seed=config.seed,
        include_baseline=True,
    )
    accepted: list[dict[str, Any]] = []
    accepted_units: list[np.ndarray] = []
    rejected: list[dict[str, Any]] = []
    for candidate in candidates:
        try:
            geometry, mesh, report, descriptors = _generate_and_validate(
                baseline, candidate.physical, config
            )
        except (ValueError, FloatingPointError) as error:
            rejected.append(
                {
                    "candidate_index": candidate.index,
                    "unit": candidate.unit.tolist(),
                    "physical": candidate.physical,
                    "reasons": [str(error)],
                }
            )
            continue
        if not report.passed:
            rejected.append(
                {
                    "candidate_index": candidate.index,
                    "unit": candidate.unit.tolist(),
                    "physical": candidate.physical,
                    "reasons": report.errors,
                }
            )
            continue
        accepted_point = DesignPoint(
            index=len(accepted),
            unit=candidate.unit,
            physical=candidate.physical,
            is_baseline=candidate.is_baseline,
        )
        recipe = build_case_recipe(baseline, accepted_point, candidate.physical, config)
        case_directory = target / "cases" / recipe["case_id"]
        _write_case(
            case_directory,
            baseline,
            recipe,
            geometry,
            mesh,
            report,
            descriptors,
            config.formats,
        )
        accepted.append(
            {
                "accepted_order": len(accepted),
                "case_id": recipe["case_id"],
                "is_baseline": candidate.is_baseline,
                "unit": candidate.unit.tolist(),
                "physical": candidate.physical,
                "descriptors": descriptors,
                "quality_metrics": report.metrics,
            }
        )
        accepted_units.append(candidate.unit.copy())
        if len(accepted) == config.n_cases:
            break
    if len(accepted) != config.n_cases:
        raise RuntimeError(
            f"only {len(accepted)} feasible designs found from {pool_count} candidates; "
            f"requested {config.n_cases}. Narrow the parameter bounds or increase candidate_pool_factor."
        )
    rejection_fraction = len(rejected) / max(len(rejected) + len(accepted), 1)
    if rejection_fraction > config.max_rejection_fraction:
        raise RuntimeError(
            f"geometry rejection fraction {rejection_fraction:.1%} exceeds configured limit "
            f"{config.max_rejection_fraction:.1%}; review the design bounds"
        )

    parameter_names = list(config.parameter_names)
    with (target / "design_matrix.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ["accepted_order", "case_id", "is_baseline"]
            + [f"u_{name}" for name in parameter_names]
            + parameter_names
        )
        for case in accepted:
            writer.writerow(
                [case["accepted_order"], case["case_id"], int(case["is_baseline"])]
                + [f"{value:.17g}" for value in case["unit"]]
                + [f"{case['physical'][name]:.17g}" for name in parameter_names]
            )
    with (target / "rejected.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("candidate_index", "reasons", "unit_coordinates", "physical_parameters"))
        for value in rejected:
            writer.writerow(
                (
                    value["candidate_index"],
                    " | ".join(value["reasons"]),
                    _canonical_json(value["unit"]),
                    _canonical_json(value["physical"]),
                )
            )
    coverage = coverage_metrics(np.stack(accepted_units))
    coverage["accepted"] = len(accepted)
    coverage["rejected"] = len(rejected)
    coverage["rejection_fraction"] = rejection_fraction
    _write_json(target / "coverage.json", coverage)
    campaign_manifest = {
        **identity,
        "accepted_case_ids": [value["case_id"] for value in accepted],
        "accepted": len(accepted),
        "rejected": len(rejected),
        "coverage": coverage,
        "files": {
            name: _file_sha256(target / name)
            for name in (
                "study.resolved.json",
                "baseline.snapshot.json",
                "design_matrix.csv",
                "rejected.csv",
                "coverage.json",
            )
        },
    }
    _write_json(target / "manifest.json", campaign_manifest)
    return campaign_manifest
