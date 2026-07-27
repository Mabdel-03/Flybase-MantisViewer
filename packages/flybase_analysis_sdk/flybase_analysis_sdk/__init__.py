"""Flybase analysis SDK: typed specifications, plugins, profiling and workers."""

from .models import (  # noqa: F401
    AnalysisRunSpec,
    AnalysisType,
    DataMapping,
    FieldRef,
    ModelSpec,
    PreflightReport,
)
from .plugins import PLUGINS, AnalysisPlugin, get_plugin  # noqa: F401

__version__ = "0.1.0"
