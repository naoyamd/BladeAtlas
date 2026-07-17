"""BladeAtlas public API (kept under the stable ``turbinebladegen`` import name)."""

__version__ = "0.1.0"

from .baselines import available_baselines, load_baseline
from .config import ParameterSpec, StudyConfig, load_study_config
from .models import BladeBaseline, BladeGeometry, CylindricalSection, VolumeMesh
from .parameterization import generate_geometry
from .study import generate_campaign, generate_single_case

__all__ = [
    "BladeBaseline",
    "BladeGeometry",
    "CylindricalSection",
    "ParameterSpec",
    "StudyConfig",
    "VolumeMesh",
    "available_baselines",
    "generate_campaign",
    "generate_geometry",
    "generate_single_case",
    "load_baseline",
    "load_study_config",
]
