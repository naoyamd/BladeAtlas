"""Built-in and user-supplied baseline loaders."""

from __future__ import annotations

import csv
from importlib.resources import files
from pathlib import Path
from typing import Callable

import numpy as np

from .models import BladeBaseline, CylindricalSection


def _synthetic_demo() -> BladeBaseline:
    """Create an original permissive analytic fan blade for smoke tests."""

    sections: list[CylindricalSection] = []
    count = 14
    u = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, 35)))
    for index, eta in enumerate(np.linspace(0.0, 1.0, count)):
        chord = 0.090 - 0.048 * eta
        leading_x = 0.025 * eta
        x = leading_x + chord * u
        leading_radius = 0.096 + 0.160 * eta
        radial_slope = 0.23 * (1.0 - 2.0 * eta)
        radius = leading_radius + radial_slope * chord * u
        camber = (0.035 - 0.015 * eta) * chord * 4.0 * u * (1.0 - u)
        mean_arc = (0.03 + 0.16 * eta) * chord + (0.20 + 0.12 * eta) * chord * u + camber
        thickness_fraction = 0.10 - 0.045 * eta
        thickness = 5.0 * thickness_fraction * chord * (
            0.2969 * np.sqrt(np.maximum(u, 1.0e-12))
            - 0.1260 * u
            - 0.3516 * u**2
            + 0.2843 * u**3
            - 0.1015 * u**4
        )
        # Retain small but finite blunt-edge widths for structured solid meshing.
        thickness += 0.00045 * ((1.0 - u) ** 10 + u**10)
        sections.append(
            CylindricalSection(
                eta=float(index / (count - 1)),
                x=x,
                radius=radius,
                theta_1=(mean_arc + 0.5 * thickness) / radius,
                theta_2=(mean_arc - 0.5 * thickness) / radius,
            )
        )
    return BladeBaseline(
        name="analytic_demo",
        description=(
            "Original analytic transonic-fan-like blade for tests and tutorials; "
            "not NASA Rotor 67 and not intended for validation against Rotor 67 experiments."
        ),
        blade_count=22,
        sections=tuple(sections),
        provenance={
            "data_origin": "generated analytically by TurbineBladeGen",
            "license": "CC0-1.0",
            "fidelity": "synthetic_demo",
        },
    )


def _rotor67() -> BladeBaseline:
    resource = files("turbinebladegen").joinpath("data/rotor67_tp2879_table1.csv")
    grouped: dict[int, list[tuple[float, float, float, float]]] = {}
    with resource.open("r", encoding="ascii", newline="") as handle:
        for row in csv.DictReader(handle):
            surface = int(row["surface"])
            grouped.setdefault(surface, []).append(
                (float(row["z_cm"]), float(row["r_cm"]), float(row["thsp1_rad"]), float(row["thsp2_rad"]))
            )
    if sorted(grouped) != list(range(1, 15)) or any(len(rows) != 35 for rows in grouped.values()):
        raise RuntimeError("packaged Rotor 67 table is incomplete")

    raw: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    representative_radius: list[float] = []
    for surface in range(1, 15):
        values = np.asarray(grouped[surface], dtype=np.float64)
        x = values[:, 0] * 0.01
        radius = values[:, 1] * 0.01
        theta_1 = values[:, 2]
        theta_2 = values[:, 3]
        if surface == 14:
            # TP-2879 surface 14 is the casing curve.  Move it inward by the
            # documented 0.1016 cm clearance along its local meridional normal
            # to obtain the physical design-speed blade-tip section.
            slope = np.gradient(radius, x, edge_order=2)
            normalizer = np.sqrt(1.0 + slope**2)
            clearance = 0.001016
            x = x + clearance * slope / normalizer
            radius = radius - clearance / normalizer
        raw.append((x, radius, theta_1, theta_2))
        representative_radius.append(float(np.interp(0.5, np.linspace(0.0, 1.0, len(radius)), radius)))
    radial = np.asarray(representative_radius)
    eta_values = (radial - radial[0]) / (radial[-1] - radial[0])
    sections = tuple(
        CylindricalSection(
            eta=float(eta_values[index]),
            x=value[0],
            radius=value[1],
            theta_1=value[2],
            theta_2=value[3],
        )
        for index, value in enumerate(raw)
    )
    return BladeBaseline(
        name="rotor67",
        description=(
            "NASA Rotor 67 design-speed hot aerodynamic blade surface transcribed from "
            "NASA TP-2879 Table I. The tabulated casing reference section 14 is offset "
            "inward by the documented 1.016 mm normal clearance to form the physical tip."
        ),
        blade_count=22,
        sections=sections,
        provenance={
            "title": "Laser Anemometer Measurements in a Transonic Axial-Flow Fan Rotor",
            "report": "NASA-TP-2879",
            "document_id": "19900001929",
            "source_url": "https://ntrs.nasa.gov/citations/19900001929",
            "source_pdf_sha256": "f570c4213ea27d221d5e6fd9bf3384ce79088b82894986f38ff644d8b060d2e1",
            "table": "Table I, surfaces 1-14, 35 points per surface",
            "license": "LicenseRef-US-Government-Work-Public-Use-Permitted",
            "distribution": "Public",
            "shape_state": "design-speed hot/aerodynamic shape",
            "tip_clearance_m": 0.001016,
            "transcription": "independently double-checked against rendered table images",
            "disclaimer": "NASA has not reviewed or endorsed this software or its outputs",
        },
    )


_BUILT_INS: dict[str, Callable[[], BladeBaseline]] = {
    "rotor67": _rotor67,
    "analytic_demo": _synthetic_demo,
}


def available_baselines() -> tuple[str, ...]:
    return tuple(sorted(_BUILT_INS))


def load_baseline(name_or_path: str | Path) -> BladeBaseline:
    """Load a built-in name or an SI/cylindrical baseline JSON file."""

    name = str(name_or_path)
    if name in _BUILT_INS:
        return _BUILT_INS[name]()
    path = Path(name_or_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"unknown baseline {name!r}; built-ins are {', '.join(available_baselines())}, "
            "or provide a baseline JSON path"
        )
    return BladeBaseline.from_json(path)
