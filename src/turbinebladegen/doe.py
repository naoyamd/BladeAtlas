"""Deterministic space-filling design-of-experiments utilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .config import ParameterSpec
from .models import FloatArray


def _first_primes(count: int) -> list[int]:
    primes: list[int] = []
    candidate = 2
    while len(primes) < count:
        if all(candidate % prime for prime in primes if prime * prime <= candidate):
            primes.append(candidate)
        candidate += 1
    return primes


def _radical_inverse(indices: np.ndarray, base: int) -> FloatArray:
    result = np.zeros_like(indices, dtype=np.float64)
    work = indices.copy()
    factor = 1.0 / base
    while np.any(work):
        result += factor * (work % base)
        work //= base
        factor /= base
    return result


def shifted_halton(count: int, dimensions: int, seed: int) -> FloatArray:
    """Generate a reproducible randomized-shift Halton candidate pool."""

    if count < 1 or dimensions < 1:
        raise ValueError("count and dimensions must be positive")
    indices = np.arange(1, count + 1, dtype=np.int64)
    points = np.column_stack(
        [_radical_inverse(indices, base) for base in _first_primes(dimensions)]
    )
    shift = np.random.Generator(np.random.PCG64(seed)).random(dimensions)
    return np.mod(points + shift, 1.0)


def greedy_maximin_order(candidates: FloatArray, anchor: FloatArray | None = None) -> np.ndarray:
    """Order candidates by greedy farthest-point selection.

    Every prefix remains a sensible nested maximin design.  The neutral
    baseline acts as the initial anchor but is not duplicated in the result.
    """

    values = np.asarray(candidates, dtype=np.float64)
    if values.ndim != 2 or not len(values):
        raise ValueError("candidates must have shape (n, d) with n>0")
    if anchor is None:
        anchor_value = np.full(values.shape[1], 0.5)
    else:
        anchor_value = np.asarray(anchor, dtype=np.float64)
    if anchor_value.shape != (values.shape[1],):
        raise ValueError("anchor dimension mismatch")
    nearest_squared = np.sum((values - anchor_value) ** 2, axis=1)
    available = np.ones(len(values), dtype=bool)
    order = np.empty(len(values), dtype=np.int64)
    for position in range(len(values)):
        masked = np.where(available, nearest_squared, -np.inf)
        selected = int(np.argmax(masked))
        order[position] = selected
        available[selected] = False
        distance = np.sum((values - values[selected]) ** 2, axis=1)
        nearest_squared = np.minimum(nearest_squared, distance)
    return order


@dataclass(frozen=True)
class DesignPoint:
    index: int
    unit: FloatArray
    physical: dict[str, float]
    is_baseline: bool = False


def design_candidates(
    specs: Sequence[ParameterSpec],
    *,
    count: int,
    seed: int,
    include_baseline: bool = True,
) -> list[DesignPoint]:
    """Create a nested maximin candidate ordering with an exact neutral case."""

    if not specs:
        raise ValueError("at least one design parameter is required")
    baseline_unit = np.asarray([spec.to_unit(spec.baseline) for spec in specs], dtype=np.float64)
    raw_count = count - 1 if include_baseline else count
    raw = shifted_halton(max(raw_count, 1), len(specs), seed)
    order = greedy_maximin_order(raw, baseline_unit)
    points: list[DesignPoint] = []
    if include_baseline:
        points.append(
            DesignPoint(
                index=0,
                unit=baseline_unit,
                physical={spec.name: spec.baseline for spec in specs},
                is_baseline=True,
            )
        )
    for raw_index in order[:raw_count]:
        unit = raw[raw_index]
        physical = {spec.name: spec.from_unit(float(value)) for spec, value in zip(specs, unit, strict=True)}
        points.append(
            DesignPoint(
                index=len(points),
                unit=unit.copy(),
                physical=physical,
                is_baseline=False,
            )
        )
    return points


def coverage_metrics(unit_points: FloatArray) -> dict[str, object]:
    values = np.asarray(unit_points, dtype=np.float64)
    if values.ndim != 2 or not len(values):
        raise ValueError("unit_points must have shape (n, d)")
    if len(values) > 1:
        squared = np.sum((values[:, None, :] - values[None, :, :]) ** 2, axis=2)
        np.fill_diagonal(squared, np.inf)
        nearest = np.sqrt(np.min(squared, axis=1))
        min_pairwise = float(np.sqrt(np.min(squared)))
        mean_nearest = float(nearest.mean())
        max_nearest = float(nearest.max())
    else:
        min_pairwise = mean_nearest = max_nearest = 0.0
    bins = min(10, max(2, len(values)))
    marginal_occupancy = []
    for dimension in range(values.shape[1]):
        occupied = np.count_nonzero(np.histogram(values[:, dimension], bins=bins, range=(0.0, 1.0))[0])
        marginal_occupancy.append(float(occupied / bins))
    return {
        "n_points": int(len(values)),
        "dimensions": int(values.shape[1]),
        "minimum_pairwise_distance": min_pairwise,
        "mean_nearest_neighbor_distance": mean_nearest,
        "maximum_nearest_neighbor_distance": max_nearest,
        "marginal_bin_count": bins,
        "marginal_occupancy_fraction": marginal_occupancy,
        "coordinate_min": values.min(axis=0).tolist(),
        "coordinate_max": values.max(axis=0).tolist(),
        "coordinate_mean": values.mean(axis=0).tolist(),
    }
