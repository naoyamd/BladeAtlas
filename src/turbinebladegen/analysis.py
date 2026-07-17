"""Solver-neutral analysis planning, execution, and job-state tracking."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tomllib
from typing import Any, Mapping

from .audit import audit_campaign, file_sha256
from .boundary_conditions import (
    BoundaryCondition,
    load_boundary_conditions,
    render_boundary_condition_bundle,
)
from .splits import load_split_assignments


ANALYSIS_SCHEMA_VERSION = "1.0"
PLAN_SCHEMA_VERSION = "1.0"
STATE_SCHEMA_VERSION = "1.0"
_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_JOB_NAME_PATTERN = re.compile(r"[^A-Za-z0-9_.-]+")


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


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _relative_path(source: Path, destination: Path) -> str:
    return Path(os.path.relpath(destination, source)).as_posix()


def _validate_relative_path(value: str, label: str) -> str:
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{label} must be a non-empty relative path without '..'")
    if re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"{label} must not be an absolute Windows path")
    return normalized


def _json_safe_mapping(value: Mapping[str, Any], label: str) -> dict[str, Any]:
    result = {str(name): item for name, item in value.items()}
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must contain JSON-compatible finite values") from error
    return result


@dataclass(frozen=True)
class ExpectedOutput:
    """One scalar output expected from a solver adapter."""

    name: str
    unit: str
    description: str = ""
    required: bool = True

    def __post_init__(self) -> None:
        if not _NAME_PATTERN.fullmatch(self.name):
            raise ValueError(
                f"output name {self.name!r} must match {_NAME_PATTERN.pattern}"
            )
        if not self.unit.strip():
            raise ValueError(f"output {self.name!r} must declare a unit")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "description": self.description,
            "required": self.required,
        }


@dataclass(frozen=True)
class AnalysisSpec:
    """Resolved scientific configuration and machine execution profile."""

    name: str
    solver: str
    analysis_type: str
    mesh_level: str
    input_file: str
    required_boundaries: tuple[str, ...]
    outputs: tuple[ExpectedOutput, ...]
    boundary_conditions: tuple[BoundaryCondition, ...] = ()
    conditions: Mapping[str, Any] = field(default_factory=dict)
    command: tuple[str, ...] = ()
    working_directory: str = "{run_dir}"
    environment: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: int | None = None
    scheduler: Mapping[str, Any] = field(default_factory=dict)
    source_path: Path | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        for label, value in (
            ("analysis name", self.name),
            ("solver", self.solver),
            ("analysis type", self.analysis_type),
            ("mesh level", self.mesh_level),
        ):
            if not str(value).strip():
                raise ValueError(f"{label} must not be empty")
        object.__setattr__(
            self, "input_file", _validate_relative_path(self.input_file, "input_file")
        )
        if len(self.required_boundaries) != len(set(self.required_boundaries)):
            raise ValueError("required_boundaries must be unique")
        active_targets = tuple(
            condition.target for condition in self.boundary_conditions if condition.enabled
        )
        combined_boundaries = tuple(
            dict.fromkeys((*self.required_boundaries, *active_targets))
        )
        object.__setattr__(self, "required_boundaries", combined_boundaries)
        boundary_names = [condition.name for condition in self.boundary_conditions]
        if len(boundary_names) != len(set(boundary_names)):
            raise ValueError("boundary-condition names must be unique")
        output_names = [output.name for output in self.outputs]
        if len(output_names) != len(set(output_names)):
            raise ValueError("output names must be unique")
        if not self.outputs:
            raise ValueError("at least one expected scalar output is required")
        if any(not isinstance(token, str) or not token for token in self.command):
            raise ValueError("execution command must contain non-empty string tokens")
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive when specified")
        conditions = _json_safe_mapping(self.conditions, "conditions")
        scheduler = _json_safe_mapping(self.scheduler, "scheduler")
        environment = {str(name): str(value) for name, value in self.environment.items()}
        object.__setattr__(self, "conditions", conditions)
        object.__setattr__(self, "scheduler", scheduler)
        object.__setattr__(self, "environment", environment)

    def scientific_dict(self) -> dict[str, Any]:
        return {
            "schema_version": ANALYSIS_SCHEMA_VERSION,
            "analysis": {
                "name": self.name,
                "solver": self.solver,
                "analysis_type": self.analysis_type,
                "mesh_level": self.mesh_level,
                "input_file": self.input_file,
                "required_boundaries": list(self.required_boundaries),
            },
            "boundary_conditions": [
                condition.to_dict() for condition in self.boundary_conditions
            ],
            "conditions": dict(self.conditions),
            "outputs": [output.to_dict() for output in self.outputs],
        }

    def execution_dict(self) -> dict[str, Any]:
        return {
            "command": list(self.command),
            "working_directory": self.working_directory,
            "environment": dict(self.environment),
            "timeout_seconds": self.timeout_seconds,
            "scheduler": dict(self.scheduler),
        }

    @property
    def solver_config_id(self) -> str:
        return _identifier(self.scientific_dict())

    @property
    def execution_profile_id(self) -> str:
        return _identifier(self.execution_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.scientific_dict(),
            "solver_config_id": self.solver_config_id,
            "execution": self.execution_dict(),
            "execution_profile_id": self.execution_profile_id,
        }


def load_analysis_spec(path: str | Path) -> AnalysisSpec:
    """Load a versioned analysis definition from TOML."""

    source = Path(path).resolve()
    with source.open("rb") as handle:
        value = tomllib.load(handle)
    analysis = value.get("analysis", {})
    execution = value.get("execution", {})
    outputs = tuple(
        ExpectedOutput(
            name=str(item["name"]),
            unit=str(item["unit"]),
            description=str(item.get("description", "")),
            required=bool(item.get("required", True)),
        )
        for item in value.get("outputs", [])
    )
    command_value = execution.get("command", [])
    if isinstance(command_value, str):
        raise ValueError("execution.command must be an array of tokens, not a shell string")
    timeout = execution.get("timeout_seconds")
    return AnalysisSpec(
        name=str(analysis.get("name", "")),
        solver=str(analysis.get("solver", "")),
        analysis_type=str(analysis.get("analysis_type", "")),
        mesh_level=str(analysis.get("mesh_level", "")),
        input_file=str(analysis.get("input_file", "")),
        required_boundaries=tuple(
            str(item) for item in analysis.get("required_boundaries", [])
        ),
        outputs=outputs,
        boundary_conditions=load_boundary_conditions(
            value.get("boundary_conditions", [])
        ),
        conditions=dict(value.get("conditions", {})),
        command=tuple(str(token) for token in command_value),
        working_directory=str(execution.get("working_directory", "{run_dir}")),
        environment=dict(execution.get("environment", {})),
        timeout_seconds=int(timeout) if timeout is not None else None,
        scheduler=dict(value.get("scheduler", {})),
        source_path=source,
    )


def _read_design_case_order(study: Path) -> list[str]:
    with (study / "design_matrix.csv").open(
        "r", encoding="utf-8", newline=""
    ) as handle:
        return [row["case_id"] for row in csv.DictReader(handle)]


def _write_slurm_script(plan_directory: Path, plan: dict[str, Any]) -> Path:
    scheduler = plan["analysis"]["execution"].get("scheduler", {})
    name = _JOB_NAME_PATTERN.sub("-", plan["analysis"]["analysis"]["name"]).strip("-")
    name = name[:80] or "bladeatlas"
    job_count = len(plan["jobs"])
    directives = [
        f"#SBATCH --job-name={name}",
        f"#SBATCH --array=0-{job_count - 1}",
        f"#SBATCH --output={name}-%A_%a.out",
    ]
    mapped = {
        "time": "time",
        "partition": "partition",
        "account": "account",
        "cpus_per_task": "cpus-per-task",
        "memory": "mem",
    }
    for key, option in mapped.items():
        if key in scheduler:
            value = str(scheduler[key])
            if "\n" in value or "\r" in value:
                raise ValueError(f"scheduler {key} must not contain newlines")
            directives.append(f"#SBATCH --{option}={value}")
    for directive in scheduler.get("extra_directives", []):
        text = str(directive)
        if not text.startswith("#SBATCH ") or "\n" in text or "\r" in text:
            raise ValueError("extra scheduler directives must be one '#SBATCH ...' line")
        directives.append(text)
    script = "\n".join(
        [
            "#!/usr/bin/env bash",
            *directives,
            "set -euo pipefail",
            'plan_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"',
            "python -m turbinebladegen.cli run-job \"${plan_dir}\" \\",
            '  --index "${SLURM_ARRAY_TASK_ID}"',
            "",
        ]
    )
    target = plan_directory / "slurm_array.sh"
    target.write_text(script, encoding="utf-8", newline="\n")
    return target


def prepare_analysis_plan(
    study_directory: str | Path,
    analysis_config: str | Path,
    output_directory: str | Path,
    *,
    split_file: str | Path | None = None,
    include_splits: tuple[str, ...] = ("train", "validation", "test"),
) -> dict[str, Any]:
    """Create a reproducible per-case solver plan without running the solver."""

    study = Path(study_directory).resolve()
    target = Path(output_directory).resolve()
    spec = load_analysis_spec(analysis_config)
    audit = audit_campaign(study, deep=False)
    if not audit.passed:
        preview = "; ".join(audit.errors[:5])
        raise ValueError(f"campaign integrity audit failed before planning: {preview}")
    assignments = (
        load_split_assignments(split_file) if split_file is not None else {}
    )
    allowed_splits = set(include_splits)
    unknown_splits = allowed_splits - {"train", "validation", "test"}
    if unknown_splits:
        raise ValueError(f"unknown requested splits: {sorted(unknown_splits)}")
    case_ids = _read_design_case_order(study)
    if assignments:
        missing = sorted(set(case_ids) - set(assignments))
        extra = sorted(set(assignments) - set(case_ids))
        if missing or extra:
            raise ValueError(
                f"split/campaign case mismatch; missing={missing}, extra={extra}"
            )
        case_ids = [
            case_id for case_id in case_ids if assignments[case_id] in allowed_splits
        ]
    if not case_ids:
        raise ValueError("analysis selection contains no cases")
    target.mkdir(parents=True, exist_ok=True)

    manifest_hash = file_sha256(study / "manifest.json")
    identity = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "study_manifest_sha256": manifest_hash,
        "solver_config_id": spec.solver_config_id,
        "execution_profile_id": spec.execution_profile_id,
        "case_ids": case_ids,
        "included_splits": list(include_splits) if assignments else [],
    }
    plan_id = _identifier(identity)
    existing_path = target / "plan.json"
    if existing_path.is_file():
        existing = _read_json(existing_path)
        if existing.get("plan_id") != plan_id:
            raise ValueError(
                "output directory contains a different analysis plan; choose a new directory"
            )

    config_directory = spec.source_path.parent if spec.source_path else Path.cwd()
    jobs: list[dict[str, Any]] = []
    for index, case_id in enumerate(case_ids):
        case_directory = study / "cases" / case_id
        input_path = case_directory / spec.input_file
        if not input_path.is_file():
            raise FileNotFoundError(
                f"case {case_id} lacks configured solver input {spec.input_file}"
            )
        case_manifest = _read_json(case_directory / "manifest.json")
        boundary_names = set(case_manifest.get("boundary_tags", {}).values())
        missing_boundaries = sorted(set(spec.required_boundaries) - boundary_names)
        if missing_boundaries:
            raise ValueError(
                f"case {case_id} is missing required boundaries {missing_boundaries}"
            )
        parameters = _read_json(case_directory / "parameters.json")
        run_directory = target / "cases" / case_id
        run_directory.mkdir(parents=True, exist_ok=True)
        boundary_bundle = None
        if any(condition.enabled for condition in spec.boundary_conditions):
            boundary_bundle = render_boundary_condition_bundle(
                spec.boundary_conditions,
                case_directory,
                input_path,
                run_directory,
                case_id=case_id,
                plan_id=plan_id,
                solver_config_id=spec.solver_config_id,
            )
        case_file = run_directory / "analysis_case.json"
        case_document = {
            "schema_version": PLAN_SCHEMA_VERSION,
            "plan_id": plan_id,
            "job_index": index,
            "case_id": case_id,
            "split": assignments.get(case_id),
            "solver_config_id": spec.solver_config_id,
            "execution_profile_id": spec.execution_profile_id,
            "analysis": spec.scientific_dict()["analysis"],
            "conditions": dict(spec.conditions),
            "boundary_conditions": boundary_bundle,
            "expected_outputs": [output.to_dict() for output in spec.outputs],
            "physical_parameters": parameters.get("physical", {}),
            "geometry_descriptors": parameters.get("descriptors", {}),
            "paths": {
                "study_directory": _relative_path(run_directory, study),
                "case_directory": _relative_path(run_directory, case_directory),
                "input_file": _relative_path(run_directory, input_path),
                "run_directory": ".",
                "results_file": "results.json",
            },
            "input_sha256": file_sha256(input_path),
            "case_manifest_sha256": file_sha256(case_directory / "manifest.json"),
        }
        _write_json_atomic(case_file, case_document)
        state_path = run_directory / "state.json"
        if not state_path.exists():
            _write_json_atomic(
                state_path,
                {
                    "schema_version": STATE_SCHEMA_VERSION,
                    "plan_id": plan_id,
                    "case_id": case_id,
                    "status": "planned",
                    "attempt": 0,
                },
            )
        template = {
            "schema_version": "1.0",
            "case_id": case_id,
            "solver_config_id": spec.solver_config_id,
            "execution_profile_id": spec.execution_profile_id,
            "status": "succeeded",
            "solver": {"name": spec.solver, "version": "REPLACE_ME"},
            "input_sha256": case_document["input_sha256"],
            "boundary_conditions_sha256": (
                boundary_bundle["manifest_sha256"] if boundary_bundle else None
            ),
            "quantities": [
                {"name": output.name, "value": None, "unit": output.unit}
                for output in spec.outputs
            ],
            "messages": [],
        }
        _write_json_atomic(run_directory / "result_template.json", template)
        boundary_manifest_path = (
            run_directory / boundary_bundle["manifest"] if boundary_bundle else None
        )
        jobs.append(
            {
                "index": index,
                "case_id": case_id,
                "split": assignments.get(case_id),
                "case_file": _relative_path(target, case_file),
                "case_file_sha256": file_sha256(case_file),
                "input_file": _relative_path(target, input_path),
                "input_sha256": case_document["input_sha256"],
                "boundary_manifest": (
                    _relative_path(target, boundary_manifest_path)
                    if boundary_manifest_path
                    else ""
                ),
                "boundary_manifest_sha256": (
                    boundary_bundle["manifest_sha256"] if boundary_bundle else ""
                ),
            }
        )

    jobs_path = target / "jobs.csv"
    with jobs_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "index",
                "case_id",
                "split",
                "case_file",
                "case_file_sha256",
                "input_file",
                "input_sha256",
                "boundary_manifest",
                "boundary_manifest_sha256",
            ),
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(jobs)
    plan = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "plan_id": plan_id,
        "identity": identity,
        "analysis": spec.to_dict(),
        "source": {
            "study_directory": _relative_path(target, study),
            "study_manifest_sha256": manifest_hash,
            "analysis_config": _relative_path(target, spec.source_path)
            if spec.source_path
            else None,
            "analysis_config_sha256": file_sha256(spec.source_path)
            if spec.source_path
            else None,
            "config_directory": _relative_path(target, config_directory),
            "split_file": _relative_path(target, Path(split_file).resolve())
            if split_file
            else None,
            "split_file_sha256": file_sha256(split_file) if split_file else None,
        },
        "jobs": jobs,
        "files": {"jobs.csv": file_sha256(jobs_path)},
    }
    slurm_path = _write_slurm_script(target, plan)
    plan["files"][slurm_path.name] = file_sha256(slurm_path)
    _write_json_atomic(target / "plan.json", plan)
    return plan


def load_analysis_plan(plan_directory: str | Path) -> tuple[Path, dict[str, Any]]:
    plan_root = Path(plan_directory).resolve()
    plan_path = plan_root / "plan.json"
    if not plan_path.is_file():
        raise FileNotFoundError(f"analysis plan does not exist: {plan_path}")
    plan = _read_json(plan_path)
    if plan.get("schema_version") != PLAN_SCHEMA_VERSION:
        raise ValueError("unsupported analysis plan schema version")
    if plan.get("plan_id") != _identifier(plan.get("identity", {})):
        raise ValueError("analysis plan_id does not match its identity content")
    for relative, expected_hash in plan.get("files", {}).items():
        path = plan_root / relative
        if not path.is_file() or file_sha256(path) != expected_hash:
            raise ValueError(f"analysis plan file hash mismatch: {relative}")
    for job in plan.get("jobs", []):
        case_path = plan_root / job["case_file"]
        if (
            not case_path.is_file()
            or file_sha256(case_path) != job.get("case_file_sha256")
        ):
            raise ValueError(
                f"analysis case manifest hash mismatch: {job.get('case_id')}"
            )
        boundary_relative = job.get("boundary_manifest")
        if boundary_relative:
            boundary_path = plan_root / boundary_relative
            if (
                not boundary_path.is_file()
                or file_sha256(boundary_path)
                != job.get("boundary_manifest_sha256")
            ):
                raise ValueError(
                    f"boundary-condition manifest hash mismatch: {job.get('case_id')}"
                )
            boundary_document = _read_json(boundary_path)
            for name, details in boundary_document.get("artifacts", {}).items():
                artifact_path = boundary_path.parent / name
                if (
                    not artifact_path.is_file()
                    or file_sha256(artifact_path) != details.get("sha256")
                    or artifact_path.stat().st_size != int(details.get("bytes", -1))
                ):
                    raise ValueError(
                        f"boundary-condition artifact hash mismatch: "
                        f"{job.get('case_id')}/{name}"
                    )
    study = (plan_root / plan["source"]["study_directory"]).resolve()
    if file_sha256(study / "manifest.json") != plan["source"]["study_manifest_sha256"]:
        raise ValueError("source study manifest changed after analysis planning")
    return plan_root, plan


def _select_job(
    plan: dict[str, Any], index: int | None, case_id: str | None
) -> dict[str, Any]:
    if index is None and case_id is None:
        slurm_index = os.environ.get("SLURM_ARRAY_TASK_ID")
        if slurm_index is not None:
            index = int(slurm_index)
    if (index is None) == (case_id is None):
        raise ValueError("specify exactly one of job index or case_id")
    if index is not None:
        if index < 0 or index >= len(plan["jobs"]):
            raise ValueError(f"job index {index} is outside the plan")
        return plan["jobs"][index]
    matches = [job for job in plan["jobs"] if job["case_id"] == case_id]
    if len(matches) != 1:
        raise ValueError(f"case_id {case_id!r} is not unique in the plan")
    return matches[0]


def _expand_tokens(tokens: list[str], mapping: Mapping[str, str]) -> list[str]:
    try:
        return [token.format_map(mapping) for token in tokens]
    except KeyError as error:
        raise ValueError(f"unknown execution placeholder: {error.args[0]}") from error


def run_analysis_job(
    plan_directory: str | Path,
    *,
    index: int | None = None,
    case_id: str | None = None,
    dry_run: bool = False,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    """Run one planned command with shell=False and durable state/log records."""

    plan_root, plan = load_analysis_plan(plan_directory)
    job = _select_job(plan, index, case_id)
    case_file = (plan_root / job["case_file"]).resolve()
    case_document = _read_json(case_file)
    run_directory = case_file.parent
    input_path = (run_directory / case_document["paths"]["input_file"]).resolve()
    if not input_path.is_file() or file_sha256(input_path) != job["input_sha256"]:
        raise ValueError("solver input is missing or changed since analysis planning")
    config_directory = (plan_root / plan["source"]["config_directory"]).resolve()
    study_directory = (plan_root / plan["source"]["study_directory"]).resolve()
    source_case_directory = (
        run_directory / case_document["paths"]["case_directory"]
    ).resolve()
    mapping = {
        "python": sys.executable,
        "plan_dir": str(plan_root),
        "run_dir": str(run_directory),
        "case_file": str(case_file),
        "case_id": job["case_id"],
        "input_file": str(input_path),
        "study_dir": str(study_directory),
        "case_dir": str(source_case_directory),
        "config_dir": str(config_directory),
        "solver_config_id": plan["analysis"]["solver_config_id"],
        "execution_profile_id": plan["analysis"]["execution_profile_id"],
    }
    boundary_bundle = case_document.get("boundary_conditions")
    if boundary_bundle:
        boundary_manifest = run_directory / boundary_bundle["manifest"]
        mapping.update(
            {
                "boundary_manifest": str(boundary_manifest),
                "ansys_boundary_script": str(
                    run_directory / "apply_boundary_conditions_mechanical.py"
                ),
                "abaqus_boundary_include": str(
                    run_directory / "boundary_conditions_abaqus.inp"
                ),
                "calculix_boundary_include": str(
                    run_directory / "boundary_conditions_calculix.inp"
                ),
            }
        )
    execution = plan["analysis"]["execution"]
    command = _expand_tokens(list(execution.get("command", [])), mapping)
    if not command:
        raise ValueError("analysis execution command is empty; plan is preparation-only")
    working_token = str(execution.get("working_directory", "{run_dir}"))
    working_directory = Path(working_token.format_map(mapping)).resolve()
    working_directory.mkdir(parents=True, exist_ok=True)
    environment_overrides = {
        name: value.format_map(mapping)
        for name, value in execution.get("environment", {}).items()
    }
    selected_timeout = timeout_seconds or execution.get("timeout_seconds")
    preview = {
        "case_id": job["case_id"],
        "command": command,
        "working_directory": str(working_directory),
        "environment_overrides": environment_overrides,
        "timeout_seconds": selected_timeout,
    }
    if dry_run:
        return {"status": "dry-run", **preview}

    state_path = run_directory / "state.json"
    previous = _read_json(state_path) if state_path.is_file() else {}
    state = {
        "schema_version": STATE_SCHEMA_VERSION,
        "plan_id": plan["plan_id"],
        "case_id": job["case_id"],
        "status": "running",
        "attempt": int(previous.get("attempt", 0)) + 1,
        "started_utc": _now_utc(),
        **preview,
    }
    _write_json_atomic(state_path, state)
    stdout_path = run_directory / "stdout.log"
    stderr_path = run_directory / "stderr.log"
    environment = os.environ.copy()
    environment.update(environment_overrides)
    try:
        with stdout_path.open("w", encoding="utf-8", newline="\n") as stdout, \
            stderr_path.open("w", encoding="utf-8", newline="\n") as stderr:
            completed = subprocess.run(
                command,
                cwd=working_directory,
                env=environment,
                stdout=stdout,
                stderr=stderr,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=selected_timeout,
                check=False,
                shell=False,
            )
        state["return_code"] = completed.returncode
        state["status"] = "completed" if completed.returncode == 0 else "failed"
        if completed.returncode != 0:
            state["failure_reason"] = f"process exited with code {completed.returncode}"
    except subprocess.TimeoutExpired:
        state["return_code"] = None
        state["status"] = "failed"
        state["failure_reason"] = f"process exceeded timeout of {selected_timeout} seconds"
    except OSError as error:
        state["return_code"] = None
        state["status"] = "failed"
        state["failure_reason"] = f"cannot start solver command: {error}"
    state["finished_utc"] = _now_utc()
    state["stdout"] = {
        "path": stdout_path.name,
        "sha256": file_sha256(stdout_path) if stdout_path.is_file() else None,
    }
    state["stderr"] = {
        "path": stderr_path.name,
        "sha256": file_sha256(stderr_path) if stderr_path.is_file() else None,
    }
    results_path = run_directory / case_document["paths"]["results_file"]
    state["result_file_present"] = results_path.is_file()
    if results_path.is_file():
        state["result_file_sha256"] = file_sha256(results_path)
    _write_json_atomic(state_path, state)
    return state


def collect_analysis_status(
    plan_directory: str | Path, output_csv: str | Path | None = None
) -> dict[str, Any]:
    """Collect durable per-case execution states without interpreting results."""

    plan_root, plan = load_analysis_plan(plan_directory)
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for job in plan["jobs"]:
        case_file = (plan_root / job["case_file"]).resolve()
        state_path = case_file.parent / "state.json"
        state = _read_json(state_path) if state_path.is_file() else {"status": "missing"}
        status = str(state.get("status", "unknown"))
        counts[status] = counts.get(status, 0) + 1
        rows.append(
            {
                "index": job["index"],
                "case_id": job["case_id"],
                "split": job.get("split") or "",
                "status": status,
                "attempt": state.get("attempt", 0),
                "return_code": state.get("return_code", ""),
                "started_utc": state.get("started_utc", ""),
                "finished_utc": state.get("finished_utc", ""),
                "result_file_present": state.get("result_file_present", False),
                "failure_reason": state.get("failure_reason", ""),
            }
        )
    if output_csv is not None:
        target = Path(output_csv)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "plan_id": plan["plan_id"],
        "job_count": len(rows),
        "counts": counts,
        "rows": rows,
    }
