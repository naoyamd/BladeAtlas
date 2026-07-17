"""Traceable, review-gated boundary-condition resolution and rendering."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from .audit import file_sha256


BOUNDARY_CONDITION_SCHEMA_VERSION = "1.0"
_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_UNIT_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9*/^(). _-]*$")
_SUPPORTED_KINDS = {"fixed_support", "displacement", "pressure"}
_COMPONENT_DOF = {"x": 1, "y": 2, "z": 3}
_SI_UNITS: dict[str, dict[str, float]] = {
    "displacement": {"m": 1.0, "cm": 1.0e-2, "mm": 1.0e-3, "um": 1.0e-6},
    "pressure": {"Pa": 1.0, "kPa": 1.0e3, "MPa": 1.0e6, "GPa": 1.0e9},
}
_BASE_UNIT = {"displacement": "m", "pressure": "Pa"}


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


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a scalar number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    temporary.replace(path)


def _write_json_atomic(path: Path, value: Any) -> None:
    _write_text_atomic(
        path,
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _relative_path(source: Path, destination: Path) -> str:
    return Path(os.path.relpath(destination, source)).as_posix()


@dataclass(frozen=True)
class BoundaryCondition:
    """One solver-neutral condition attached to a canonical physical boundary."""

    name: str
    kind: str
    target: str
    scope: str = "face"
    value: float | None = None
    unit: str | None = None
    components: Mapping[str, float] = field(default_factory=dict)
    coordinate_system: str | None = None
    normal_direction: str | None = None
    enabled: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        kind = self.kind.strip().lower()
        scope = self.scope.strip().lower()
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "scope", scope)
        if not _NAME_PATTERN.fullmatch(self.name):
            raise ValueError(
                f"boundary-condition name {self.name!r} must match {_NAME_PATTERN.pattern}"
            )
        if not _NAME_PATTERN.fullmatch(self.target):
            raise ValueError(
                f"boundary target {self.target!r} must match {_NAME_PATTERN.pattern}"
            )
        if kind not in _SUPPORTED_KINDS:
            raise ValueError(
                f"boundary condition {self.name!r} has unsupported kind {kind!r}; "
                f"choose one of {sorted(_SUPPORTED_KINDS)}"
            )
        if scope != "face":
            raise ValueError(
                f"boundary condition {self.name!r} must use scope='face'; "
                "nodal scoping is intentionally not inferred"
            )
        components = {
            str(axis).lower(): _finite_number(value, f"{self.name}.{axis}")
            for axis, value in self.components.items()
        }
        unknown_axes = sorted(set(components) - set(_COMPONENT_DOF))
        if unknown_axes:
            raise ValueError(
                f"boundary condition {self.name!r} has unknown components {unknown_axes}"
            )
        object.__setattr__(self, "components", components)
        if not isinstance(self.enabled, bool):
            raise ValueError(f"boundary condition {self.name!r} enabled must be boolean")

        if kind == "fixed_support":
            if self.value is not None or self.unit is not None or components:
                raise ValueError(
                    f"fixed support {self.name!r} must not define value, unit, or components"
                )
            if self.coordinate_system is not None or self.normal_direction is not None:
                raise ValueError(
                    f"fixed support {self.name!r} must not define coordinate or normal direction"
                )
            return

        if not self.unit or not _UNIT_PATTERN.fullmatch(self.unit):
            raise ValueError(
                f"boundary condition {self.name!r} must declare a safe ASCII unit"
            )
        allowed_units = _SI_UNITS[kind]
        if self.unit not in allowed_units:
            raise ValueError(
                f"boundary condition {self.name!r} unit must be one of "
                f"{sorted(allowed_units)}"
            )

        if kind == "pressure":
            if self.value is None:
                raise ValueError(f"pressure {self.name!r} requires value")
            value = _finite_number(self.value, f"{self.name}.value")
            if value < 0.0:
                raise ValueError(
                    f"pressure {self.name!r} value must be non-negative; "
                    "use normal_direction to express polarity"
                )
            object.__setattr__(self, "value", value)
            if components:
                raise ValueError(f"pressure {self.name!r} must not define components")
            if self.coordinate_system is not None:
                raise ValueError(
                    f"pressure {self.name!r} uses the surface normal and must not define "
                    "coordinate_system"
                )
            if self.normal_direction not in {"inward", "outward"}:
                raise ValueError(
                    f"pressure {self.name!r} must explicitly set "
                    "normal_direction='inward' or 'outward'"
                )
            return

        if self.value is not None:
            raise ValueError(
                f"displacement {self.name!r} uses components and must not define value"
            )
        if not components:
            raise ValueError(
                f"displacement {self.name!r} requires at least one x/y/z component"
            )
        if self.coordinate_system != "global":
            raise ValueError(
                f"displacement {self.name!r} must explicitly use "
                "coordinate_system='global'; local transforms require manual review"
            )
        if self.normal_direction is not None:
            raise ValueError(
                f"displacement {self.name!r} must not define normal_direction"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "target": self.target,
            "scope": self.scope,
            "value": self.value,
            "unit": self.unit,
            "components": dict(self.components),
            "coordinate_system": self.coordinate_system,
            "normal_direction": self.normal_direction,
            "enabled": self.enabled,
            "description": self.description,
        }

    def si_values(self) -> dict[str, Any]:
        """Return solver-neutral values in the campaign's m-kg-s unit system."""

        if self.kind == "fixed_support":
            return {"unit_system": "m-kg-s", "constrained_dofs": [1, 2, 3]}
        factor = _SI_UNITS[self.kind][str(self.unit)]
        if self.kind == "displacement":
            return {
                "unit_system": "m-kg-s",
                "unit": _BASE_UNIT[self.kind],
                "coordinate_system": "global",
                "components": {
                    axis: value * factor for axis, value in self.components.items()
                },
            }
        magnitude = float(self.value) * factor
        signed = magnitude if self.normal_direction == "inward" else -magnitude
        return {
            "unit_system": "m-kg-s",
            "unit": _BASE_UNIT[self.kind],
            "magnitude": magnitude,
            "normal_direction": self.normal_direction,
            "solver_signed_value": signed,
            "positive_solver_direction": "inward",
        }


