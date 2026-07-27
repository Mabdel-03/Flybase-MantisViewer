"""Safe structured model construction shared by preflight and workers."""

from __future__ import annotations

from typing import Any

from .models import AnalysisRunSpec, FieldRef


def field_name(ref: FieldRef) -> str:
    return f"{ref.source}:{ref.column}"


def model_fields(spec: AnalysisRunSpec) -> list[FieldRef]:
    fields = [spec.model.variable, *spec.model.covariates]
    if spec.model.stratify_by:
        fields.append(spec.model.stratify_by)
    fields.extend(item.field for item in spec.model.filters)
    fields.extend(ref for item in spec.model.interactions for ref in (item.left, item.right))
    unique: dict[str, FieldRef] = {}
    for field in fields:
        unique.setdefault(field_name(field), field)
    return list(unique.values())


def apply_filters(frame, spec: AnalysisRunSpec):
    """Apply only the supported structured filters; no expression evaluation."""
    import pandas as pd

    filtered = frame
    for item in spec.model.filters:
        column = filtered[field_name(item.field)]
        op, value = item.operator, item.value
        if op == "eq":
            keep = column.astype(str) == str(value)
        elif op == "not_eq":
            keep = column.astype(str) != str(value)
        elif op == "in":
            keep = column.astype(str).isin([str(v) for v in value])
        elif op == "not_in":
            keep = ~column.astype(str).isin([str(v) for v in value])
        elif op == "gte":
            keep = pd.to_numeric(column, errors="coerce") >= float(value)
        elif op == "lte":
            keep = pd.to_numeric(column, errors="coerce") <= float(value)
        elif op == "between":
            numeric = pd.to_numeric(column, errors="coerce")
            keep = numeric.between(float(value[0]), float(value[1]))
        else:
            keep = column.notna()
        filtered = filtered.loc[keep.fillna(False)]
    return filtered


def _field_kind(series, ref: FieldRef, spec: AnalysisRunSpec, *, variable: bool) -> str:
    import pandas as pd

    override = spec.model.type_overrides.get(field_name(ref))
    if override:
        return override
    if variable and spec.model.variable_kind != "auto":
        return spec.model.variable_kind
    return (
        "continuous"
        if pd.api.types.is_numeric_dtype(series) and series.nunique() > 5
        else "categorical"
    )


def build_design(sample_meta, spec: AnalysisRunSpec):
    """Compile validated fields into a full-rank numeric model matrix.

    The tested variable is always column one. Categorical variables are encoded
    as the selected comparison versus reference, and interaction terms are
    generated from validated main-effect columns.
    """
    import numpy as np
    import pandas as pd

    variable = spec.model.variable
    model_refs = [variable, *spec.model.covariates]
    allowed = {field_name(ref) for ref in model_refs}
    for interaction in spec.model.interactions:
        if (
            field_name(interaction.left) not in allowed
            or field_name(interaction.right) not in allowed
        ):
            raise ValueError("interaction fields must also be the variable or selected covariates")
        if field_name(interaction.left) == field_name(interaction.right):
            raise ValueError("an interaction requires two different fields")

    columns = [field_name(ref) for ref in model_refs]
    frame = sample_meta[columns].copy().dropna()
    if frame.empty:
        raise ValueError("no complete biological samples remain after filtering")
    kinds = {
        field_name(ref): _field_kind(frame[field_name(ref)], ref, spec, variable=ref == variable)
        for ref in model_refs
    }

    variable_key = field_name(variable)
    if kinds[variable_key] == "categorical":
        values = frame[variable_key].astype(str)
        categories = sorted(values.unique())
        reference = spec.model.contrast.reference if spec.model.contrast else categories[0]
        comparisons = (
            spec.model.contrast.levels
            if spec.model.contrast
            else [value for value in categories if value != reference]
        )
        tested = comparisons[0] if comparisons else None
        if reference not in categories or tested not in categories:
            raise ValueError("the selected categorical contrast is absent after filtering")
        frame = frame.loc[values.isin([reference, tested])]
        effect_label = f"{tested} vs {reference}"
    else:
        reference = tested = None
        effect_label = variable.column

    encoded: dict[str, tuple[Any, list[str]]] = {}
    for ref in model_refs:
        key = field_name(ref)
        series = frame[key]
        if kinds[key] == "continuous":
            values = pd.to_numeric(series, errors="coerce").to_numpy(float)
            if ref == variable and spec.model.variable_transform == "log1p":
                if np.any(values < -1):
                    raise ValueError(
                        "log1p transformation requires values greater than or equal to -1"
                    )
                values = np.log1p(values)
            should_scale = (ref == variable and spec.model.variable_transform == "zscore") or (
                ref != variable and spec.model.scale_continuous_covariates
            )
            if should_scale:
                sd = np.nanstd(values, ddof=1)
                values = (values - np.nanmean(values)) / sd if sd else values * 0
            encoded[key] = (values[:, None], ["variable" if ref == variable else key])
        elif ref == variable:
            values = (series.astype(str) == tested).astype(float).to_numpy()
            encoded[key] = (values[:, None], ["variable"])
        else:
            categories = sorted(series.astype(str).unique())
            category_reference = spec.model.categorical_references.get(key)
            category_reference = (
                category_reference if category_reference in categories else categories[0]
            )
            arrays = [
                (series.astype(str) == category).astype(float).to_numpy()
                for category in categories
                if category != category_reference
            ]
            names = [
                f"{key}={category}" for category in categories if category != category_reference
            ]
            encoded[key] = (np.column_stack(arrays) if arrays else np.empty((len(frame), 0)), names)

    pieces = [np.ones((len(frame), 1)), encoded[variable_key][0]]
    names = ["intercept", *encoded[variable_key][1]]
    for covariate in spec.model.covariates:
        matrix, term_names = encoded[field_name(covariate)]
        pieces.append(matrix)
        names.extend(term_names)
    for interaction in spec.model.interactions:
        left, right = encoded[field_name(interaction.left)], encoded[field_name(interaction.right)]
        products, product_names = [], []
        for left_index, left_name in enumerate(left[1]):
            for right_index, right_name in enumerate(right[1]):
                products.append(left[0][:, left_index] * right[0][:, right_index])
                product_names.append(f"{left_name}:{right_name}")
        if not products:
            raise ValueError("interaction has no estimable non-reference columns")
        pieces.append(np.column_stack(products))
        names.extend(product_names)

    design = np.column_stack(pieces)
    finite = np.isfinite(design).all(axis=1)
    frame, design = frame.iloc[np.flatnonzero(finite)], design[finite]
    if not len(frame):
        raise ValueError("no complete biological samples remain after numeric conversion")
    if design.shape[0] <= design.shape[1]:
        raise ValueError("model has too few samples for the requested terms")
    if np.linalg.matrix_rank(design) < design.shape[1]:
        raise ValueError("model design is rank deficient after filtering")
    return frame, design, 1, effect_label, names
