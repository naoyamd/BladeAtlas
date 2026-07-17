"""TOML configuration and design-variable definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any, Mapping


@dataclass(frozen=True)
class ParameterSpec:
    """A bounded continuous design variable with a documented neutral value."""

    name: str
    lower: float
    upper: float
    baseline: float
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("parameter name must not be empty")
        if not self.lower < self.upper:
            raise ValueError(f"{self.name}: lower must be smaller than upper")
        if not self.lower <= self.baseline <= self.upper:
            raise ValueError(f"{self.name}: baseline must lie inside bounds")

    def from_unit(self, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("unit design coordinate must lie in [0, 1]")
        return self.lower + value * (self.upper - self.lower)

    def to_unit(self, value: float) -> float:
        if not self.lower <= value <= self.upper:
            raise ValueError(f"{self.name}: value is outside configured bounds")
        return (value - self.lower) / (self.upper - self.lower)


DEFAULT_PARAMETER_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec("chord_scale_root", 0.92, 1.08, 1.0, "root chord multiplier"),
    ParameterSpec("chord_scale_mid", 0.90, 1.10, 1.0, "midspan chord multiplier"),
    ParameterSpec("chord_scale_tip", 0.90, 1.10, 1.0, "tip chord multiplier"),
    ParameterSpec("thickness_scale_root", 0.88, 1.12, 1.0, "root t/c multiplier"),
    ParameterSpec("thickness_scale_mid", 0.85, 1.15, 1.0, "midspan t/c multiplier"),
    ParameterSpec("thickness_scale_tip", 0.85, 1.15, 1.0, "tip t/c multiplier"),
    ParameterSpec("camber_scale_root", 0.90, 1.10, 1.0, "root camber residual multiplier"),
    ParameterSpec("camber_scale_mid", 0.85, 1.15, 1.0, "midspan camber residual multiplier"),
    ParameterSpec("camber_scale_tip", 0.85, 1.15, 1.0, "tip camber residual multiplier"),
    ParameterSpec("twist_delta_root_deg", -2.0, 2.0, 0.0, "root restagger angle in degrees"),
    ParameterSpec("twist_delta_mid_deg", -3.0, 3.0, 0.0, "midspan restagger angle in degrees"),
    ParameterSpec("twist_delta_tip_deg", -4.0, 4.0, 0.0, "tip restagger angle in degrees"),
    ParameterSpec("sweep_mid_chord", -0.04, 0.04, 0.0, "midspan axial shift / local chord"),
    ParameterSpec("sweep_tip_chord", -0.08, 0.08, 0.0, "tip axial shift / local chord"),
    ParameterSpec("lean_mid_chord", -0.04, 0.04, 0.0, "midspan tangential shift / local chord"),
    ParameterSpec("lean_tip_chord", -0.08, 0.08, 0.0, "tip tangential shift / local chord"),
    ParameterSpec("leading_edge_thickness_scale", 0.80, 1.20, 1.0, "localized leading-edge thickness multiplier"),
    ParameterSpec("trailing_edge_thickness_scale", 0.80, 1.20, 1.0, "localized trailing-edge thickness multiplier"),
)

DEFAULT_SPEC_BY_NAME = {spec.name: spec for spec in DEFAULT_PARAMETER_SPECS}


@dataclass(frozen=True)
class StudyConfig:
    """Resolved configuration for a deterministic geometry campaign."""

    baseline: str = "rotor67"
    n_cases: int = 16
    seed: int = 6701
    n_span: int = 17
    n_chord: int = 49
    n_thickness: int = 4
    candidate_pool_factor: int = 12
    max_rejection_fraction: float = 0.70
    parameters: tuple[ParameterSpec, ...] = DEFAULT_PARAMETER_SPECS
    formats: tuple[str, ...] = ("npz", "stl", "vtu", "msh", "inp", "bdf", "csv")
    source_path: Path | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.n_cases < 1:
            raise ValueError("n_cases must be positive")
        if self.n_span < 2 or self.n_chord < 3 or self.n_thickness < 1:
            raise ValueError("n_span>=2, n_chord>=3, and n_thickness>=1 are required")
        if self.candidate_pool_factor < 2:
            raise ValueError("candidate_pool_factor must be at least two")
        if not 0.0 <= self.max_rejection_fraction < 1.0:
            raise ValueError("max_rejection_fraction must lie in [0, 1)")
        names = [parameter.name for parameter in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError("parameter names must be unique")
        supported = {"npz", "stl", "obj", "vtu", "msh", "inp", "bdf", "csv"}
        unknown = set(self.formats) - supported
        if unknown:
            raise ValueError(f"unsupported output formats: {sorted(unknown)}")

    @property
    def parameter_names(self) -> tuple[str, ...]:
        return tuple(parameter.name for parameter in self.parameters)

    @property
    def neutral_parameters(self) -> dict[str, float]:
        return {parameter.name: parameter.baseline for parameter in self.parameters}

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline,
            "n_cases": self.n_cases,
            "seed": self.seed,
            "resolution": {
                "n_span": self.n_span,
                "n_chord": self.n_chord,
                "n_thickness": self.n_thickness,
            },
            "candidate_pool_factor": self.candidate_pool_factor,
            "max_rejection_fraction": self.max_rejection_fraction,
            "formats": list(self.formats),
            "parameters": {
                parameter.name: {
                    "lower": parameter.lower,
                    "upper": parameter.upper,
                    "baseline": parameter.baseline,
                    "description": parameter.description,
                }
                for parameter in self.parameters
            },
        }


def _parameter_specs(values: Mapping[str, Any] | None) -> tuple[ParameterSpec, ...]:
    if not values:
        return DEFAULT_PARAMETER_SPECS
    specs: list[ParameterSpec] = []
    for name, settings in values.items():
        default = DEFAULT_SPEC_BY_NAME.get(name)
        if default is None:
            raise ValueError(f"unknown physical design parameter: {name}")
        specs.append(
            ParameterSpec(
                name=name,
                lower=float(settings.get("lower", settings.get("low", default.lower))),
                upper=float(settings.get("upper", settings.get("high", default.upper))),
                baseline=float(settings.get("baseline", default.baseline)),
                description=str(settings.get("description", default.description)),
            )
        )
    return tuple(specs)


def load_study_config(path: str | Path) -> StudyConfig:
    """Load and validate a TOML study configuration."""

    source = Path(path).resolve()
    with source.open("rb") as handle:
        value = tomllib.load(handle)
    study = value.get("study", {})
    resolution = value.get("resolution", {})
    output = value.get("output", {})
    baseline = str(study.get("baseline", "rotor67"))
    candidate = Path(baseline)
    if candidate.suffix and not candidate.is_absolute():
        baseline = str((source.parent / candidate).resolve())
    return StudyConfig(
        baseline=baseline,
        n_cases=int(study.get("n_cases", 16)),
        seed=int(study.get("seed", 6701)),
        n_span=int(resolution.get("n_span", 17)),
        n_chord=int(resolution.get("n_chord", 49)),
        n_thickness=int(resolution.get("n_thickness", 4)),
        candidate_pool_factor=int(study.get("candidate_pool_factor", 12)),
        max_rejection_fraction=float(study.get("max_rejection_fraction", 0.70)),
        formats=tuple(str(v).lower() for v in output.get("formats", StudyConfig.formats)),
        parameters=_parameter_specs(value.get("parameters")),
        source_path=source,
    )
