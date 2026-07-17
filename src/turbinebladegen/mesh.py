"""Deterministic structured-through-thickness tetrahedral meshing."""

from __future__ import annotations

from collections import defaultdict, deque
from itertools import combinations

import numpy as np

from .models import BladeGeometry, FloatArray, PATCH_IDS, VolumeMesh


def signed_tetra_volumes(points: FloatArray, tetrahedra: np.ndarray) -> FloatArray:
    values = points[tetrahedra]
    return np.einsum(
        "ij,ij->i",
        values[:, 1] - values[:, 0],
        np.cross(values[:, 2] - values[:, 0], values[:, 3] - values[:, 0]),
    ) / 6.0


def triangle_areas(points: FloatArray, triangles: np.ndarray) -> FloatArray:
    values = points[triangles]
    return 0.5 * np.linalg.norm(
        np.cross(values[:, 1] - values[:, 0], values[:, 2] - values[:, 0]), axis=1
    )


def tetra_quality(points: FloatArray, tetrahedra: np.ndarray) -> FloatArray:
    """Return an equilateral-normalized volume/longest-edge quality in [0, 1]."""

    values = points[tetrahedra]
    volumes = np.abs(signed_tetra_volumes(points, tetrahedra))
    edge_pairs = tuple(combinations(range(4), 2))
    longest = np.zeros(len(tetrahedra), dtype=np.float64)
    for first, second in edge_pairs:
        longest = np.maximum(longest, np.linalg.norm(values[:, first] - values[:, second], axis=1))
    with np.errstate(divide="ignore", invalid="ignore"):
        quality = 6.0 * np.sqrt(2.0) * volumes / longest**3
    return np.nan_to_num(quality, nan=0.0, posinf=0.0, neginf=0.0)


def _orient_tetrahedra(points: FloatArray, tetrahedra: np.ndarray) -> np.ndarray:
    result = np.asarray(tetrahedra, dtype=np.int64).copy()
    negative = signed_tetra_volumes(points, result) < 0.0
    if np.any(negative):
        saved = result[negative, 0].copy()
        result[negative, 0] = result[negative, 1]
        result[negative, 1] = saved
    return result


def _grid_indices(n_span: int, n_chord: int, n_layers: int) -> np.ndarray:
    return np.arange(n_span * n_chord * n_layers, dtype=np.int64).reshape(
        n_span, n_chord, n_layers
    )


def _boundary_from_tetrahedra(
    points: FloatArray,
    tetrahedra: np.ndarray,
    inverse_indices: np.ndarray,
    n_span: int,
    n_chord: int,
    n_layers: int,
) -> tuple[np.ndarray, np.ndarray]:
    # Candidate faces are oriented away from their owner tetrahedron and then
    # cancelled by unordered key.  What remains is the watertight outer shell.
    faces: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}
    for tetrahedron in tetrahedra:
        tetra_centroid = points[tetrahedron].mean(axis=0)
        for local_face in ((0, 1, 2), (0, 3, 1), (0, 2, 3), (1, 3, 2)):
            face = [int(tetrahedron[index]) for index in local_face]
            face_points = points[face]
            normal = np.cross(face_points[1] - face_points[0], face_points[2] - face_points[0])
            if np.dot(normal, face_points.mean(axis=0) - tetra_centroid) < 0.0:
                face[1], face[2] = face[2], face[1]
            key = tuple(sorted(face))
            if key in faces:
                faces[key] = None
            else:
                faces[key] = tuple(face)
    boundary = [face for face in faces.values() if face is not None]
    triangles = np.asarray(boundary, dtype=np.int64)
    identifiers = np.empty(len(triangles), dtype=np.int64)
    for index, face in enumerate(triangles):
        logical = inverse_indices[face]
        if np.all(logical[:, 0] == 0):
            identifiers[index] = PATCH_IDS["root_clamp"]
        elif np.all(logical[:, 0] == n_span - 1):
            identifiers[index] = PATCH_IDS["tip"]
        elif np.all(logical[:, 1] == 0):
            identifiers[index] = PATCH_IDS["leading_edge"]
        elif np.all(logical[:, 1] == n_chord - 1):
            identifiers[index] = PATCH_IDS["trailing_edge"]
        elif np.all(logical[:, 2] == 0):
            identifiers[index] = PATCH_IDS["surface_2"]
        elif np.all(logical[:, 2] == n_layers - 1):
            identifiers[index] = PATCH_IDS["surface_1"]
        else:  # pragma: no cover - this indicates a topology implementation defect.
            raise RuntimeError(f"could not classify boundary face {face.tolist()}")
    return triangles, identifiers


