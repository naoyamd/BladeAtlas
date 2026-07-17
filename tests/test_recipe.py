import json

import numpy as np

from turbinebladegen.study import generate_single_case, reconstruct_case


def test_self_contained_recipe_reconstructs_exact_arrays(tmp_path) -> None:
    original = tmp_path / "original"
    rebuilt = tmp_path / "rebuilt"
    recipe = generate_single_case(
        "analytic_demo",
        {"chord_scale_tip": 1.04, "lean_tip_chord": -0.02},
        original,
        n_span=6,
        n_chord=13,
        n_thickness=2,
        formats=("npz",),
    )
    stored = json.loads((original / "recipe.json").read_text(encoding="utf-8"))
    assert stored["case_id"] == recipe["case_id"]
    assert stored["shape"]["baseline"]["definition"]["sections"]
    reconstruct_case(original / "recipe.json", rebuilt, formats=("npz",))
    with np.load(original / "geometry" / "geometry.npz") as first, np.load(
        rebuilt / "geometry" / "geometry.npz"
    ) as second:
        assert set(first.files) == set(second.files)
        for name in first.files:
            assert np.array_equal(first[name], second[name]), name
    rebuilt_recipe = json.loads((rebuilt / "recipe.json").read_text(encoding="utf-8"))
    assert rebuilt_recipe["case_id"] == recipe["case_id"]