def load_boundary_conditions(values: Any) -> tuple[BoundaryCondition, ...]:
    """Load and strictly validate ``[[boundary_conditions]]`` TOML objects."""

    if values is None:
        return ()
    if not isinstance(values, list):
        raise ValueError("boundary_conditions must be an array of TOML tables")
    allowed = {
        "name",
        "kind",
        "target",
        "scope",
        "value",
        "unit",
        "components",
        "coordinate_system",
        "normal_direction",
        "enabled",
        "description",
    }
    conditions: list[BoundaryCondition] = []
    for index, raw in enumerate(values):
        if not isinstance(raw, dict):
            raise ValueError(f"boundary_conditions[{index}] must be a table")
        unknown = sorted(set(raw) - allowed)
        if unknown:
            raise ValueError(
                f"boundary_conditions[{index}] has unknown fields {unknown}"
            )
        try:
            condition = BoundaryCondition(
                name=str(raw["name"]),
                kind=str(raw["kind"]),
                target=str(raw["target"]),
                scope=str(raw.get("scope", "face")),
                value=raw.get("value"),
                unit=str(raw["unit"]) if "unit" in raw else None,
                components=dict(raw.get("components", {})),
                coordinate_system=(
                    str(raw["coordinate_system"])
                    if "coordinate_system" in raw
                    else None
                ),
                normal_direction=(
                    str(raw["normal_direction"])
                    if "normal_direction" in raw
                    else None
                ),
                enabled=raw.get("enabled", True),
                description=str(raw.get("description", "")),
            )
        except KeyError as error:
            raise ValueError(
                f"boundary_conditions[{index}] is missing required field {error.args[0]!r}"
            ) from error
        conditions.append(condition)
    names = [condition.name for condition in conditions]
    if len(names) != len(set(names)):
        raise ValueError("boundary-condition names must be unique")
    return tuple(conditions)


