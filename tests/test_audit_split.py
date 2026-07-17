import csv

from turbinebladegen.audit import audit_campaign
from turbinebladegen.config import DEFAULT_PARAMETER_SPECS, StudyConfig
from turbinebladegen.splits import create_campaign_split, load_split_assignments
from turbinebladegen.study import generate_campaign


def _campaign(tmp_path, count: int = 5):
    study = tmp_path / "study"
    config = StudyConfig(
        baseline="analytic_demo",
        n_cases=count,
        seed=123,
        n_span=5,
        n_chord=11,
        n_thickness=2,
        candidate_pool_factor=4,
        parameters=DEFAULT_PARAMETER_SPECS[:4],
        formats=("npz", "inp"),
    )
    generate_campaign(config, study)
    return study


def test_campaign_audit_checks_hashes_and_rebuilds_meshes(tmp_path) -> None:
    study = _campaign(tmp_path, count=3)
    shallow = audit_campaign(study)
    deep = audit_campaign(study, deep=True)
    assert shallow.passed, shallow.errors
    assert deep.passed, deep.errors
    assert deep.metrics["case_count"] == 3
    assert deep.metrics["verified_file_count"] > 0

    first_case = next((study / "cases").iterdir())
    parameters = first_case / "parameters.json"
    parameters.write_text(parameters.read_text(encoding="utf-8") + " ", encoding="utf-8")
    damaged = audit_campaign(study)
    assert not damaged.passed
    assert any("SHA-256 mismatch" in message for message in damaged.errors)


def test_maximin_split_is_stable_and_keeps_baseline_in_train(tmp_path) -> None:
    study = _campaign(tmp_path, count=7)
    first = tmp_path / "split_a.csv"
    second = tmp_path / "split_b.csv"
    manifest_a = create_campaign_split(
        study,
        first,
        method="maximin",
        seed=77,
        train_fraction=0.6,
        validation_fraction=0.2,
        test_fraction=0.2,
    )
    manifest_b = create_campaign_split(
        study,
        second,
        method="maximin",
        seed=77,
        train_fraction=0.6,
        validation_fraction=0.2,
        test_fraction=0.2,
    )
    assert first.read_bytes() == second.read_bytes()
    assert manifest_a["split_id"] == manifest_b["split_id"]
    assignments = load_split_assignments(first)
    with (study / "design_matrix.csv").open(encoding="utf-8", newline="") as handle:
        baseline = next(row for row in csv.DictReader(handle) if row["is_baseline"] == "1")
    assert assignments[baseline["case_id"]] == "train"
    assert sum(manifest_a["counts"].values()) == 7
    assert set(assignments.values()) == {"train", "validation", "test"}
