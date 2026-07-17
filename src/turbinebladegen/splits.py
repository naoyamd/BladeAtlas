"""Deterministic, leakage-aware campaign split utilities."""

from __future__ import annotations

import csv
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .audit import file_sha256


SPLIT_SCHEMA_VERSION = "1.0"
SPLIT_NAMES = ("train", "validation", "test")


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _read_design_matrix(path: Path) -> tuple[list[dict[str, str]], list[str], np.ndarray]:
    if not path.is_file():
        raise FileNotFoundError(f"design matrix does not exist: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fieldnames = reader.fieldnames or []
    if not rows:
        raise ValueError("design matrix is empty")
    if "case_id" not in fieldnames or "is_baseline" not in fieldnames:
        raise ValueError("design matrix must contain case_id and is_baseline columns")
    unit_columns = [name for name in fieldnames if name.startswith("u_")]
    if not unit_columns:
        raise ValueError("design matrix has no normalized u_* design coordinates")
    case_ids = [row["case_id"] for row in rows]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("design matrix contains duplicate case_id values")
    try:
        coordinates = np.asarray(
            [[float(row[name]) for name in unit_columns] for row in rows],
            dtype=np.float64,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"invalid normalized design coordinate: {error}") from error
    if not np.all(np.isfinite(coordinates)):
        raise ValueError("normalized design coordinates must be finite")
    if np.any(coordinates < 0.0) or np.any(coordinates > 1.0):
        raise ValueError("normalized design coordinates must lie in [0, 1]")
    return rows, unit_columns, coordinates


def _split_counts(
    count: int,
    train_fraction: float,
    validation_fraction: float,
    test_fraction: float,
) -> dict[str, int]:
    ratios = np.asarray(
        [train_fraction, validation_fraction, test_fraction], dtype=np.float64
    )
    if not np.all(np.isfinite(ratios)) or np.any(ratios < 0.0):
        raise ValueError("split fractions must be finite and non-negative")
    if not np.isclose(ratios.sum(), 1.0, atol=1e-12):
        raise ValueError("train, validation, and test fractions must sum to one")
    raw = ratios * count
    allocated = np.floor(raw).astype(int)
    remainder = count - int(allocated.sum())
    fractional_order = sorted(
        range(3),
        key=lambda index: (raw[index] - allocated[index], -index),
        reverse=True,
    )
    for index in fractional_order[:remainder]:
        allocated[index] += 1
    if count and allocated[0] == 0:
        donor = 2 if allocated[2] > 0 else 1
        if allocated[donor] > 0:
            allocated[donor] -= 1
            allocated[0] += 1
    return dict(zip(SPLIT_NAMES, (int(value) for value in allocated), strict=True))


def _tie_break(seed: int, case_id: str) -> int:
    digest = sha256(f"{seed}:{case_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=False)


def _maximin_select(
    candidates: Iterable[int],
    coordinates: np.ndarray,
    case_ids: list[str],
    count: int,
    *,
    seed: int,
    anchors: Iterable[int] = (),
) -> list[int]:
    remaining = list(candidates)
    if count < 0 or count > len(remaining):
        raise ValueError("invalid maximin selection count")
    selected: list[int] = []
    fixed = list(anchors)
    center = np.full(coordinates.shape[1], 0.5, dtype=np.float64)
    while len(selected) < count:
        reference = fixed + selected
        scores: list[tuple[float, int, int]] = []
        for index in remaining:
            if reference:
                deltas = coordinates[reference] - coordinates[index]
                distance = float(np.min(np.einsum("ij,ij->i", deltas, deltas)))
            else:
                delta = coordinates[index] - center
                distance = float(np.dot(delta, delta))
            scores.append((distance, _tie_break(seed, case_ids[index]), index))
        chosen = max(scores)[2]
        selected.append(chosen)
        remaining.remove(chosen)
    return selected


def create_campaign_split(
    study_directory: str | Path,
    output_csv: str | Path,
    *,
    method: str = "maximin",
    seed: int = 6701,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
    test_fraction: float = 0.15,
    baseline_to_train: bool = True,
) -> dict[str, Any]:
    """Create a stable split without changing the underlying shape recipes."""

    study = Path(study_directory).resolve()
    design_path = study / "design_matrix.csv"
    rows, unit_columns, coordinates = _read_design_matrix(design_path)
    method = method.lower().strip()
    if method not in {"hash", "maximin"}:
        raise ValueError("split method must be 'hash' or 'maximin'")
    desired = _split_counts(
        len(rows), train_fraction, validation_fraction, test_fraction
    )
    baseline_indices = [
        index for index, row in enumerate(rows) if row["is_baseline"].strip() == "1"
    ]
    if len(baseline_indices) > 1:
        raise ValueError("design matrix contains more than one neutral baseline")
    forced_train = set(baseline_indices if baseline_to_train else [])
    available = [index for index in range(len(rows)) if index not in forced_train]
    holdout_requested = desired["validation"] + desired["test"]
    if holdout_requested > len(available):
        overflow = holdout_requested - len(available)
        reduce_validation = min(overflow, desired["validation"])
        desired["validation"] -= reduce_validation
        overflow -= reduce_validation
        desired["test"] -= overflow
        desired["train"] = len(rows) - desired["validation"] - desired["test"]

    case_ids = [row["case_id"] for row in rows]
    if method == "hash":
        ordered = sorted(
            available,
            key=lambda index: (_tie_break(seed, case_ids[index]), case_ids[index]),
        )
        test_indices = ordered[: desired["test"]]
        validation_indices = ordered[
            desired["test"] : desired["test"] + desired["validation"]
        ]
    else:
        test_indices = _maximin_select(
            available,
            coordinates,
            case_ids,
            desired["test"],
            seed=seed,
        )
        remaining = [index for index in available if index not in set(test_indices)]
        validation_indices = _maximin_select(
            remaining,
            coordinates,
            case_ids,
            desired["validation"],
            seed=seed + 1,
            anchors=test_indices,
        )
    test_set = set(test_indices)
    validation_set = set(validation_indices)
    assignments: dict[int, str] = {}
    for index in range(len(rows)):
        if index in test_set:
            assignments[index] = "test"
        elif index in validation_set:
            assignments[index] = "validation"
        else:
            assignments[index] = "train"
    actual_counts = {
        name: sum(assignment == name for assignment in assignments.values())
        for name in SPLIT_NAMES
    }
    split_ranks = {name: 0 for name in SPLIT_NAMES}
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ("case_id", "split", "split_rank", "is_baseline", "method", "seed")
        )
        for index, row in enumerate(rows):
            split = assignments[index]
            rank = split_ranks[split]
            split_ranks[split] += 1
            writer.writerow(
                (
                    row["case_id"],
                    split,
                    rank,
                    row["is_baseline"],
                    method,
                    seed,
                )
            )
    core = {
        "schema_version": SPLIT_SCHEMA_VERSION,
        "method": method,
        "seed": int(seed),
        "fractions": {
            "train": float(train_fraction),
            "validation": float(validation_fraction),
            "test": float(test_fraction),
        },
        "baseline_to_train": bool(baseline_to_train),
        "counts": actual_counts,
        "case_count": len(rows),
        "unit_coordinate_columns": unit_columns,
        "source": {
            "study_manifest_sha256": file_sha256(study / "manifest.json"),
            "design_matrix_sha256": file_sha256(design_path),
        },
    }
    split_id = sha256(_canonical_json(core).encode("ascii")).hexdigest()[:16]
    manifest = {
        **core,
        "split_id": split_id,
        "files": {target.name: file_sha256(target)},
    }
    manifest_path = target.with_suffix(".manifest.json")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def load_split_assignments(path: str | Path) -> dict[str, str]:
    """Read and validate a case_id-to-split mapping."""

    source = Path(path)
    with source.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assignments: dict[str, str] = {}
    for row in rows:
        case_id = row.get("case_id", "")
        split = row.get("split", "")
        if not case_id or split not in SPLIT_NAMES:
            raise ValueError(f"invalid split row: {row}")
        if case_id in assignments:
            raise ValueError(f"duplicate case_id in split file: {case_id}")
        assignments[case_id] = split
    if not assignments:
        raise ValueError("split file is empty")
    return assignments
