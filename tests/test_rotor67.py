import csv
from importlib.resources import files

import numpy as np

from turbinebladegen.baselines import load_baseline
from turbinebladegen.mesh import build_volume_mesh
from turbinebladegen.parameterization import generate_geometry
from turbinebladegen.validation import validate_case


def test_packaged_rotor67_table_is_complete_and_matches_known_cells() -> None:
    resource = files("turbinebladegen").joinpath("data/rotor67_tp2879_table1.csv")
    with resource.open("r", encoding="ascii", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 14 * 35
    assert [(int(row["surface"]), int(row["k"])) for row in rows] == [
        (surface, k) for surface in range(1, 15) for k in range(1, 36)
    ]
    assert rows[0] == {
        "surface": "1",
        "k": "1",
        "z_cm": "0.00000",
        "r_cm": "9.56278",
        "thsp1_rad": "0.00865",
        "thsp2_rad": "-0.00178",
    }
    assert rows[-1]["z_cm"] == "6.58063"
    assert rows[-1]["r_cm"] == "24.77884"
    for surface in range(1, 15):
        group = rows[(surface - 1) * 35 : surface * 35]
        assert np.all(np.diff([float(row["z_cm"]) for row in group]) > 0.0)
        assert np.all(
            np.asarray([float(row["thsp1_rad"]) for row in group])
            > np.asarray([float(row["thsp2_rad"]) for row in group])
        )


def test_neutral_rotor67_generates_valid_solid() -> None:
    baseline = load_baseline("rotor67")
    assert len(baseline.sections) == 14
    assert all(section.n_points == 35 for section in baseline.sections)
    # Surface 14 is moved inward from the casing reference by about 1.016 mm.
    assert baseline.sections[-1].radius[0] < 0.2555368
    geometry = generate_geometry(baseline, {}, n_span=10, n_chord=25)
    mesh = build_volume_mesh(geometry, n_thickness=2)
    report = validate_case(geometry, mesh, blade_count=baseline.blade_count)
    assert report.passed, report.errors
    assert report.metrics["periodic_section_intersections"] == 0
