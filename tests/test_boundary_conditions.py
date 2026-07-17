import json

import pytest

from turbinebladegen.analysis import (
    load_analysis_plan,
    load_analysis_spec,
    prepare_analysis_plan,
)
from turbinebladegen.config import DEFAULT_PARAMETER_SPECS, StudyConfig
from turbinebladegen.study import generate_campaign


def _write_boundary_config(path) -> None:
    path.write_text(
        '''[analysis]
name = "reviewed-static"
solver = "ansys-mechanical"
analysis_type = "static_structural"
mesh_level = "generated-test"
input_file = "geometry/structure.inp"

[[boundary_conditions]]
name = "clamped_root"
kind = "fixed_support"
target = "root_clamp"

[[boundary_conditions]]
name = "tip_axial_stop"
kind = "displacement"
target = "tip"
unit = "mm"
coordinate_system = "global"
components = { x = 0.0 }

[[boundary_conditions]]
name = "surface_pressure"
kind = "pressure"
target = "surface_1"
value = 120.0
unit = "kPa"
normal_direction = "inward"

[execution]
command = []

[[outputs]]
name = "maximum_von_mises_stress"
unit = "Pa"
''',
        encoding="utf-8",
    )


def test_boundary_conditions_resolve_and_render_review_bundle(tmp_path) -> None:
    study = tmp_path / "study"
    generate_campaign(
        StudyConfig(
            baseline="analytic_demo",
            n_cases=1,
            n_span=4,
            n_chord=9,
            n_thickness=1,
            candidate_pool_factor=2,
            parameters=DEFAULT_PARAMETER_SPECS[:2],
            formats=("npz", "inp", "bdf", "msh", "stl"),
        ),
        study,
    )
    config_path = tmp_path / "static.toml"
    _write_boundary_config(config_path)
    spec = load_analysis_spec(config_path)
    assert spec.required_boundaries == ("root_clamp", "tip", "surface_1")

    plan_directory = tmp_path / "plan"
    plan = prepare_analysis_plan(study, config_path, plan_directory)
    job = plan["jobs"][0]
    run_directory = plan_directory / "cases" / job["case_id"]
    manifest_path = run_directory / "boundary_conditions.resolved.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["review_gate"] == {
        "required": True,
        "automatic_solve": False,
        "review_file": "boundary_review.md",
    }
    assert len(manifest["conditions"]) == 3
    pressure = next(
        item
        for item in manifest["conditions"]
        if item["condition"]["kind"] == "pressure"
    )
    assert pressure["si"]["magnitude"] == 120000.0
    assert pressure["target_mapping"]["abaqus_face_element_sets"]

    mechanical = (run_directory / "apply_boundary_conditions_mechanical.py").read_text(
        encoding="utf-8"
    )
    assert "analysis.AddFixedSupport()" in mechanical
    assert "analysis.AddDisplacement()" in mechanical
    assert "analysis.AddPressure()" in mechanical
    assert "FACE_ROOT_CLAMP" in mechanical
    assert ".Solve(" not in mechanical
    assert "Refusing to duplicate" in mechanical
    abaqus = (run_directory / "boundary_conditions_abaqus.inp").read_text(
        encoding="utf-8"
    )
    assert "*DSLOAD" in abaqus
    assert "FACE_SURFACE_1, P, 120000" in abaqus
    calculix = (run_directory / "boundary_conditions_calculix.inp").read_text(
        encoding="utf-8"
    )
    assert "*DLOAD" in calculix
    assert "FACE_SURFACE_1_S" in calculix
    assert "boundary-condition manifest" not in (
        run_directory / "boundary_review.md"
    ).read_text(encoding="utf-8")
    load_analysis_plan(plan_directory)

    mechanical_path = run_directory / "apply_boundary_conditions_mechanical.py"
    mechanical_path.write_text(mechanical + "# tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="boundary-condition artifact hash mismatch"):
        load_analysis_plan(plan_directory)
    mechanical_path.write_text(mechanical, encoding="utf-8", newline="\n")

    manifest_path.write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="boundary-condition manifest hash mismatch"):
        load_analysis_plan(plan_directory)


def test_boundary_condition_schema_rejects_ambiguous_pressure(tmp_path) -> None:
    path = tmp_path / "invalid.toml"
    path.write_text(
        '''[analysis]
name = "invalid"
solver = "any"
analysis_type = "static"
mesh_level = "test"
input_file = "geometry/structure.inp"

[[boundary_conditions]]
name = "ambiguous_pressure"
kind = "pressure"
target = "surface_1"
value = 1.0
unit = "Pa"

[[outputs]]
name = "stress"
unit = "Pa"
''',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="normal_direction"):
        load_analysis_spec(path)
