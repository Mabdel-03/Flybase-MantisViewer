"""Analysis plugin registry and shared compatibility logic."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import AnalysisRunSpec, AnalysisType, PreflightReport


@dataclass(frozen=True)
class AnalysisPlugin:
    type: AnalysisType
    title: str
    description: str
    requires_counts: bool
    resource_kind: str | None
    default_profile: str
    stages: tuple[str, ...]
    result_views: tuple[str, ...]
    min_samples: int

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "title": self.title,
            "description": self.description,
            "requires_counts": self.requires_counts,
            "resource_kind": self.resource_kind,
            "default_profile": self.default_profile,
            "stages": list(self.stages),
            "result_views": list(self.result_views),
            "min_samples": self.min_samples,
        }

    def check_profile(self, profile: dict[str, Any]) -> list[str]:
        reasons: list[str] = []
        if not profile.get("analysis_h5ad_available", False):
            reasons.append("No analysis-grade H5AD is registered")
        if self.requires_counts and not profile.get("valid_count_sources"):
            reasons.append("A raw integer count layer is required")
        if not profile.get("sample_key_candidates"):
            reasons.append("No sample/donor column was detected")
        if not profile.get("cell_type_key_candidates"):
            reasons.append("No cell-type column was detected")
        if profile.get("organism") not in {"human", "drosophila"}:
            reasons.append("V1 supports human and Drosophila datasets")
        return reasons

    def preflight(self, spec: AnalysisRunSpec, profile: dict[str, Any]) -> PreflightReport:
        report = PreflightReport()
        for reason in self.check_profile(profile):
            report.error("dataset_incompatible", reason)

        obs = {field["name"]: field for field in profile.get("obs_fields", [])}
        if spec.mapping.sample_key not in obs:
            report.error(
                "missing_sample_key", "Selected sample key is not in H5AD obs", "mapping.sample_key"
            )
        if spec.mapping.cell_type_key not in obs:
            report.error(
                "missing_cell_type_key",
                "Selected cell-type key is not in H5AD obs",
                "mapping.cell_type_key",
            )
        if self.requires_counts and spec.mapping.count_source not in profile.get(
            "valid_count_sources", []
        ):
            report.error(
                "invalid_count_source",
                "Selected count source is not raw integer data",
                "mapping.count_source",
            )

        if spec.model.variable.source == "obs" and spec.model.variable.column not in obs:
            report.error(
                "missing_variable", "Variable of interest is not in H5AD obs", "model.variable"
            )
        for covariate in spec.model.covariates:
            if covariate.source == "obs" and covariate.column not in obs:
                report.error(
                    "missing_covariate", f"Covariate {covariate.column!r} is not in H5AD obs"
                )

        sample_field = obs.get(spec.mapping.sample_key, {})
        n_samples = int(sample_field.get("unique_count", 0))
        report.summary.update(
            {
                "n_cells": profile.get("n_obs", 0),
                "n_genes": profile.get("n_vars", 0),
                "n_samples": n_samples,
                "n_cell_types": obs.get(spec.mapping.cell_type_key, {}).get("unique_count", 0),
                "resource_profile": self.default_profile,
            }
        )
        if n_samples and n_samples < self.min_samples:
            report.error(
                "insufficient_samples",
                f"{self.title} requires at least {self.min_samples} biological samples; found {n_samples}",
            )
        if n_samples and n_samples < self.min_samples * 2:
            report.warn(
                "low_sample_count", "The analysis is valid but statistical power may be limited"
            )

        cell_types = spec.model.selected_cell_types or profile.get("cell_type_values", [])
        task_count = (
            1
            if self.type == AnalysisType.CELL_TYPE_PROPORTION
            else max(1, len(cell_types)) * max(1, len(spec.model.strata))
        )
        report.summary["task_count"] = task_count
        report.stages = [
            {
                "name": stage,
                "profile": "small_cpu"
                if stage in {"preflight", "summarize"}
                else self.default_profile,
            }
            for stage in self.stages
        ]
        return report


PLUGINS: dict[AnalysisType, AnalysisPlugin] = {
    AnalysisType.DEG: AnalysisPlugin(
        AnalysisType.DEG,
        "Differential Expression",
        "Test donor-level pseudobulk expression within each cell type.",
        True,
        None,
        "analysis_deg",
        ("preflight", "pseudobulk", "deseq2", "summarize"),
        ("overview", "genes", "diagnostics"),
        6,
    ),
    AnalysisType.CELL_TYPE_PROPORTION: AnalysisPlugin(
        AnalysisType.CELL_TYPE_PROPORTION,
        "Cell Type Proportion",
        "Test compositional shifts in cell-type abundance across samples.",
        False,
        None,
        "analysis_proportion",
        ("preflight", "count_cell_types", "sccomp", "summarize"),
        ("overview", "cell_types", "diagnostics"),
        20,
    ),
    AnalysisType.TF_ACTIVITY: AnalysisPlugin(
        AnalysisType.TF_ACTIVITY,
        "Transcription Factor Activity",
        "Infer TF activity from target-gene networks and test metadata associations.",
        True,
        "tf_network",
        "analysis_tf",
        ("preflight", "pseudobulk", "infer_activity", "associate", "summarize"),
        ("overview", "transcription_factors", "diagnostics"),
        5,
    ),
    AnalysisType.REGULON: AnalysisPlugin(
        AnalysisType.REGULON,
        "Regulon Analysis",
        "Build or reuse pySCENIC regulons and associate donor-level AUCell activity.",
        True,
        "cistarget",
        "analysis_regulon",
        ("preflight", "micropool", "infer_regulons", "aucell", "associate", "summarize"),
        ("overview", "regulons", "diagnostics"),
        10,
    ),
}


def get_plugin(value: AnalysisType | str) -> AnalysisPlugin:
    return PLUGINS[AnalysisType(value)]


def capabilities() -> list[dict[str, Any]]:
    return [plugin.describe() for plugin in PLUGINS.values()]
