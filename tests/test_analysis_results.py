import csv
import json
from pathlib import Path

from turbinebladegen.analysis import (
    collect_analysis_status,
    prepare_analysis_plan,
    run_analysis_job,
)
from turbinebladegen.config import DEFAULT_PARAMETER_SPECS, StudyConfig
from turbinebladegen.results import assemble_surrogate_dataset, collect_results
from turbinebladegen.splits import create_campaign_split
from turbinebladegen.study import generate_campaign


MOCK_ADAPTER = r'''import json
import sys
from pathlib import Path

case_path = Path(sys.argv[1])
case = json.loads(case_path.read_text(encoding="utf-8"))
scale = sum(float(value) for value in case["physical_parameters"].values())
result = {
    "schema_version": "1.0",
    "case_id": case["case_id"],
    "solver_config_id": case["solver_config_id"],
    "execution_profile_id": case["execution_profile_id"],
    "status": "succeeded",
    "solver": {"name": "research-mock", "version": "1.0"},
    "input_sha256": case["input_sha256"],
    "boundary_conditions_sha256": None,
    "quantities": [
        {"name": "mode_1_frequency", "value": 100.0 + scale, "unit": "Hz"},
        {"name": "mass", "value": 1.0 + 0.01 * scale, "unit": "kg"},
    ],
    "messages": ["synthetic test result; not physical"],
}
(case_path.parent / "results.json").write_text(
    json.dumps(result, indent=2) + "\n", encoding="utf-8"
)
'''


def _write_analysis_config(path: Path) -> None:
    path.write_text(
        '''[analysis]
name = "mock-modal"
solver = "research-mock"
analysis_type = "modal"
mesh_level = "generated-test"
input_file = "geometry/geometry.npz"
required_boundaries = ["root_clamp", "tip"]

[conditions]
rotation_speed_rpm = 16043.0
material = "synthetic-test-only"

[execution]
command = ["{python}", "{config_dir}/mock_adapter.py", "{case_file}"]
working_directory = "{run_dir}"
timeout_seconds = 30

[scheduler]
time = "00:10:00"
cpus_per_task = 1
memory = "1G"

[[outputs]]
name = "mode_1_frequency"
unit = "Hz"
description = "First fixed-root mode"

[[outputs]]
name = "mass"
unit = "kg"
description = "Blade mass"
''',
        encoding="utf-8",
    )


def test_analysis_plan_execution_collection_and_dataset(tmp_path) -> None:
    study = tmp_path / "study"
    config = StudyConfig(
        baseline="analytic_demo",
        n_cases=4,
        seed=9,
        n_span=5,
        n_chord=11,
        n_thickness=2,
        candidate_pool_factor=4,
        parameters=DEFAULT_PARAMETER_SPECS[:4],
        formats=("npz",),
    )
    generate_campaign(config, study)
    adapter = tmp_path / "mock_adapter.py"
    adapter.write_text(MOCK_ADAPTER, encoding="utf-8")
    analysis_config = tmp_path / "mock_analysis.toml"
    _write_analysis_config(analysis_config)
    split = tmp_path / "split.csv"
    create_campaign_split(
        study,
        split,
        method="hash",
        seed=3,
        train_fraction=0.5,
        validation_fraction=0.25,
        test_fraction=0.25,
    )

    plan_directory = tmp_path / "plan"
    plan = prepare_analysis_plan(
        study,
        analysis_config,
        plan_directory,
        split_file=split,
    )
    assert len(plan["jobs"]) == 4
    assert (plan_directory / "slurm_array.sh").is_file()
    dry_run = run_analysis_job(plan_directory, index=0, dry_run=True)
    assert dry_run["status"] == "dry-run"
    assert dry_run["command"][0]

    for index in range(4):
        state = run_analysis_job(plan_directory, index=index)
        assert state["status"] == "completed", state
        assert state["result_file_present"] is True
    status = collect_analysis_status(plan_directory, tmp_path / "status.csv")
    assert status["counts"] == {"completed": 4}

    results_path = tmp_path / "results.csv"
    result_manifest = collect_results(plan_directory, results_path, strict=True)
    assert result_manifest["complete"] is True
    assert result_manifest["case_status_counts"] == {"succeeded": 4}
    with results_path.open(encoding="utf-8", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 8

    dataset_path = tmp_path / "dataset.csv"
    dataset = assemble_surrogate_dataset(
        study,
        results_path,
        dataset_path,
        targets=("mode_1_frequency", "mass"),
        split_file=split,
    )
    assert dataset["case_count"] == 4
    assert dataset["excluded_case_count"] == 0
    assert dataset_path.with_suffix(".schema.json").is_file()
    with dataset_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4
    assert all(row["target_mode_1_frequency"] for row in rows)
    assert {row["split"] for row in rows} == {"train", "validation", "test"}


def test_result_collection_preserves_invalid_solver_output(tmp_path) -> None:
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
            formats=("npz",),
        ),
        study,
    )
    (tmp_path / "mock_adapter.py").write_text(MOCK_ADAPTER, encoding="utf-8")
    config_path = tmp_path / "mock_analysis.toml"
    _write_analysis_config(config_path)
    plan_directory = tmp_path / "plan"
    plan = prepare_analysis_plan(study, config_path, plan_directory)
    run_analysis_job(plan_directory, index=0)
    results_file = (
        plan_directory / "cases" / plan["jobs"][0]["case_id"] / "results.json"
    )
    document = json.loads(results_file.read_text(encoding="utf-8"))
    document["quantities"][0]["unit"] = "rpm"
    results_file.write_text(json.dumps(document) + "\n", encoding="utf-8")
    manifest = collect_results(plan_directory, tmp_path / "invalid.csv")
    assert manifest["complete"] is False
    assert manifest["case_status_counts"] == {"invalid": 1}
    assert "unit mismatch" in manifest["validation_errors"][0]["errors"][0]