def build_volume_mesh(geometry: BladeGeometry, *, n_thickness: int = 4) -> VolumeMesh:
    """Fill paired surfaces with a conforming six-tet-per-logical-cell mesh.

    ``n_thickness`` is the number of cells through thickness, not the number of
    nodes.  The mesh is intentionally simple and deterministic; it is suitable
    for dataset generation and coarse structural/modal studies.  A convergence
    study remains mandatory for publishable solver results.
    """

    if n_thickness < 1:
        raise ValueError("n_thickness must be at least one")
    n_span, n_chord = geometry.shape
    n_layers = n_thickness + 1
    fraction = np.linspace(0.0, 1.0, n_layers)
    points_grid = (
        (1.0 - fraction[None, None, :, None]) * geometry.surface_2[:, :, None, :]
        + fraction[None, None, :, None] * geometry.surface_1[:, :, None, :]
    )
    points = np.ascontiguousarray(points_grid.reshape(-1, 3))
    grid = _grid_indices(n_span, n_chord, n_layers)
    inverse = np.empty((len(points), 3), dtype=np.int64)
    for i in range(n_span):
        for j in range(n_chord):
            for k in range(n_layers):
                inverse[grid[i, j, k]] = (i, j, k)

    tetrahedra: list[tuple[int, int, int, int]] = []
    for i in range(n_span - 1):
        for j in range(n_chord - 1):
            for k in range(n_layers - 1):
                a = int(grid[i, j, k])
                b = int(grid[i + 1, j, k])
                c = int(grid[i, j + 1, k])
                d = int(grid[i + 1, j + 1, k])
                e = int(grid[i, j, k + 1])
                f = int(grid[i + 1, j, k + 1])
                g = int(grid[i, j + 1, k + 1])
                h = int(grid[i + 1, j + 1, k + 1])
                tetrahedra.extend(
                    (
                        (a, b, d, h),
                        (a, d, c, h),
                        (a, c, g, h),
                        (a, g, e, h),
                        (a, e, f, h),
                        (a, f, b, h),
                    )
                )
    tetra_array = _orient_tetrahedra(points, np.asarray(tetrahedra, dtype=np.int64))
    triangles, identifiers = _boundary_from_tetrahedra(
        points, tetra_array, inverse, n_span, n_chord, n_layers
    )
    return VolumeMesh(
        points=points,
        tetrahedra=tetra_array,
        boundary_triangles=triangles,
        boundary_ids=identifiers,
    )


def surface_topology(mesh: VolumeMesh) -> dict[str, int]:
    triangles = mesh.boundary_triangles
    edge_counts: dict[tuple[int, int], int] = defaultdict(int)
    adjacency: dict[int, set[int]] = defaultdict(set)
    for triangle in triangles:
        for first, second in ((0, 1), (1, 2), (2, 0)):
            edge = tuple(sorted((int(triangle[first]), int(triangle[second]))))
            edge_counts[edge] += 1
        for first, second in ((0, 1), (1, 2), (2, 0)):
            a, b = int(triangle[first]), int(triangle[second])
            adjacency[a].add(b)
            adjacency[b].add(a)
    vertices = set(int(v) for v in triangles.ravel())
    components = 0
    remaining = set(vertices)
    while remaining:
        components += 1
        start = remaining.pop()
        queue: deque[int] = deque([start])
        while queue:
            current = queue.popleft()
            for neighbor in adjacency[current]:
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    queue.append(neighbor)
    open_edges = sum(count == 1 for count in edge_counts.values())
    nonmanifold_edges = sum(count > 2 for count in edge_counts.values())
    euler = len(vertices) - len(edge_counts) + len(triangles)
    return {
        "surface_vertices": len(vertices),
        "surface_edges": len(edge_counts),
        "surface_faces": len(triangles),
        "open_edges": open_edges,
        "nonmanifold_edges": nonmanifold_edges,
        "connected_components": components,
        "euler_characteristic": euler,
    }
