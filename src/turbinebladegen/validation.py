"""Geometry and solver-readiness quality gates."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from .mesh import signed_tetra_volumes, surface_topology, tetra_quality, triangle_areas
from .models import BladeGeometry, VolumeMesh


@dataclass
class QualityReport:
    passed: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    validation_version: str = "1.0"

    def fail(self, message: str) -> None:
        self.passed = False
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _orientation(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    first = b - a
    second = c - a
    return float(first[0] * second[1] - first[1] * second[0])


def _segments_intersect(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray) -> bool:
    scale = max(np.linalg.norm(b - a), np.linalg.norm(d - c), 1.0)
    tolerance = np.finfo(float).eps * scale * 64.0
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    return o1 * o2 < -tolerance and o3 * o4 < -tolerance


def _point_in_polygon(point: np.ndarray, polygon: np.ndarray) -> bool:
    inside = False
    x, y = float(point[0]), float(point[1])
    previous = polygon[-1]
    for current in polygon:
        x1, y1 = float(previous[0]), float(previous[1])
        x2, y2 = float(current[0]), float(current[1])
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _section_polygon(geometry: BladeGeometry, span_index: int, angular_shift: float = 0.0) -> np.ndarray:
    sides: list[np.ndarray] = []
    for surface in (geometry.surface_1, geometry.surface_2):
        xyz = surface[span_index]
        radius = np.hypot(xyz[:, 1], xyz[:, 2])
        theta = np.unwrap(np.arctan2(xyz[:, 2], xyz[:, 1])) + angular_shift
        sides.append(np.column_stack((xyz[:, 0], radius * theta)))
    return np.vstack((sides[0], sides[1][::-1]))


def _section_self_intersections(geometry: BladeGeometry) -> int:
    """Count non-adjacent contour intersections in axial/tangential projection."""

    count = 0

    for span_index in range(geometry.shape[0]):
        polygon = _section_polygon(geometry, span_index)
        n_segments = len(polygon)
        for first in range(n_segments):
            a, b = polygon[first], polygon[(first + 1) % n_segments]
            for second in range(first + 2, n_segments):
                if first == 0 and second == n_segments - 1:
                    continue
                c, d = polygon[second], polygon[(second + 1) % n_segments]
                if _segments_intersect(a, b, c, d):
                    count += 1
    return count


def _periodic_section_intersections(geometry: BladeGeometry, pitch: float) -> int:
    count = 0
    for span_index in range(geometry.shape[0]):
        original = _section_polygon(geometry, span_index)
        neighbour = _section_polygon(geometry, span_index, angular_shift=pitch)
        for index in range(len(original)):
            a, b = original[index], original[(index + 1) % len(original)]
            for other_index in range(len(neighbour)):
                c = neighbour[other_index]
                d = neighbour[(other_index + 1) % len(neighbour)]
                if _segments_intersect(a, b, c, d):
                    count += 1
        if _point_in_polygon(original[0], neighbour) or _point_in_polygon(neighbour[0], original):
            count += 1
    return count


def _surface_signed_volume(mesh: VolumeMesh) -> float:
    triangles = mesh.points[mesh.boundary_triangles]
    return float(
        np.einsum(
            "ij,ij->i",
            triangles[:, 0],
            np.cross(triangles[:, 1], triangles[:, 2]),
        ).sum()
        / 6.0
    )


def validate_case(
    geometry: BladeGeometry,
    mesh: VolumeMesh,
    *,
    blade_count: int,
    min_thickness_m: float = 1.0e-6,
    min_tetra_quality: float = 1.0e-8,
) -> QualityReport:
    """Run hard topology/Jacobian checks plus conservative readiness warnings."""

    report = QualityReport()
    arrays = (geometry.surface_1, geometry.surface_2, mesh.points)
    if not all(np.all(np.isfinite(array)) for array in arrays):
        report.fail("geometry contains NaN or infinite coordinates")
        return report

    thickness = np.linalg.norm(geometry.surface_1 - geometry.surface_2, axis=2)
    report.metrics.update(
        {
            "min_thickness_m": float(thickness.min()),
            "mean_thickness_m": float(thickness.mean()),
            "max_thickness_m": float(thickness.max()),
        }
    )
    if thickness.min() <= min_thickness_m:
        report.fail(
            f"minimum paired-surface thickness {thickness.min():.6e} m is not above "
            f"the threshold {min_thickness_m:.6e} m"
        )

    intersections = _section_self_intersections(geometry)
    report.metrics["section_self_intersections"] = intersections
    if intersections:
        report.fail(f"detected {intersections} projected section self-intersections")

    volumes = signed_tetra_volumes(mesh.points, mesh.tetrahedra)
    quality = tetra_quality(mesh.points, mesh.tetrahedra)
    positive = volumes[volumes > 0.0]
    report.metrics.update(
        {
            "node_count": int(len(mesh.points)),
            "tetra_count": int(len(mesh.tetrahedra)),
            "boundary_triangle_count": int(len(mesh.boundary_triangles)),
            "min_tetra_volume_m3": float(volumes.min()) if len(volumes) else 0.0,
            "total_tetra_volume_m3": float(volumes.sum()),
            "min_tetra_quality": float(quality.min()) if len(quality) else 0.0,
            "mean_tetra_quality": float(quality.mean()) if len(quality) else 0.0,
            "p01_tetra_quality": float(np.quantile(quality, 0.01)) if len(quality) else 0.0,
        }
    )
    volume_tolerance = max(float(positive.sum()) * 1.0e-14, np.finfo(float).tiny)
    invalid_tetra = int(np.count_nonzero(volumes <= volume_tolerance))
    report.metrics["nonpositive_or_degenerate_tetrahedra"] = invalid_tetra
    if invalid_tetra:
        report.fail(f"mesh contains {invalid_tetra} inverted or degenerate tetrahedra")
    if not len(quality) or quality.min() <= min_tetra_quality:
        report.fail("mesh contains tetrahedra below the configured quality floor")
    elif np.quantile(quality, 0.01) < 0.01:
        report.warn("the lowest 1% of tetrahedra are slender; run a mesh-convergence study")

    areas = triangle_areas(mesh.points, mesh.boundary_triangles)
    area_tolerance = max(float(areas.max(initial=0.0)) * 1.0e-14, np.finfo(float).tiny)
    degenerate_triangles = int(np.count_nonzero(areas <= area_tolerance))
    report.metrics.update(
        {
            "min_boundary_triangle_area_m2": float(areas.min()) if len(areas) else 0.0,
            "degenerate_boundary_triangles": degenerate_triangles,
        }
    )
    if degenerate_triangles:
        report.fail(f"surface contains {degenerate_triangles} degenerate triangles")

    topology = surface_topology(mesh)
    report.metrics.update(topology)
    if topology["open_edges"]:
        report.fail(f"surface has {topology['open_edges']} open edges")
    if topology["nonmanifold_edges"]:
        report.fail(f"surface has {topology['nonmanifold_edges']} non-manifold edges")
    if topology["connected_components"] != 1:
        report.fail("surface is not a single connected component")
    if topology["euler_characteristic"] != 2:
        report.fail("closed, hole-free blade surface does not have Euler characteristic 2")

    surface_volume = _surface_signed_volume(mesh)
    tetra_volume = float(volumes.sum())
    relative_volume_error = abs(surface_volume - tetra_volume) / max(abs(tetra_volume), 1.0e-300)
    report.metrics["surface_signed_volume_m3"] = surface_volume
    report.metrics["surface_tetra_volume_relative_error"] = relative_volume_error
    if surface_volume <= 0.0:
        report.fail("boundary winding does not enclose a positive signed volume")
    if relative_volume_error > 1.0e-9:
        report.fail("surface and tetrahedral volume disagree")

    for identifier, name in mesh.patch_names.items():
        count = int(np.count_nonzero(mesh.boundary_ids == identifier))
        report.metrics[f"patch_{name}_triangles"] = count
        if count == 0:
            report.fail(f"required boundary patch {name!r} is empty")

    pitch = 2.0 * np.pi / blade_count
    angular_extent = 0.0
    for surface in (geometry.surface_1, geometry.surface_2):
        angle = np.unwrap(np.arctan2(surface[..., 2], surface[..., 1]), axis=1)
        angular_extent = max(angular_extent, float(np.max(angle.max(axis=1) - angle.min(axis=1))))
    report.metrics["max_section_angular_extent_rad"] = angular_extent
    report.metrics["blade_pitch_rad"] = pitch
    periodic_intersections = _periodic_section_intersections(geometry, pitch)
    report.metrics["periodic_section_intersections"] = periodic_intersections
    if periodic_intersections:
        report.fail(
            f"detected {periodic_intersections} projected intersections with the adjacent periodic blade"
        )

    report.warn(
        "global triangle-triangle self-intersection is not yet an exact hard gate; "
        "use a downstream CAD/mesher check for safety-critical geometry"
    )
    report.warn(
        "the built-in solid mesh is a hub-cut idealization without platform, fillet, disk, "
        "material, prestress, or cold-to-hot correction"
    )
    report.warn(
        "CFD RANS requires a separate periodic fluid-domain mesh with prism layers and a y+ study"
    )
    return report
