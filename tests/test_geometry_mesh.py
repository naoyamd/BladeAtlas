import numpy as np

from turbinebladegen.baselines import load_baseline
from turbinebladegen.mesh import build_volume_mesh, signed_tetra_volumes, surface_topology
from turbinebladegen.parameterization import generate_geometry
from turbinebladegen.validation import validate_case


def test_neutral_demo_geometry_is_a_valid_watertight_solid() -> None:
    baseline = load_baseline("analytic_demo")
    geometry = generate_geometry(baseline, {}, n_span=7, n_chord=17)
    mesh = build_volume_mesh(geometry, n_thickness=3)
    volumes = signed_tetra_volumes(mesh.points, mesh.tetrahedra)
    assert np.all(volumes > 0.0)
    topology = surface_topology(mesh)
    assert topology["open_edges"] == 0
    assert topology["nonmanifold_edges"] == 0
    assert topology["connected_components"] == 1
    assert topology["euler_characteristic"] == 2
    report = validate_case(geometry, mesh, blade_count=baseline.blade_count)
    assert report.passed, report.errors


def test_parameters_change_geometry_without_changing_topology() -> None:
    baseline = load_baseline("analytic_demo")
    neutral = generate_geometry(baseline, {}, n_span=6, n_chord=15)
    changed = generate_geometry(
        baseline,
        {
            "chord_scale_tip": 1.08,
            "thickness_scale_mid": 0.9,
            "twist_delta_tip_deg": 2.0,
            "sweep_tip_chord": 0.04,
        },
        n_span=6,
        n_chord=15,
    )
    assert changed.surface_1.shape == neutral.surface_1.shape
    assert not np.allclose(changed.surface_1, neutral.surface_1)
