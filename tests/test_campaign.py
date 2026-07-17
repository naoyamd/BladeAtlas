import csv
import json

from turbinebladegen.config import DEFAULT_PARAMETER_SPECS, StudyConfig
from turbinebladegen.study import generate_campaign


def test_small_campaign_records_factors_and_case_recipes(tmp_path) -> None:
    config = StudyConfig(
        baseline="analytic_demo",
        n_cases=3,
        seed=42,
        n_span=5,
        n_chord=11,
        n_thickness=2,
        candidate_pool_factor=4,
        parameters=DEFAULT_PARAMETER_SPECS[:4],
        formats=("npz",),
    )
    manifest = generate_campaign(config, tmp_path)
    assert manifest["accepted"] == 3
    rows = list(csv.DictReader((tmp_path / "design_matrix.csv").open(encoding="utf-8")))
    assert len(rows) == 3
    assert rows[0]["is_baseline"] == "1"
    for case_id in manifest["accepted_case_ids"]:
        recipe = json.loads((tmp_path / "cases" / case_id / "recipe.json").read_text(encoding="utf-8"))
        assert recipe["case_id"] == case_id
        assert recipe["shape"]["physical_parameters"]
