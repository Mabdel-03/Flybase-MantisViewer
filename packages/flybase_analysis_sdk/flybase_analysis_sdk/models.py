"""Public, serializable contracts for every analysis run.

The browser never sends formulas or executable text.  It sends these structured
objects; the worker is solely responsible for compiling validated model terms.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class AnalysisType(str, Enum):
    DEG = "deg"
    CELL_TYPE_PROPORTION = "cell_type_proportion"
    TF_ACTIVITY = "tf_activity"
    REGULON = "regulon"


class FieldRef(_Model):
    source: Literal["obs", "metadata"] = "obs"
    column: str = Field(min_length=1, max_length=200)


class DataMapping(_Model):
    count_source: str | None = "layers/counts"
    sample_key: str = Field(min_length=1, max_length=200)
    cell_type_key: str = Field(min_length=1, max_length=200)
    metadata_attachment_id: str | None = None
    metadata_key: str | None = None

    @model_validator(mode="after")
    def metadata_pair(self):
        if bool(self.metadata_attachment_id) != bool(self.metadata_key):
            raise ValueError("metadata_attachment_id and metadata_key must be supplied together")
        return self


class ContrastSpec(_Model):
    reference: str
    levels: list[str] = Field(default_factory=list, min_length=1)

    @model_validator(mode="after")
    def distinct_levels(self):
        if self.reference in self.levels:
            raise ValueError("contrast levels must differ from the reference")
        if len(self.levels) != len(set(self.levels)):
            raise ValueError("contrast levels must be unique")
        return self


class FilterSpec(_Model):
    field: FieldRef
    operator: Literal["eq", "not_eq", "in", "not_in", "gte", "lte", "between", "not_missing"]
    value: Any = None

    @model_validator(mode="after")
    def value_matches_operator(self):
        if self.operator == "not_missing":
            return self
        if self.operator in {"in", "not_in"} and (
            not isinstance(self.value, list) or not self.value
        ):
            raise ValueError(f"{self.operator} filter requires a nonempty value list")
        if self.operator == "between" and (
            not isinstance(self.value, list) or len(self.value) != 2
        ):
            raise ValueError("between filter requires exactly two values")
        if self.value is None or self.value == "":
            raise ValueError(f"{self.operator} filter requires a value")
        return self


class InteractionSpec(_Model):
    left: FieldRef
    right: FieldRef


class ModelSpec(_Model):
    variable: FieldRef
    variable_kind: Literal["auto", "continuous", "categorical"] = "auto"
    variable_transform: Literal["none", "zscore", "log1p"] = "none"
    contrast: ContrastSpec | None = None
    covariates: list[FieldRef] = Field(default_factory=list)
    categorical_references: dict[str, str] = Field(default_factory=dict)
    type_overrides: dict[str, Literal["continuous", "categorical"]] = Field(default_factory=dict)
    filters: list[FilterSpec] = Field(default_factory=list)
    stratify_by: FieldRef | None = None
    strata: list[str] = Field(default_factory=list)
    interactions: list[InteractionSpec] = Field(default_factory=list)
    selected_cell_types: list[str] = Field(default_factory=list)
    missing_policy: Literal["complete_case"] = "complete_case"
    scale_continuous_covariates: bool = True
    fdr_threshold: float = Field(default=0.05, gt=0, lt=1)

    @field_validator("covariates")
    @classmethod
    def unique_covariates(cls, value: list[FieldRef]) -> list[FieldRef]:
        keys = [(v.source, v.column) for v in value]
        if len(keys) != len(set(keys)):
            raise ValueError("covariates must be unique")
        return value

    @model_validator(mode="after")
    def coherent_terms(self):
        variable_key = (self.variable.source, self.variable.column)
        if variable_key in {(item.source, item.column) for item in self.covariates}:
            raise ValueError("the variable of interest cannot also be a covariate")
        cell_types = self.selected_cell_types
        if len(cell_types) != len(set(cell_types)):
            raise ValueError("selected cell types must be unique")
        interaction_keys = [
            tuple(
                sorted(
                    ((item.left.source, item.left.column), (item.right.source, item.right.column))
                )
            )
            for item in self.interactions
        ]
        if len(interaction_keys) != len(set(interaction_keys)):
            raise ValueError("interactions must be unique")
        return self


class DEGOptions(_Model):
    type: Literal["deg"] = "deg"
    min_cells_per_sample: int = Field(default=20, ge=1)
    min_samples_per_group: int = Field(default=3, ge=3)
    min_gene_total_count: int = Field(default=10, ge=0)


class ProportionOptions(_Model):
    type: Literal["cell_type_proportion"] = "cell_type_proportion"
    test_variability: bool = False
    min_samples: int = Field(default=20, ge=10)
    mcmc_seed: int = 42


class TFOptions(_Model):
    type: Literal["tf_activity"] = "tf_activity"
    resource_id: str | None = None
    method: Literal["mlm"] = "mlm"
    min_targets: int = Field(default=5, ge=3)
    min_samples: int = Field(default=5, ge=5)


class RegulonOptions(_Model):
    type: Literal["regulon"] = "regulon"
    mode: Literal["build", "reuse"] = "build"
    resource_id: str | None = None
    cache_id: str | None = None
    pool_size: int = Field(default=50, ge=10, le=1000)
    num_workers: int = Field(default=20, ge=1, le=64)
    min_samples: int = Field(default=10, ge=5)

    @model_validator(mode="after")
    def reuse_needs_cache(self):
        if self.mode == "reuse" and not self.cache_id:
            raise ValueError("cache_id is required when regulon mode is reuse")
        return self


AnalysisOptions = Annotated[
    DEGOptions | ProportionOptions | TFOptions | RegulonOptions,
    Field(discriminator="type"),
]


class AnalysisRunSpec(_Model):
    dataset_id: str
    analysis_type: AnalysisType
    name: str | None = Field(default=None, max_length=200)
    mapping: DataMapping
    model: ModelSpec
    options: AnalysisOptions

    @model_validator(mode="after")
    def matching_options(self):
        option_type = getattr(self.options, "type")
        if str(self.analysis_type) != str(option_type):
            raise ValueError("analysis_type must match options.type")
        return self


class CheckMessage(_Model):
    code: str
    message: str
    field: str | None = None


class PreflightReport(_Model):
    valid: bool = True
    errors: list[CheckMessage] = Field(default_factory=list)
    warnings: list[CheckMessage] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    stages: list[dict[str, Any]] = Field(default_factory=list)
    cache_hits: list[dict[str, Any]] = Field(default_factory=list)

    def error(self, code: str, message: str, field: str | None = None) -> None:
        self.valid = False
        self.errors.append(CheckMessage(code=code, message=message, field=field))

    def warn(self, code: str, message: str, field: str | None = None) -> None:
        self.warnings.append(CheckMessage(code=code, message=message, field=field))
