"""Dependency-light engineering mesh exporters."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import struct
from typing import Iterable

import numpy as np

from .models import BladeGeometry, VolumeMesh


def _triangle_normal(points: np.ndarray) -> np.ndarray:
    normal = np.cross(points[1] - points[0], points[2] - points[0])
    length = np.linalg.norm(normal)
    return normal / length if length else np.zeros(3)


def write_binary_stl(
    path: str | Path,
    mesh: VolumeMesh,
    *,
    boundary_id: int | None = None,
    title: str = "TurbineBladeGen SI metres",
) -> None:
    """Write the complete watertight shell or one named open patch."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    selected = (
        mesh.boundary_triangles
        if boundary_id is None
        else mesh.boundary_triangles[mesh.boundary_ids == boundary_id]
    )
    header = title.encode("ascii", errors="replace")[:80].ljust(80, b"\0")
    with target.open("wb") as handle:
        handle.write(header)
        handle.write(struct.pack("<I", len(selected)))
        for triangle in selected:
            points = mesh.points[triangle]
            normal = _triangle_normal(points)
            handle.write(struct.pack("<12fH", *normal, *points.ravel(), 0))


def write_obj(path: str | Path, mesh: VolumeMesh) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="ascii", newline="\n") as handle:
        handle.write("# TurbineBladeGen OBJ; coordinates are metres\n")
        for point in mesh.points:
            handle.write(f"v {point[0]:.17g} {point[1]:.17g} {point[2]:.17g}\n")
        for identifier, name in sorted(mesh.patch_names.items()):
            handle.write(f"g {name}\n")
            for triangle in mesh.boundary_triangles[mesh.boundary_ids == identifier]:
                one_based = triangle + 1
                handle.write(f"f {one_based[0]} {one_based[1]} {one_based[2]}\n")


