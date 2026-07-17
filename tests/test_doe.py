import numpy as np

from turbinebladegen.config import DEFAULT_PARAMETER_SPECS
from turbinebladegen.doe import coverage_metrics, design_candidates


def test_design_candidates_are_reproducible_and_bounded() -> None:
    first = design_candidates(DEFAULT_PARAMETER_SPECS[:6], count=24, seed=6701)
    second = design_candidates(DEFAULT_PARAMETER_SPECS[:6], count=24, seed=6701)
    assert len(first) == 24
    assert first[0].is_baseline
    assert np.array_equal(first[0].unit, second[0].unit)
    assert all(np.array_equal(a.unit, b.unit) for a, b in zip(first, second, strict=True))
    values = np.stack([point.unit for point in first])
    assert np.all((values >= 0.0) & (values <= 1.0))
    metrics = coverage_metrics(values)
    assert metrics["minimum_pairwise_distance"] > 0.0


def test_different_seed_changes_nonbaseline_points() -> None:
    first = design_candidates(DEFAULT_PARAMETER_SPECS[:4], count=8, seed=1)
    second = design_candidates(DEFAULT_PARAMETER_SPECS[:4], count=8, seed=2)
    assert np.array_equal(first[0].unit, second[0].unit)
    assert not np.array_equal(first[1].unit, second[1].unit)
