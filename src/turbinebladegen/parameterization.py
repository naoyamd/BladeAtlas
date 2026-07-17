"""Physical, spanwise blade parameterization.

The implementation deliberately uses interpretable modes instead of exposing
hundreds of unconstrained control points.  This keeps space-filling distances
meaningful and greatly reduces invalid geometries in surrogate-model studies.
"""

from __future__ import annotations

from typing import Mapping

import numpy as np

from .config import DEFAULT_PARAMETER_SPECS
from .models import BladeBaseline, BladeGeometry, CylindricalSection, FloatArray


NEUTRAL_PARAMETERS = {spec.name: spec.baseline for spec in DEFAULT_PARAMETER_SPECS}


def cosine_spacing(count: int) -> FloatArray:
    if count < 2:
        raise ValueError("cosine spacing requires at least two points")
    angle = np.linspace(0.0, np.pi, count)
    return 0.5 * (1.0 - np.cos(angle))


def _span_profile(eta: FloatArray, root: float, mid: float, tip: float) -> FloatArray:
    """Shape-preserving piecewise-linear root/mid/tip interpolation."""

    return np.interp(eta, np.asarray([0.0, 0.5, 1.0]), np.asarray([root, mid, tip]))


def _interpolate_baseline(
    baseline: BladeBaseline, n_span: int, n_chord: int
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    u = cosine_spacing(n_chord)
    eta = cosine_spacing(n_span)
    sections: list[CylindricalSection] = [section.resample(u) for section in baseline.sections]
    source_eta = np.asarray([section.eta for section in sections], dtype=np.float64)
    fields: list[FloatArray] = []
    for attribute in ("x", "radius", "theta_1", "theta_2"):
        source = np.stack([getattr(section, attribute) for section in sections])
        target = np.empty((n_span, n_chord), dtype=np.float64)
        for chord_index in range(n_chord):
            target[:, chord_index] = np.interp(eta, source_eta, source[:, chord_index])
        fields.append(target)
    return eta, u, fields[0], fields[1], fields[2], fields[3]


def _value(parameters: Mapping[str, float], name: str) -> float:
    return float(parameters.get(name, NEUTRAL_PARAMETERS[name]))


def _rotate_xs(values: FloatArray, angle_rad: float, centre: FloatArray) -> FloatArray:
    cosine = np.cos(angle_rad)
    sine = np.sin(angle_rad)
    rotation = np.asarray([[cosine, -sine], [sine, cosine]])
    return (values - centre) @ rotation.T + centre


def generate_geometry(
    baseline: BladeBaseline,
    parameters: Mapping[str, float] | None = None,
    *,
    n_span: int = 17,
    n_chord: int = 49,
) -> BladeGeometry:
    """Interpolate a baseline and apply deterministic physical shape modes.

    Chord/camber/thickness/twist are controlled at root, midspan, and tip.
    Sweep and lean keep the root fixed and vary through midspan/tip.  Thickness
    changes at the two blunt edges are localized with fourth-order envelopes.
    """

    if n_span < 2 or n_chord < 3:
        raise ValueError("n_span>=2 and n_chord>=3 are required")
    values = dict(parameters or {})
    unknown = set(values) - set(NEUTRAL_PARAMETERS)
    if unknown:
        raise ValueError(f"unknown geometry parameters: {sorted(unknown)}")
    if not all(np.isfinite(float(v)) for v in values.values()):
        raise ValueError("geometry parameters must be finite")

    eta, u, x, radius, theta_1, theta_2 = _interpolate_baseline(baseline, n_span, n_chord)
    chord_scale = _span_profile(
        eta,
        _value(values, "chord_scale_root"),
        _value(values, "chord_scale_mid"),
        _value(values, "chord_scale_tip"),
    )
    thickness_scale = _span_profile(
        eta,
        _value(values, "thickness_scale_root"),
        _value(values, "thickness_scale_mid"),
        _value(values, "thickness_scale_tip"),
    )
    camber_scale = _span_profile(
        eta,
        _value(values, "camber_scale_root"),
        _value(values, "camber_scale_mid"),
        _value(values, "camber_scale_tip"),
    )
    twist_rad = np.deg2rad(
        _span_profile(
            eta,
            _value(values, "twist_delta_root_deg"),
            _value(values, "twist_delta_mid_deg"),
            _value(values, "twist_delta_tip_deg"),
        )
    )
    sweep = _span_profile(
        eta, 0.0, _value(values, "sweep_mid_chord"), _value(values, "sweep_tip_chord")
    )
    lean = _span_profile(
        eta, 0.0, _value(values, "lean_mid_chord"), _value(values, "lean_tip_chord")
    )
    edge_scale = (
        1.0
        + (_value(values, "leading_edge_thickness_scale") - 1.0) * (1.0 - u) ** 4
        + (_value(values, "trailing_edge_thickness_scale") - 1.0) * u**4
    )

    surface_1 = np.empty((n_span, n_chord, 3), dtype=np.float64)
    surface_2 = np.empty_like(surface_1)
    for span_index in range(n_span):
        r = radius[span_index]
        # Arc-length coordinates avoid treating an angle as a linear distance.
        s1 = r * theta_1[span_index]
        s2 = r * theta_2[span_index]
        p1 = np.column_stack((x[span_index], s1))
        p2 = np.column_stack((x[span_index], s2))
        mean = 0.5 * (p1 + p2)
        half_thickness = 0.5 * (p1 - p2)
        chord_line = (1.0 - u[:, None]) * mean[0] + u[:, None] * mean[-1]
        camber_residual = mean - chord_line
        stack = np.asarray(
            [np.interp(0.5, u, mean[:, 0]), np.interp(0.5, u, mean[:, 1])],
            dtype=np.float64,
        )
        morphed_mean = stack + chord_scale[span_index] * (
            chord_line - stack + camber_scale[span_index] * camber_residual
        )
        local_chord = float(np.linalg.norm(mean[-1] - mean[0]))
        translation = np.asarray([sweep[span_index], lean[span_index]]) * local_chord
        morphed_mean = _rotate_xs(morphed_mean, twist_rad[span_index], stack) + translation
        morphed_half = half_thickness * (
            chord_scale[span_index] * thickness_scale[span_index] * edge_scale[:, None]
        )
        morphed_half = _rotate_xs(morphed_half, twist_rad[span_index], np.zeros(2))
        side_1 = morphed_mean + morphed_half
        side_2 = morphed_mean - morphed_half
        theta_side_1 = side_1[:, 1] / r
        theta_side_2 = side_2[:, 1] / r
        surface_1[span_index, :, 0] = side_1[:, 0]
        surface_1[span_index, :, 1] = r * np.cos(theta_side_1)
        surface_1[span_index, :, 2] = r * np.sin(theta_side_1)
        surface_2[span_index, :, 0] = side_2[:, 0]
        surface_2[span_index, :, 1] = r * np.cos(theta_side_2)
        surface_2[span_index, :, 2] = r * np.sin(theta_side_2)

    return BladeGeometry(eta=eta, u=u, surface_1=surface_1, surface_2=surface_2)


def geometry_descriptors(geometry: BladeGeometry) -> dict[str, float]:
    """Cheap, solver-independent descriptors used for DOE coverage reports."""

    mean = 0.5 * (geometry.surface_1 + geometry.surface_2)
    thickness = np.linalg.norm(geometry.surface_1 - geometry.surface_2, axis=2)
    chords = np.linalg.norm(mean[:, -1] - mean[:, 0], axis=1)
    return {
        "root_chord_m": float(chords[0]),
        "mid_chord_m": float(np.interp(0.5, geometry.eta, chords)),
        "tip_chord_m": float(chords[-1]),
        "min_thickness_m": float(thickness.min()),
        "mean_thickness_m": float(thickness.mean()),
        "max_thickness_m": float(thickness.max()),
        "axial_min_m": float(min(geometry.surface_1[..., 0].min(), geometry.surface_2[..., 0].min())),
        "axial_max_m": float(max(geometry.surface_1[..., 0].max(), geometry.surface_2[..., 0].max())),
        "radius_min_m": float(
            min(
                np.hypot(geometry.surface_1[..., 1], geometry.surface_1[..., 2]).min(),
                np.hypot(geometry.surface_2[..., 1], geometry.surface_2[..., 2]).min(),
            )
        ),
        "radius_max_m": float(
            max(
                np.hypot(geometry.surface_1[..., 1], geometry.surface_1[..., 2]).max(),
                np.hypot(geometry.surface_2[..., 1], geometry.surface_2[..., 2]).max(),
            )
        ),
    }
