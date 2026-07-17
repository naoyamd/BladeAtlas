"""BladeAtlas public API (kept under the stable ``turbinebladegen`` import name)."""

__version__ = "0.2.0"

from .baselines import available_baselines, load_baseline
from .config import ParameterSpec, StudyConfig, load_study_config
from .models import BladeBaseline, BladeGeometry, CylindricalSection, VolumeMesh
from .parameterization import generate_geometry
from .study import generate_campaign, generate_single_case
from .analysis import (
    AnalysisSpec,
    ExpectedOutput,
    load_analysis_spec,
    prepare_analysis_plan,
    run_analysis_job,
)
from .audit import CampaignAudit, audit_campaign
from .boundary_conditions import BoundaryCondition
from .results import assemble_surrogate_dataset, collect_results
from .splits import create_campaign_split

__all__ = [
    "BladeBaseline",
    "BladeGeometry",
    "BoundaryCondition",
    "CampaignAudit",
    "CylindricalSection",
    "ExpectedOutput",
    "AnalysisSpec",
    "ParameterSpec",
    "StudyConfig",
    "VolumeMesh",
    "available_baselines",
    "assemble_surrogate_dataset",
    "audit_campaign",
    "collect_results",
    "create_campaign_split",
    "generate_campaign",
    "generate_geometry",
    "generate_single_case",
    "load_baseline",
    "load_analysis_spec",
    "load_study_config",
    "prepare_analysis_plan",
    "run_analysis_job",
]