def _write_vtu(
    path: str | Path,
    points: np.ndarray,
    cells: np.ndarray,
    vtk_type: int,
    cell_data_name: str,
    cell_data: np.ndarray,
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    offsets = np.arange(1, len(cells) + 1, dtype=np.int64) * cells.shape[1]
    connectivity = " ".join(str(int(v)) for v in cells.ravel())
    point_values = " ".join(f"{value:.17g}" for value in points.ravel())
    offset_values = " ".join(str(int(v)) for v in offsets)
    type_values = " ".join([str(vtk_type)] * len(cells))
    data_values = " ".join(str(int(v)) for v in cell_data)
    text = f"""<?xml version="1.0"?>
<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">
  <UnstructuredGrid>
    <Piece NumberOfPoints="{len(points)}" NumberOfCells="{len(cells)}">
      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">{point_values}</DataArray></Points>
      <Cells>
        <DataArray type="Int64" Name="connectivity" format="ascii">{connectivity}</DataArray>
        <DataArray type="Int64" Name="offsets" format="ascii">{offset_values}</DataArray>
        <DataArray type="UInt8" Name="types" format="ascii">{type_values}</DataArray>
      </Cells>
      <CellData Scalars="{cell_data_name}">
        <DataArray type="Int32" Name="{cell_data_name}" format="ascii">{data_values}</DataArray>
      </CellData>
    </Piece>
  </UnstructuredGrid>
</VTKFile>
"""
    target.write_text(text, encoding="ascii", newline="\n")


def write_vtu_pair(directory: str | Path, mesh: VolumeMesh) -> tuple[Path, Path]:
    target = Path(directory)
    volume_path = target / "structure_volume.vtu"
    boundary_path = target / "structure_boundary.vtu"
    _write_vtu(
        volume_path,
        mesh.points,
        mesh.tetrahedra,
        10,
        "region_id",
        np.ones(len(mesh.tetrahedra), dtype=np.int32),
    )
    _write_vtu(
        boundary_path,
        mesh.points,
        mesh.boundary_triangles,
        5,
        "boundary_id",
        mesh.boundary_ids.astype(np.int32),
    )
    return volume_path, boundary_path


def write_gmsh22(path: str | Path, mesh: VolumeMesh) -> None:
    """Write a widely-supported ASCII Gmsh MSH 2.2 solid with Physical tags."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    physical = [(3, 1, "blade_solid")] + [
        (2, identifier, name) for identifier, name in sorted(mesh.patch_names.items())
    ]
    element_count = len(mesh.boundary_triangles) + len(mesh.tetrahedra)
    with target.open("w", encoding="ascii", newline="\n") as handle:
        handle.write("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n")
        handle.write(f"$PhysicalNames\n{len(physical)}\n")
        for dimension, identifier, name in physical:
            handle.write(f'{dimension} {identifier} "{name}"\n')
        handle.write("$EndPhysicalNames\n")
        handle.write(f"$Nodes\n{len(mesh.points)}\n")
        for index, point in enumerate(mesh.points, start=1):
            handle.write(f"{index} {point[0]:.17g} {point[1]:.17g} {point[2]:.17g}\n")
        handle.write("$EndNodes\n")
        handle.write(f"$Elements\n{element_count}\n")
        element_id = 1
        for triangle, identifier in zip(mesh.boundary_triangles, mesh.boundary_ids, strict=True):
            nodes = triangle + 1
            handle.write(
                f"{element_id} 2 2 {int(identifier)} {int(identifier)} "
                f"{nodes[0]} {nodes[1]} {nodes[2]}\n"
            )
            element_id += 1
        for tetrahedron in mesh.tetrahedra:
            nodes = tetrahedron + 1
            handle.write(
                f"{element_id} 4 2 1 1 {nodes[0]} {nodes[1]} {nodes[2]} {nodes[3]}\n"
            )
            element_id += 1
        handle.write("$EndElements\n")


def _write_id_list(handle: object, values: Iterable[int], per_line: int = 16) -> None:
    sequence = list(values)
    for start in range(0, len(sequence), per_line):
        line = ", ".join(str(value) for value in sequence[start : start + per_line])
        handle.write(line + "\n")


_ABAQUS_TETRA_FACE_NODES: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),  # S1
    (0, 3, 1),  # S2
    (1, 3, 2),  # S3
    (2, 3, 0),  # S4
)


def _abaqus_boundary_face_groups(
    mesh: VolumeMesh,
) -> dict[int, dict[int, list[int]]]:
    """Map each boundary patch to Abaqus C3D4 element-face groups.

    Abaqus element surfaces refer to an element set plus a local face label
    (S1--S4).  Keeping this mapping in the exchange file lets ANSYS External
    Model import face-based Named Selections rather than only nodal sets.
    """

    face_owners: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
    for element_id, tetrahedron in enumerate(mesh.tetrahedra, start=1):
        for face_number, local_nodes in enumerate(_ABAQUS_TETRA_FACE_NODES, start=1):
            key = tuple(sorted(int(tetrahedron[index]) + 1 for index in local_nodes))
            face_owners.setdefault(key, []).append((element_id, face_number))

    grouped: dict[int, dict[int, list[int]]] = {
        identifier: {face_number: [] for face_number in range(1, 5)}
        for identifier in mesh.patch_names
    }
    for triangle, identifier in zip(
        mesh.boundary_triangles, mesh.boundary_ids, strict=True
    ):
        key = tuple(sorted(int(value) + 1 for value in triangle))
        owners = face_owners.get(key, [])
        if len(owners) != 1:
            raise ValueError(
                "each exported boundary triangle must have exactly one tetrahedron owner"
            )
        element_id, face_number = owners[0]
        grouped[int(identifier)][face_number].append(element_id)
    return grouped


def write_abaqus(path: str | Path, mesh: VolumeMesh) -> None:
    """Write a CalculiX/Abaqus mesh with nodal and element-face sets."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    face_groups = _abaqus_boundary_face_groups(mesh)
    with target.open("w", encoding="ascii", newline="\n") as handle:
        handle.write("** TurbineBladeGen mesh; SI coordinates in metres\n")
        handle.write("** No material, section, load, constraint, or analysis step is assigned\n")
        handle.write("*NODE\n")
        for index, point in enumerate(mesh.points, start=1):
            handle.write(f"{index}, {point[0]:.17g}, {point[1]:.17g}, {point[2]:.17g}\n")
        handle.write("*ELEMENT, TYPE=C3D4, ELSET=BLADE_SOLID\n")
        for index, tetrahedron in enumerate(mesh.tetrahedra, start=1):
            nodes = tetrahedron + 1
            handle.write(f"{index}, {nodes[0]}, {nodes[1]}, {nodes[2]}, {nodes[3]}\n")
        for identifier, name in sorted(mesh.patch_names.items()):
            nodes = np.unique(mesh.boundary_triangles[mesh.boundary_ids == identifier]) + 1
            handle.write(f"*NSET, NSET={name.upper()}\n")
            _write_id_list(handle, (int(value) for value in nodes))
        for identifier, name in sorted(mesh.patch_names.items()):
            surface_lines: list[tuple[str, int]] = []
            for face_number, element_ids in face_groups[identifier].items():
                if not element_ids:
                    continue
                element_set = f"FACE_{name.upper()}_S{face_number}"
                handle.write(f"*ELSET, ELSET={element_set}\n")
                _write_id_list(handle, element_ids)
                surface_lines.append((element_set, face_number))
            handle.write(f"*SURFACE, TYPE=ELEMENT, NAME=FACE_{name.upper()}\n")
            for element_set, face_number in surface_lines:
                handle.write(f"{element_set}, S{face_number}\n")
        handle.write("** Example fixed-root condition (uncomment in an analysis input):\n")
        handle.write("** *BOUNDARY\n** ROOT_CLAMP, 1, 3, 0.0\n")


def _write_nastran_set1(handle: object, set_id: int, values: Iterable[int]) -> None:
    """Write a free-field SET1 card using portable continuation lines."""

    sequence = [int(value) for value in values]
    if not sequence:
        return
    first, remaining = sequence[:7], sequence[7:]
    handle.write(f"SET1,{set_id}," + ",".join(str(value) for value in first) + "\n")
    for start in range(0, len(remaining), 8):
        handle.write("+," + ",".join(str(value) for value in remaining[start : start + 8]) + "\n")


def write_nastran_bdf(path: str | Path, mesh: VolumeMesh) -> None:
    """Write a solver-neutral Nastran bulk mesh with linear CTETRA cells.

    A deliberately unusable zero-density placeholder material keeps the bulk
    deck self-contained for import.  Real analyses must replace material 1;
    that requirement is also recorded in ``solver_transfer.json``.
    """

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="ascii", newline="\n") as handle:
        handle.write("$ TurbineBladeGen structural mesh; SI coordinates in metres\n")
        handle.write("$ MAT1 1 is an import placeholder and MUST be replaced before analysis\n")
        handle.write("ID TBG,IMPORT\n")
        handle.write("SOL 101\n")
        handle.write("CEND\n")
        handle.write("TITLE = TURBINEBLADEGEN IMPORT MESH\n")
        handle.write("ECHO = NONE\n")
        handle.write("BEGIN BULK\n")
        handle.write("MAT1,1,1.0,,0.3,0.0\n")
        handle.write("PSOLID,1,1\n")
        for index, point in enumerate(mesh.points, start=1):
            handle.write(
                f"GRID,{index},,{point[0]:.16e},{point[1]:.16e},{point[2]:.16e}\n"
            )
        for index, tetrahedron in enumerate(mesh.tetrahedra, start=1):
            nodes = tetrahedron + 1
            handle.write(f"CTETRA,{index},1,{nodes[0]},{nodes[1]},{nodes[2]},{nodes[3]}\n")
        for identifier, name in sorted(mesh.patch_names.items()):
            nodes = np.unique(mesh.boundary_triangles[mesh.boundary_ids == identifier]) + 1
            handle.write(f"$ TBG_NODE_SET {identifier} {name.upper()}\n")
            _write_nastran_set1(handle, identifier, (int(value) for value in nodes))
        handle.write("ENDDATA\n")