def _parse_abaqus_surface_groups(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Read the small surface-definition subset emitted by BladeAtlas."""

    result: dict[str, list[dict[str, Any]]] = {}
    current: str | None = None
    name_pattern = re.compile(r"(?:^|,)\s*NAME\s*=\s*([^,\s]+)", re.IGNORECASE)
    with path.open("r", encoding="ascii") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            upper = line.upper()
            if upper.startswith("*SURFACE"):
                match = name_pattern.search(line)
                current = match.group(1).upper() if match else None
                if current:
                    result.setdefault(current, [])
                continue
            if line.startswith("*"):
                current = None
                continue
            if not current or not line or line.startswith("**"):
                continue
            parts = [part.strip().upper() for part in line.split(",")]
            if len(parts) < 2 or not re.fullmatch(r"S[1-9][0-9]*", parts[1]):
                continue
            face_number = int(parts[1][1:])
            result[current].append(
                {
                    "element_set": parts[0],
                    "face_label": parts[1],
                    "pressure_label": f"P{face_number}",
                    "element_count": None,
                }
            )
    return result


def resolve_boundary_conditions(
    conditions: Iterable[BoundaryCondition],
    case_directory: str | Path,
    input_path: str | Path,
) -> dict[str, Any]:
    """Resolve canonical targets to every available solver transfer mapping."""

    case_root = Path(case_directory).resolve()
    active_input = Path(input_path).resolve()
    transfer_path = case_root / "geometry" / "solver_transfer.json"
    if not transfer_path.is_file():
        raise FileNotFoundError(
            f"solver transfer manifest is required for boundary resolution: {transfer_path}"
        )
    transfer = _read_json(transfer_path)
    if transfer.get("schema_version") != "1.0":
        raise ValueError("unsupported solver_transfer.json schema version")
    if transfer.get("coordinate_system", {}).get("linear_unit") != "m":
        raise ValueError("boundary adapters currently require geometry coordinates in metres")
    abaqus_file = transfer.get("files", {}).get("abaqus_inp", {}).get("path")
    if not abaqus_file:
        raise ValueError(
            "boundary automation requires the INP exporter with nodal and face components"
        )
    expected_input = (transfer_path.parent / str(abaqus_file)).resolve()
    if active_input != expected_input:
        raise ValueError(
            "boundary automation requires analysis.input_file to select the generated "
            f"Abaqus/ANSYS External Model INP ({expected_input})"
        )
    surface_groups = _parse_abaqus_surface_groups(expected_input)
    boundaries: dict[str, dict[str, Any]] = {}
    for item in transfer.get("boundaries", []):
        name = str(item.get("canonical_name", ""))
        if not name or name in boundaries:
            raise ValueError("solver transfer boundaries must have unique canonical names")
        boundaries[name] = dict(item)

    resolved: list[dict[str, Any]] = []
    for condition in conditions:
        if not condition.enabled:
            continue
        target = boundaries.get(condition.target)
        if target is None:
            raise ValueError(
                f"boundary condition {condition.name!r} references unknown canonical "
                f"target {condition.target!r}; available={sorted(boundaries)}"
            )
        node_set = str(target.get("abaqus_node_set", ""))
        face_surface = str(target.get("abaqus_face_surface", ""))
        if not node_set or not face_surface:
            raise ValueError(
                f"boundary target {condition.target!r} lacks INP node/surface mappings"
            )
        face_element_sets = list(target.get("abaqus_face_element_sets", []))
        if not face_element_sets:
            face_element_sets = surface_groups.get(face_surface.upper(), [])
        if condition.kind == "pressure" and not face_element_sets:
            raise ValueError(
                f"pressure target {condition.target!r} has no element-face groups"
            )
        mapping = {
            "canonical_name": condition.target,
            "boundary_id": int(target["boundary_id"]),
            "triangle_count": int(target.get("triangle_count", 0)),
            "ansys_mechanical_named_selection": face_surface,
            "abaqus_node_set": node_set,
            "abaqus_face_surface": face_surface,
            "abaqus_face_element_sets": face_element_sets,
            "calculix_node_set": node_set,
            "calculix_face_element_sets": face_element_sets,
            "nastran_set1_id": target.get("nastran_set1_id"),
            "gmsh_physical_group": {
                "dimension": 2,
                "id": int(target["boundary_id"]),
                "name": condition.target,
            },
            "stl_patch": target.get("stl_patch"),
        }
        if mapping["triangle_count"] <= 0:
            raise ValueError(f"boundary target {condition.target!r} is empty")
        resolved_item = {
            "condition": condition.to_dict(),
            "si": condition.si_values(),
            "target_mapping": mapping,
            "adapter_status": {
                "ansys_mechanical": "generated",
                "abaqus": "generated",
                "calculix": "generated",
                "nastran": "mapping_only",
                "gmsh": "mapping_only",
            },
        }
        resolved_item["resolved_condition_id"] = _identifier(resolved_item)
        resolved.append(resolved_item)
    return {
        "schema_version": BOUNDARY_CONDITION_SCHEMA_VERSION,
        "coordinate_system": transfer["coordinate_system"],
        "volume_region": transfer.get("mesh", {}).get("volume_region"),
        "input": {
            "path": str(active_input),
            "sha256": file_sha256(active_input),
            "solver_transfer_sha256": file_sha256(transfer_path),
        },
        "boundary_map_id": _identifier(
            [
                {
                    "boundary_id": item["boundary_id"],
                    "canonical_name": item["canonical_name"],
                    "triangle_count": item.get("triangle_count"),
                }
                for item in transfer.get("boundaries", [])
            ]
        ),
        "conditions": resolved,
    }


def _format_number(value: float) -> str:
    text = f"{float(value):.17g}"
    return "0.0" if text == "-0" else text


def _render_abaqus(resolution: Mapping[str, Any]) -> str:
    lines = [
        "** BladeAtlas boundary-condition include for Abaqus",
        "** REVIEW REQUIRED: include inside the intended analysis step; no solve is started",
        "** Values are converted to the m-kg-s unit system used by the generated mesh",
    ]
    for item in resolution["conditions"]:
        condition = item["condition"]
        mapping = item["target_mapping"]
        si = item["si"]
        lines.append(f"** {condition['name']}: {condition['kind']} on {condition['target']}")
        if condition["kind"] == "fixed_support":
            lines.extend(["*BOUNDARY", f"{mapping['abaqus_node_set']}, 1, 3, 0.0"])
        elif condition["kind"] == "displacement":
            lines.append("*BOUNDARY")
            for axis, value in sorted(
                si["components"].items(), key=lambda pair: _COMPONENT_DOF[pair[0]]
            ):
                dof = _COMPONENT_DOF[axis]
                lines.append(
                    f"{mapping['abaqus_node_set']}, {dof}, {dof}, {_format_number(value)}"
                )
        else:
            lines.extend(
                [
                    "*DSLOAD",
                    f"{mapping['abaqus_face_surface']}, P, "
                    f"{_format_number(si['solver_signed_value'])}",
                ]
            )
    return "\n".join(lines) + "\n"


def _render_calculix(resolution: Mapping[str, Any]) -> str:
    lines = [
        "** BladeAtlas boundary-condition include for CalculiX",
        "** REVIEW REQUIRED: include inside the intended analysis step; no solve is started",
        "** Values are converted to the m-kg-s unit system used by the generated mesh",
    ]
    for item in resolution["conditions"]:
        condition = item["condition"]
        mapping = item["target_mapping"]
        si = item["si"]
        lines.append(f"** {condition['name']}: {condition['kind']} on {condition['target']}")
        if condition["kind"] == "fixed_support":
            lines.extend(["*BOUNDARY", f"{mapping['calculix_node_set']}, 1, 3, 0.0"])
        elif condition["kind"] == "displacement":
            lines.append("*BOUNDARY")
            for axis, value in sorted(
                si["components"].items(), key=lambda pair: _COMPONENT_DOF[pair[0]]
            ):
                dof = _COMPONENT_DOF[axis]
                lines.append(
                    f"{mapping['calculix_node_set']}, {dof}, {dof}, {_format_number(value)}"
                )
        else:
            lines.append("*DLOAD")
            for face in mapping["calculix_face_element_sets"]:
                lines.append(
                    f"{face['element_set']}, {face['pressure_label']}, "
                    f"{_format_number(si['solver_signed_value'])}"
                )
    return "\n".join(lines) + "\n"


def _python_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _render_ansys_mechanical(resolution: Mapping[str, Any]) -> str:
    locations = sorted(
        {
            item["target_mapping"]["ansys_mechanical_named_selection"]
            for item in resolution["conditions"]
        }
    )
    object_names = [
        f"BladeAtlas__{item['condition']['name']}" for item in resolution["conditions"]
    ]
    lines = [
        "# BladeAtlas ANSYS Mechanical boundary-condition script.",
        "# REVIEW REQUIRED. This creates objects but intentionally does not solve.",
        "# Compatible with the Mechanical scripting API style used by IronPython/CPython.",
        "",
        "def _collection_count(items):",
        "    try:",
        "        return int(items.Count)",
        "    except Exception:",
        "        return len(items)",
        "",
        f"EXPECTED_LOCATIONS = {json.dumps(locations, ensure_ascii=True)}",
        f"OUTPUT_NAMES = {json.dumps(object_names, ensure_ascii=True)}",
        "locations = {}",
        "for expected_name in EXPECTED_LOCATIONS:",
        "    matches = DataModel.GetObjectsByName(expected_name)",
        "    if _collection_count(matches) != 1:",
        "        raise Exception(\"Expected exactly one Named Selection '{0}', found {1}\".format(",
        "            expected_name, _collection_count(matches)))",
        "    locations[expected_name] = matches[0]",
        "for output_name in OUTPUT_NAMES:",
        "    existing = DataModel.GetObjectsByName(output_name)",
        "    if _collection_count(existing) != 0:",
        "        raise Exception(\"Refusing to duplicate existing object '{0}'\".format(output_name))",
        "analyses = DataModel.AnalysisList",
        "if _collection_count(analyses) != 1:",
        "    raise Exception(\"Expected exactly one Mechanical analysis; select/apply manually when multiple analyses exist\")",
        "analysis = analyses[0]",
        "if analysis.PhysicsType != PhysicsType.Mechanical:",
        "    raise Exception(\"The only analysis is not a Mechanical physics analysis\")",
        "created = []",
    ]
    for index, item in enumerate(resolution["conditions"]):
        condition = item["condition"]
        si = item["si"]
        location = item["target_mapping"]["ansys_mechanical_named_selection"]
        variable = f"bc_{index}"
        if condition["kind"] == "fixed_support":
            lines.append(f"{variable} = analysis.AddFixedSupport()")
        elif condition["kind"] == "displacement":
            lines.extend(
                [
                    f"{variable} = analysis.AddDisplacement()",
                    f"{variable}.DefineBy = LoadDefineBy.Components",
                ]
            )
        else:
            lines.append(f"{variable} = analysis.AddPressure()")
        lines.extend(
            [
                f"{variable}.Name = {_python_string(object_names[index])}",
                f"{variable}.Location = locations[{_python_string(location)}]",
            ]
        )
        if condition["kind"] == "displacement":
            for axis, value in sorted(
                si["components"].items(), key=lambda pair: _COMPONENT_DOF[pair[0]]
            ):
                component = {"x": "XComponent", "y": "YComponent", "z": "ZComponent"}[axis]
                quantity = f"{_format_number(value)} [m]"
                lines.append(
                    f"{variable}.{component}.Output.DiscreteValues = "
                    f"[Quantity({_python_string(quantity)})]"
                )
        elif condition["kind"] == "pressure":
            quantity = f"{_format_number(si['solver_signed_value'])} [Pa]"
            lines.append(
                f"{variable}.Magnitude.Output.DiscreteValues = "
                f"[Quantity({_python_string(quantity)})]"
            )
        lines.append(f"created.append({variable})")
    lines.extend(
        [
            "print(\"BladeAtlas created {0} reviewed boundary-condition candidates.\".format(len(created)))",
            "print(\"Inspect scoping, units, pressure arrows, analysis settings, and material before solving.\")",
            "",
        ]
    )
    return "\n".join(lines)


def _render_review_markdown(
    resolution: Mapping[str, Any], case_id: str, plan_id: str
) -> str:
    lines = [
        "# Boundary-condition review gate",
        "",
        f"- Case: `{case_id}`",
        f"- Analysis plan: `{plan_id}`",
        f"- Boundary map: `{resolution['boundary_map_id']}`",
        "- Generated unit system: `m-kg-s`",
        "- Status: **human review required before solve**",
        "",
        "| Condition | Kind | Canonical target | ANSYS Named Selection | SI value |",
        "|---|---|---|---|---|",
    ]
    for item in resolution["conditions"]:
        condition = item["condition"]
        si = item["si"]
        if condition["kind"] == "fixed_support":
            value = "DOF 1-3 = 0"
        elif condition["kind"] == "displacement":
            value = ", ".join(
                f"{axis}={_format_number(component)} m"
                for axis, component in sorted(si["components"].items())
            )
        else:
            value = (
                f"{_format_number(si['magnitude'])} Pa {si['normal_direction']} "
                f"(solver signed {_format_number(si['solver_signed_value'])} Pa)"
            )
        lines.append(
            f"| `{condition['name']}` | `{condition['kind']}` | "
            f"`{condition['target']}` | "
            f"`{item['target_mapping']['ansys_mechanical_named_selection']}` | {value} |"
        )
    mandatory_checks = [
        "Confirm the imported mesh is the hashed `structure.inp` recorded in the resolved manifest.",
        "In ANSYS External Model, enable processing of both nodal and element-face components.",
        "Confirm the Mechanical unit system is consistent with m-kg-s before applying values.",
        "Inspect every Named Selection on one representative case and verify it is non-empty.",
    ]
    if any(
        item["condition"]["kind"] == "pressure"
        for item in resolution["conditions"]
    ):
        mandatory_checks.append(
            "Inspect pressure arrows; inward/outward intent must match the physical load convention."
        )
    mandatory_checks.extend(
        [
            "Assign and verify material, section, analysis settings, contacts, and result requests separately.",
            "For modal analysis, confirm that only constraints relevant to the eigenproblem are active.",
            "Do not treat `surface_1`/`surface_2` as pressure/suction sides without an external aerodynamic convention.",
        ]
    )
    lines.extend(
        [
            "",
            "## Mandatory checks",
            "",
            *(f"- {check}" for check in mandatory_checks),
            "",
            "The generated Mechanical script aborts on missing/duplicate Named Selections, existing output names, or multiple analyses. It never starts a solve.",
            "",
        ]
    )
    return "\n".join(lines)


def render_boundary_condition_bundle(
    conditions: Iterable[BoundaryCondition],
    case_directory: str | Path,
    input_path: str | Path,
    output_directory: str | Path,
    *,
    case_id: str,
    plan_id: str,
    solver_config_id: str,
) -> dict[str, Any]:
    """Resolve conditions and write review-gated solver-specific artifacts."""

    active = tuple(condition for condition in conditions if condition.enabled)
    if not active:
        raise ValueError("cannot render a boundary bundle without enabled conditions")
    target = Path(output_directory).resolve()
    target.mkdir(parents=True, exist_ok=True)
    resolution = resolve_boundary_conditions(active, case_directory, input_path)
    resolution["case_id"] = case_id
    resolution["plan_id"] = plan_id
    resolution["solver_config_id"] = solver_config_id
    resolution["input"]["path"] = _relative_path(target, Path(input_path).resolve())

    ansys_path = target / "apply_boundary_conditions_mechanical.py"
    abaqus_path = target / "boundary_conditions_abaqus.inp"
    calculix_path = target / "boundary_conditions_calculix.inp"
    review_path = target / "boundary_review.md"
    _write_text_atomic(ansys_path, _render_ansys_mechanical(resolution))
    _write_text_atomic(abaqus_path, _render_abaqus(resolution))
    _write_text_atomic(calculix_path, _render_calculix(resolution))
    _write_text_atomic(
        review_path, _render_review_markdown(resolution, case_id, plan_id)
    )
    artifact_paths = (ansys_path, abaqus_path, calculix_path, review_path)
    resolution["review_gate"] = {
        "required": True,
        "automatic_solve": False,
        "review_file": review_path.name,
    }
    resolution["adapters"] = {
        "ansys_mechanical": {
            "path": ansys_path.name,
            "mode": "create_objects_after_preflight",
            "solve": False,
        },
        "abaqus": {
            "path": abaqus_path.name,
            "mode": "step_include",
            "pressure_keyword": "DSLOAD",
        },
        "calculix": {
            "path": calculix_path.name,
            "mode": "step_include",
            "pressure_keyword": "DLOAD",
        },
    }
    resolution["artifacts"] = {
        path.name: {"sha256": file_sha256(path), "bytes": path.stat().st_size}
        for path in artifact_paths
    }
    resolution["bundle_id"] = _identifier(
        {
            "case_id": case_id,
            "plan_id": plan_id,
            "solver_config_id": solver_config_id,
            "input_sha256": resolution["input"]["sha256"],
            "boundary_map_id": resolution["boundary_map_id"],
            "conditions": resolution["conditions"],
            "artifacts": resolution["artifacts"],
        }
    )
    manifest_path = target / "boundary_conditions.resolved.json"
    _write_json_atomic(manifest_path, resolution)
    return {
        "bundle_id": resolution["bundle_id"],
        "manifest": manifest_path.name,
        "manifest_sha256": file_sha256(manifest_path),
        "review_required": True,
        "artifacts": {
            name: details["sha256"]
            for name, details in resolution["artifacts"].items()
        },
    }
