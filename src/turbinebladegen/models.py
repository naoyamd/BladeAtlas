"""Core, solver-independent geometry and mesh data models.

All internal linear dimensions are metres and all angles are radians.  The
global Cartesian convention is ``(x, y, z)`` = (axial, radial-at-theta-zero,
circumferential).  Cylindrical input therefore maps as
``(x, r*cos(theta), r*sin(theta))``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from numpy.typing import NDArray


FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


def _float_array(values: Any, *, ndim: int = 1) -> FloatArray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != ndim:
        raise ValueError(f"expected a {ndim}-D array, got shape {array.shape}")
    if not np.all(np.isfinite(array)):
        raise ValueError("coordinates must contain only finite values")
    return np.ascontiguousarray(array)


@dataclass(frozen=True)
class CylindricalSection:
    """One blade section on a surface of revolution.

    The two surfaces share the same axial/radial sampling, as in NASA TP-2879.
    ``eta`` is a monotonically increasing normalized hub-to-tip coordinate.
    Surface names intentionally remain neutral because source datasets do not
    always document a pressure/suction mapping consistently.
    """

    eta: float
    x: FloatArray
    radius: FloatArray
    theta_1: FloatArray
    theta_2: FloatArray

    def __post_init__(self) -> None:
        arrays = tuple(_float_array(v) for v in (self.x, self.radius, self.theta_1, self.theta_2))
        lengths = {len(v) for v in arrays}
        if len(lengths) != 1 or next(iter(lengths)) < 3:
            raise ValueError("a section requires equally-sized arrays with at least three points")
        if not 0.0 <= float(self.eta) <= 1.0:
            raise ValueError("section eta must lie in [0, 1]")
        if np.any(arrays[1] <= 0.0):
            raise ValueError("section radii must be positive")
        meridional_step = np.hypot(np.diff(arrays[0]), np.diff(arrays[1]))
        if np.any(meridional_step <= np.finfo(float).eps):
            raise ValueError("consecutive meridional section points must be distinct")
        for name, array in zip(("x", "radius", "theta_1", "theta_2"), arrays, strict=True):
            object.__setattr__(self, name, array)

    @property
    def n_points(self) -> int:
        return int(self.x.size)

    def meridional_coordinate(self) -> FloatArray:
        step = np.hypot(np.diff(self.x), np.diff(self.radius))
        coordinate = np.concatenate(([0.0], np.cumsum(step)))
        return coordinate / coordinate[-1]

    def resample(self, target_u: FloatArray) -> "CylindricalSection":
        target = _float_array(target_u)
        if target[0] < 0.0 or target[-1] > 1.0 or np.any(np.diff(target) <= 0.0):
            raise ValueError("target_u must be strictly increasing within [0, 1]")
        source = self.meridional_coordinate()
        return CylindricalSection(
            eta=self.eta,
            x=np.interp(target, source, self.x),
            radius=np.interp(target, source, self.radius),
            theta_1=np.interp(target, source, np.unwrap(self.theta_1)),
            theta_2=np.interp(target, source, np.unwrap(self.theta_2)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "eta": float(self.eta),
            "x_m": self.x.tolist(),
            "radius_m": self.radius.tolist(),
            "theta_1_rad": self.theta_1.tolist(),
            "theta_2_rad": self.theta_2.tolist(),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CylindricalSection":
        return cls(
            eta=float(value["eta"]),
            x=value["x_m"],
            radius=value["radius_m"],
            theta_1=value["theta_1_rad"],
            theta_2=value["theta_2_rad"],
        )


@dataclass(frozen=True)
class BladeBaseline:
    """A traceable baseline blade made of ordered cylindrical sections."""

    name: str
    blade_count: int
    sections: tuple[CylindricalSection, ...]
    description: str = ""
    provenance: Mapping[str, Any] = field(default_factory=dict)
    hub: FloatArray | None = None
    shroud: FloatArray | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("baseline name must not be empty")
        if self.blade_count < 1:
            raise ValueError("blade_count must be positive")
        sections = tuple(self.sections)
        if len(sections) < 2:
            raise ValueError("a baseline requires at least two spanwise sections")
        etas = np.asarray([section.eta for section in sections])
        if np.any(np.diff(etas) <= 0.0) or not np.isclose(etas[0], 0.0) or not np.isclose(etas[-1], 1.0):
            raise ValueError("section eta values must increase strictly from 0 to 1")
        object.__setattr__(self, "sections", sections)
        for name in ("hub", "shroud"):
            value = getattr(self, name)
            if value is not None:
                array = _float_array(value, ndim=2)
                if array.shape[1] != 2 or len(array) < 2:
                    raise ValueError(f"{name} must have shape (n, 2) with columns x and radius")
                object.__setattr__(self, name, array)

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "schema_version": "1.0",
            "coordinate_system": "cylindrical-axial-radial-angular",
            "units": {"linear": "m", "angular": "rad"},
            "name": self.name,
            "description": self.description,
            "blade_count": int(self.blade_count),
            "provenance": dict(self.provenance),
            "sections": [section.to_dict() for section in self.sections],
        }
        if self.hub is not None:
            value["hub_x_radius_m"] = self.hub.tolist()
        if self.shroud is not None:
            value["shroud_x_radius_m"] = self.shroud.tolist()
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "BladeBaseline":
        units = value.get("units", {})
        if units.get("linear", "m") != "m" or units.get("angular", "rad") != "rad":
            raise ValueError("baseline JSON must use SI units: metres and radians")
        if value.get("coordinate_system", "cylindrical-axial-radial-angular") != "cylindrical-axial-radial-angular":
            raise ValueError("unsupported coordinate system")
        return cls(
            name=str(value["name"]),
            description=str(value.get("description", "")),
            blade_count=int(value["blade_count"]),
            provenance=dict(value.get("provenance", {})),
            sections=tuple(CylindricalSection.from_dict(v) for v in value["sections"]),
            hub=value.get("hub_x_radius_m"),
            shroud=value.get("shroud_x_radius_m"),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "BladeBaseline":
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def write_json(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def digest(self) -> str:
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class BladeGeometry:
    """Paired structured blade surfaces after interpolation and morphing."""

    eta: FloatArray
    u: FloatArray
    surface_1: FloatArray
    surface_2: FloatArray

    def __post_init__(self) -> None:
        eta = _float_array(self.eta)
        u = _float_array(self.u)
        s1 = _float_array(self.surface_1, ndim=3)
        s2 = _float_array(self.surface_2, ndim=3)
        expected = (eta.size, u.size, 3)
        if s1.shape != expected or s2.shape != expected:
            raise ValueError(f"surface arrays must have shape {expected}")
        if np.any(np.diff(eta) <= 0.0) or np.any(np.diff(u) <= 0.0):
            raise ValueError("eta and u must increase strictly")
        object.__setattr__(self, "eta", eta)
        object.__setattr__(self, "u", u)
        object.__setattr__(self, "surface_1", s1)
        object.__setattr__(self, "surface_2", s2)

    @property
    def shape(self) -> tuple[int, int]:
        return self.eta.size, self.u.size


PATCH_IDS: dict[str, int] = {
    "root_clamp": 101,
    "surface_1": 102,
    "surface_2": 103,
    "tip": 104,
    "leading_edge": 105,
    "trailing_edge": 106,
}


@dataclass(frozen=True)
class VolumeMesh:
    """Tetrahedral solid mesh and its consistently-oriented boundary faces."""

    points: FloatArray
    tetrahedra: IntArray
    boundary_triangles: IntArray
    boundary_ids: IntArray
    patch_names: Mapping[int, str] = field(
        default_factory=lambda: {identifier: name for name, identifier in PATCH_IDS.items()}
    )

    def __post_init__(self) -> None:
        points = _float_array(self.points, ndim=2)
        tetrahedra = np.asarray(self.tetrahedra, dtype=np.int64)
        triangles = np.asarray(self.boundary_triangles, dtype=np.int64)
        identifiers = np.asarray(self.boundary_ids, dtype=np.int64)
        if points.shape[1] != 3:
            raise ValueError("mesh points must have shape (n, 3)")
        if tetrahedra.ndim != 2 or tetrahedra.shape[1] != 4:
            raise ValueError("tetrahedra must have shape (n, 4)")
        if triangles.ndim != 2 or triangles.shape[1] != 3:
            raise ValueError("boundary triangles must have shape (n, 3)")
        if identifiers.shape != (len(triangles),):
            raise ValueError("one boundary id is required per triangle")
        if tetrahedra.size and (tetrahedra.min() < 0 or tetrahedra.max() >= len(points)):
            raise ValueError("tetrahedron index out of range")
        if triangles.size and (triangles.min() < 0 or triangles.max() >= len(points)):
            raise ValueError("boundary triangle index out of range")
        known = set(self.patch_names)
        if not set(np.unique(identifiers)).issubset(known):
            raise ValueError("boundary_ids contain an unknown patch id")
        object.__setattr__(self, "points", np.ascontiguousarray(points))
        object.__setattr__(self, "tetrahedra", np.ascontiguousarray(tetrahedra))
        object.__setattr__(self, "boundary_triangles", np.ascontiguousarray(triangles))
        object.__setattr__(self, "boundary_ids", np.ascontiguousarray(identifiers))
