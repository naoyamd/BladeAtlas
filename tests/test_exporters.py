import json
import struct

from turbinebladegen.baselines import load_baseline
from turbinebladegen.exporters import export_case
from turbinebladegen.mesh import build_volume_mesh
from turbinebladegen.parameterization import generate_geometry


def test_exported_stl_and_solver_files_have_expected_counts(tmp_path) -> None:
    baseline = load_baseline("analytic_demo")
    geometry = generate_geometry(baseline, {}, n_span=5, n_chord=9)
    mesh = build_volume_mesh(geometry, n_thickness=2)
    export_case(tmp_path, geometry, mesh, ("stl", "vtu", "msh", "inp", "bdf", "csv", "obj"))
    with (tmp_path / "blade.stl").open("rb") as handle:
        handle.seek(80)
        triangle_count = struct.unpack("<I", handle.read(4))[0]
    assert triangle_count == len(mesh.boundary_triangles)
    msh = (tmp_path / "structure.msh").read_text(encoding="ascii")
    assert '3 1 "blade_solid"' in msh
    assert '2 101 "root_clamp"' in msh
    inp = (tmp_path / "structure.inp").read_text(encoding="ascii")
    assert "*ELEMENT, TYPE=C3D4, ELSET=BLADE_SOLID" in inp
    assert "*NSET, NSET=ROOT_CLAMP" in inp
    assert "*SURFACE, TYPE=ELEMENT, NAME=FACE_ROOT_CLAMP" in inp
    assert "*SURFACE, TYPE=ELEMENT, NAME=FACE_SURFACE_1" in inp
    assert inp.count("*SURFACE, TYPE=ELEMENT, NAME=FACE_") == len(mesh.patch_names)
    bdf = (tmp_path / "structure.bdf").read_text(encoding="ascii")
    assert bdf.count("GRID,") == len(mesh.points)
    assert bdf.count("CTETRA,") == len(mesh.tetrahedra)
    assert "$ TBG_NODE_SET 101 ROOT_CLAMP" in bdf
    assert "MAT1,1,1.0,,0.3,0.0" in bdf
    assert bdf.endswith("ENDDATA\n")
    transfer = json.loads((tmp_path / "solver_transfer.json").read_text(encoding="utf-8"))
    assert transfer["solver_profiles"]["ansys_mechanical"]["preferred_file"] == "structure.inp"
    assert transfer["solver_profiles"]["cfd_meshing"]["fluid_volume_generated"] is False
    root = next(item for item in transfer["boundaries"] if item["boundary_id"] == 101)
    assert root["abaqus_face_surface"] == "FACE_ROOT_CLAMP"
    assert root["abaqus_face_element_sets"]
    assert all(
        item["pressure_label"].startswith("P")
        for item in root["abaqus_face_element_sets"]
    )
    assert root["nastran_set1_id"] == 101
    assert (tmp_path / "structure_volume.vtu").is_file()
    assert (tmp_path / "structure_boundary.vtu").is_file()
