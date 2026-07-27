"""Design-level preflight checks and deterministic cache fingerprints."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .models import AnalysisRunSpec, FieldRef, PreflightReport
from .modeling import apply_filters, build_design, field_name, model_fields
from .plugins import get_plugin
from .profiling import read_metadata_frame, read_obs_frame


def canonical_spec(spec: AnalysisRunSpec) -> dict[str, Any]:
    return spec.model_dump(mode="json", exclude_none=True)


def spec_fingerprint(spec: AnalysisRunSpec, dataset_fingerprint: str) -> str:
    payload = {"dataset": dataset_fingerprint, "spec": canonical_spec(spec)}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def feature_cache_key(
    spec: AnalysisRunSpec,
    dataset_fingerprint: str,
    *,
    resource_checksum: str | None = None,
    sdk_version: str = "0.1.0",
) -> str:
    """Fingerprint phenotype-independent work, intentionally excluding model terms."""
    payload = {
        "dataset": dataset_fingerprint,
        "analysis_type": str(spec.analysis_type),
        "mapping": spec.mapping.model_dump(mode="json"),
        "cell_types": sorted(spec.model.selected_cell_types),
        "stratify_by": spec.model.stratify_by.model_dump(mode="json")
        if spec.model.stratify_by
        else None,
        "strata": sorted(spec.model.strata),
        "options": spec.options.model_dump(mode="json"),
        "resource": resource_checksum,
        "sdk": sdk_version,
    }
    # Keep only phenotype-independent method settings. Association thresholds,
    # worker counts and an explicit reuse pointer do not change cached features.
    for key in (
        "cache_id",
        "resource_id",
        "min_samples",
        "min_samples_per_group",
        "num_workers",
        "mode",
    ):
        payload["options"].pop(key, None)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _field_key(field: FieldRef) -> str:
    return field_name(field)


def design_preflight(
    spec: AnalysisRunSpec,
    profile: dict[str, Any],
    *,
    h5ad_path: str | Path,
    metadata_path: str | Path | None = None,
    metadata_profile: dict[str, Any] | None = None,
) -> PreflightReport:
    report = get_plugin(spec.analysis_type).preflight(spec, profile)
    needed_obs = {spec.mapping.sample_key, spec.mapping.cell_type_key}
    refs = model_fields(spec)
    needed_obs.update(ref.column for ref in refs if ref.source == "obs")

    try:
        obs = read_obs_frame(h5ad_path, sorted(needed_obs))
    except Exception as exc:  # noqa: BLE001
        report.error("obs_read_failed", f"Could not inspect H5AD metadata: {exc}")
        return report

    sample_key = spec.mapping.sample_key
    obs[sample_key] = obs[sample_key].astype("string")
    if obs[sample_key].isna().any() or (obs[sample_key].str.strip() == "").any():
        report.error("missing_sample_ids", "The selected sample key contains missing values")

    sample_frame = obs[[sample_key]].drop_duplicates().set_index(sample_key)
    for ref in refs:
        if ref.source != "obs":
            continue
        if ref.column == sample_key:
            sample_frame[_field_key(ref)] = sample_frame.index.astype(str)
            continue
        values_per_sample = obs.groupby(sample_key, dropna=False)[ref.column].nunique(dropna=False)
        inconsistent = int((values_per_sample > 1).sum())
        if inconsistent:
            report.error(
                "non_invariant_sample_metadata",
                f"{ref.column!r} has multiple values within {inconsistent} samples",
                _field_key(ref),
            )
        sample_frame[_field_key(ref)] = obs.groupby(sample_key, dropna=False)[ref.column].first()

    if any(ref.source == "metadata" for ref in refs):
        if not metadata_path or not metadata_profile:
            report.error(
                "metadata_missing",
                "The model uses attached metadata but no attachment was selected",
            )
        else:
            meta = read_metadata_frame(metadata_path)
            meta_key = spec.mapping.metadata_key or metadata_profile.get("key")
            if not meta_key or meta_key not in meta:
                report.error(
                    "metadata_key_missing", "The selected metadata join key is unavailable"
                )
            else:
                meta[meta_key] = meta[meta_key].astype("string")
                meta = meta.set_index(meta_key)
                matched = sample_frame.index.isin(meta.index)
                report.summary["metadata_matched_samples"] = int(matched.sum())
                report.summary["metadata_unmatched_samples"] = int((~matched).sum())
                if not matched.any():
                    report.error(
                        "metadata_join_failed", "No H5AD sample IDs matched the metadata table"
                    )
                elif (~matched).any():
                    report.warn(
                        "metadata_partial_join",
                        f"{int((~matched).sum())} samples have no metadata match",
                    )
                for ref in refs:
                    if ref.source != "metadata":
                        continue
                    if ref.column not in meta.columns:
                        report.error(
                            "metadata_field_missing",
                            f"Metadata field {ref.column!r} is missing",
                            _field_key(ref),
                        )
                    else:
                        sample_frame[_field_key(ref)] = meta[ref.column].reindex(sample_frame.index)

    if report.errors:
        return report

    try:
        filtered_samples = apply_filters(sample_frame, spec)
        complete, _, _, _, design_names = build_design(filtered_samples, spec)
    except (TypeError, ValueError) as exc:
        report.error("invalid_design", str(exc), "model")
        return report
    report.summary["complete_samples"] = int(len(complete))
    report.summary["dropped_samples"] = int(len(sample_frame) - len(complete))
    report.summary["design_columns"] = design_names
    if len(complete) < len(sample_frame):
        report.warn(
            "complete_case_samples_dropped",
            f"{len(sample_frame) - len(complete)} samples will be excluded by filters, contrasts, or missing values",
        )

    # Basic condition and task checks that can be answered from obs alone.
    selected = spec.model.selected_cell_types
    observed_cell_types = set(obs[spec.mapping.cell_type_key].dropna().astype(str))
    missing_ct = sorted(set(selected) - observed_cell_types)
    if missing_ct:
        report.error("empty_cell_types", f"Selected cell types are absent: {', '.join(missing_ct)}")
    cell_types = selected or sorted(observed_cell_types)
    report.summary["selected_cell_types"] = len(cell_types)
    report.summary["complete_samples_estimate"] = int(len(complete))
    report.summary["task_count"] = (
        1
        if str(spec.analysis_type) == "cell_type_proportion"
        else max(1, len(cell_types)) * max(1, len(spec.model.strata))
    )

    # Validate every cell-type × stratum task against the same complete samples
    # that execution will use. This catches empty array tasks and pseudo-replicate
    # designs before Slurm submission.
    if str(spec.analysis_type) != "cell_type_proportion":
        complete_context = filtered_samples.loc[complete.index]
        if spec.model.stratify_by:
            stratum_key = _field_key(spec.model.stratify_by)
            strata = spec.model.strata or sorted(
                complete_context[stratum_key].dropna().astype(str).unique()
            )
        else:
            stratum_key, strata = None, ["all"]
        report.summary["task_count"] = max(1, len(cell_types) * len(strata))
        min_cells = int(getattr(spec.options, "min_cells_per_sample", 1))
        if (
            str(spec.analysis_type) == "regulon"
            and getattr(spec.options, "mode", "build") == "build"
        ):
            min_cells = int(spec.options.pool_size)
        min_total = int(
            getattr(spec.options, "min_samples", get_plugin(spec.analysis_type).min_samples)
        )
        variable_key = _field_key(spec.model.variable)
        categorical = spec.model.variable_kind == "categorical" or (
            spec.model.variable_kind == "auto" and complete[variable_key].nunique() <= 5
        )
        for cell_type in cell_types:
            for stratum in strata:
                eligible = complete_context.index
                if stratum_key:
                    eligible = complete_context.index[
                        complete_context[stratum_key].astype(str) == str(stratum)
                    ]
                cells = obs.loc[
                    (obs[spec.mapping.cell_type_key].astype(str) == str(cell_type))
                    & obs[sample_key].isin(eligible),
                    sample_key,
                ].value_counts()
                donors = cells.index[cells >= min_cells]
                label = f"{cell_type} / {stratum}"
                if not len(donors):
                    report.error(
                        "empty_task", f"{label} has no samples with at least {min_cells} cells"
                    )
                    continue
                if len(donors) < min_total:
                    report.error(
                        "insufficient_replicates",
                        f"{label} has {len(donors)} eligible samples; {min_total} are required",
                    )
                if categorical:
                    contrast = spec.model.contrast
                    levels = (
                        [contrast.reference, contrast.levels[0]]
                        if contrast
                        else sorted(complete.loc[donors, variable_key].astype(str).unique())[:2]
                    )
                    minimum = int(getattr(spec.options, "min_samples_per_group", 2))
                    for level in levels:
                        count = int(
                            (complete.loc[donors, variable_key].astype(str) == str(level)).sum()
                        )
                        if count < minimum:
                            report.error(
                                "insufficient_replicates",
                                f"{label} has {count} {level!r} samples; {minimum} are required",
                            )
    else:
        complete_context = filtered_samples.loc[complete.index]
        if spec.model.stratify_by:
            stratum_key = _field_key(spec.model.stratify_by)
            strata = spec.model.strata or sorted(
                complete_context[stratum_key].dropna().astype(str).unique()
            )
        else:
            stratum_key, strata = None, ["all"]
        minimum = int(getattr(spec.options, "min_samples", 20))
        variable_key = _field_key(spec.model.variable)
        categorical = spec.model.variable_kind == "categorical" or (
            spec.model.variable_kind == "auto" and complete[variable_key].nunique() <= 5
        )
        for stratum in strata:
            eligible = (
                complete_context.index
                if stratum_key is None
                else complete_context.index[
                    complete_context[stratum_key].astype(str) == str(stratum)
                ]
            )
            totals = obs.loc[obs[sample_key].isin(eligible)].groupby(sample_key).size()
            if int((totals > 0).sum()) < minimum:
                report.error(
                    "insufficient_replicates",
                    f"Composition stratum {stratum!r} has fewer than {minimum} complete samples",
                )
            if categorical:
                contrast = spec.model.contrast
                levels = (
                    [contrast.reference, contrast.levels[0]]
                    if contrast
                    else sorted(complete.loc[eligible, variable_key].astype(str).unique())[:2]
                )
                for level in levels:
                    count = int(
                        (complete.loc[eligible, variable_key].astype(str) == str(level)).sum()
                    )
                    if count < 3:
                        report.error(
                            "insufficient_replicates",
                            f"Composition stratum {stratum!r} has {count} {level!r} samples; 3 are required",
                        )
    report.summary["spec_fingerprint"] = spec_fingerprint(
        spec, profile.get("fingerprint", "unknown")
    )
    return report