def write_solver_transfer_manifest(
    path: str | Path,
    mesh: VolumeMesh,
    formats: Iterable[str],
) -> None:
    """Describe units, topology, boundary mappings, and safe solver routes."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    requested = set(formats)
    face_groups = _abaqus_boundary_face_groups(mesh) if "inp" in requested else {}
    files: dict[str, dict[str, object]] = {}
    if "inp" in requested:
        files["abaqus_inp"] = {
            "path": "structure.inp",
            "cell_type": "C3D4",
            "uses": ["ANSYS Workbench External Model", "Abaqus", "CalculiX"],
            "node_sets": True,
            "element_face_surfaces": True,
        }
    if "bdf" in requested:
        files["nastran_bdf"] = {
            "path": "structure.bdf",
            "cell_type": "CTETRA4",
            "uses": ["ANSYS Workbench External Model", "Nastran-compatible solvers"],
            "node_sets": "SET1 cards keyed by boundary_id",
            "placeholder_material_must_be_replaced": True,
        }
    if "msh" in requested:
        files["gmsh_msh22"] = {
            "path": "structure.msh",
            "cell_type": "tetra4",
            "uses": ["Gmsh-compatible preprocessors and solvers"],
            "physical_groups": True,
        }
    if "vtu" in requested:
        files["vtk_xml"] = {
            "paths": ["structure_volume.vtu", "structure_boundary.vtu"],
            "uses": ["ParaView", "VTK-compatible tools"],
        }
    if "stl" in requested:
        files["stl"] = {
            "path": "blade.stl",
            "patch_directory": "patches",
            "uses": ["CFD/CAD meshing surface input"],
            "warning": "STL has no unit metadata; coordinates are metres",
        }
    if "obj" in requested:
        files["obj"] = {"path": "blade.obj", "uses": ["surface inspection and interchange"]}
    if "npz" in requested:
        files["numpy_npz"] = {"path": "geometry.npz", "uses": ["lossless Python reconstruction"]}
    if "csv" in requested:
        files["section_csv"] = {"path": "sections.csv", "uses": ["tabular geometry exchange"]}

    boundaries = []
    for identifier, name in sorted(mesh.patch_names.items()):
        item: dict[str, object] = {
            "boundary_id": identifier,
            "canonical_name": name,
            "triangle_count": int(np.count_nonzero(mesh.boundary_ids == identifier)),
        }
        if "inp" in requested:
            item.update(
                {
                    "abaqus_node_set": name.upper(),
                    "abaqus_face_surface": f"FACE_{name.upper()}",
                    "abaqus_face_element_sets": [
                        {
                            "element_set": f"FACE_{name.upper()}_S{face_number}",
                            "face_label": f"S{face_number}",
                            "pressure_label": f"P{face_number}",
                            "element_count": len(element_ids),
                        }
                        for face_number, element_ids in sorted(
                            face_groups[identifier].items()
                        )
                        if element_ids
                    ],
                }
            )
        if "bdf" in requested:
            item["nastran_set1_id"] = identifier
        if "stl" in requested:
            item["stl_patch"] = f"patches/{name}.stl"
        boundaries.append(item)

    preferred = "structure.inp" if "inp" in requested else (
        "structure.bdf" if "bdf" in requested else None
    )
    manifest = {
        "schema_version": "1.0",
        "coordinate_system": {
            "linear_unit": "m",
            "axes": ["axial_x", "radial_y_at_theta_0", "circumferential_z"],
        },
        "mesh": {
            "role": "blade structural solid",
            "point_count": len(mesh.points),
            "cell_type": "linear_tetrahedron",
            "cell_count": len(mesh.tetrahedra),
            "boundary_triangle_count": len(mesh.boundary_triangles),
            "volume_region": {"id": 1, "name": "blade_solid"},
        },
        "boundaries": boundaries,
        "files": files,
        "solver_profiles": {
            "ansys_mechanical": {
                "preferred_file": preferred,
                "import_route": "Workbench External Model",
                "select_consistent_unit_system": "m-kg-s",
                "process_nodal_components": True,
                "process_face_components": True,
                "mesh_is_pre_generated": True,
                "replace_or_assign_material_before_solve": True,
                "cdb_generated": False,
                "cdb_reason": "External Model accepts only MAPDL-written blocked CDB; use INP/BDF directly",
            },
            "cfd_meshing": {
                "input_role": "blade wall surface only",
                "preferred_surface": "blade.stl" if "stl" in requested else None,
                "fluid_volume_generated": False,
                "required_downstream_work": [
                    "construct annulus or periodic sector fluid domain",
                    "subtract blade solid",
                    "name inlet/outlet/periodic/hub/shroud/blade-wall boundaries",
                    "generate boundary-layer and volume mesh",
                ],
            },
        },
    }
    target.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def write_geometry_csv(path: str | Path, geometry: BladeGeometry) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("span_index", "eta", "chord_index", "u", "surface", "x_m", "y_m", "z_m"))
        for span_index, eta in enumerate(geometry.eta):
            for chord_index, u in enumerate(geometry.u):
                for name, surface in (("surface_1", geometry.surface_1), ("surface_2", geometry.surface_2)):
                    point = surface[span_index, chord_index]
                    writer.writerow(
                        (
                            span_index,
                            f"{eta:.17g}",
                            chord_index,
                            f"{u:.17g}",
                            name,
                            f"{point[0]:.17g}",
                            f"{point[1]:.17g}",
                            f"{point[2]:.17g}",
                        )
                    )


def write_npz(path: str | Path, geometry: BladeGeometry, mesh: VolumeMesh) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        target,
        eta=geometry.eta,
        u=geometry.u,
        surface_1=geometry.surface_1,
        surface_2=geometry.surface_2,
        points=mesh.points,
        tetrahedra=mesh.tetrahedra,
        boundary_triangles=mesh.boundary_triangles,
        boundary_ids=mesh.boundary_ids,
    )


def export_case(
    directory: str | Path,
    geometry: BladeGeometry,
    mesh: VolumeMesh,
    formats: Iterable[str],
) -> list[Path]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    requested = set(formats)
    if "npz" in requested:
        path = target / "geometry.npz"
        write_npz(path, geometry, mesh)
        written.append(path)
    if "stl" in requested:
        path = target / "blade.stl"
        write_binary_stl(path, mesh)
        written.append(path)
        patch_dir = target / "patches"
        for identifier, name in sorted(mesh.patch_names.items()):
            patch_path = patch_dir / f"{name}.stl"
            write_binary_stl(patch_path, mesh, boundary_id=identifier, title=f"{name}; SI metres")
            written.append(patch_path)
    if "obj" in requested:
        path = target / "blade.obj"
        write_obj(path, mesh)
        written.append(path)
    if "vtu" in requested:
        written.extend(write_vtu_pair(target, mesh))
    if "msh" in requested:
        path = target / "structure.msh"
        write_gmsh22(path, mesh)
        written.append(path)
    if "inp" in requested:
        path = target / "structure.inp"
        write_abaqus(path, mesh)
        written.append(path)
    if "bdf" in requested:
        path = target / "structure.bdf"
        write_nastran_bdf(path, mesh)
        written.append(path)
    if "csv" in requested:
        path = target / "sections.csv"
        write_geometry_csv(path, geometry)
        written.append(path)
    transfer_path = target / "solver_transfer.json"
    write_solver_transfer_manifest(transfer_path, mesh, requested)
    written.append(transfer_path)
    return written
