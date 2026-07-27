"""Return types for the top-level SDK functions (Build_Plan §9.1).

These are the objects ``inspect_upload`` / ``validate_marker_file`` /
``map_markers_to_var`` return. They are Pydantic models so the API can serialize
them straight to JSON responses and the future chatbot tool layer can validate
them, and they stay independent of the heavy single-cell stack.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from flybase_shared.enums import Assay, ExperienceMode, GeneIdNamespace, InputKind, Organism


class _Model(BaseModel):
    model_config = ConfigDict(use_enum_values=True, extra="forbid")


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------
class DetectedFile(_Model):
    relative_path: str
    kind_guess: str  # fastq_r1|fastq_r2|cellranger_h5|cellbender_h5|h5ad|marker_file|sample_sheet|unknown
    size_bytes: int
    detail: dict = Field(default_factory=dict)  # e.g. h5ad shape/obsm/layers


class UploadInspection(_Model):
    upload_dir: str
    input_kind: InputKind = InputKind.UNKNOWN
    organism_guess: Organism = Organism.UNKNOWN
    assay_guess: Assay = Assay.UNKNOWN
    detected_files: list[DetectedFile] = Field(default_factory=list)
    # Fields the user must supply before a plan can be created.
    requires_user_fields: list[str] = Field(default_factory=list)
    needs_cellranger: bool = False
    needs_cellbender: bool = False
    needs_processing: bool = True
    needs_annotation: bool = True
    # h5ad specifics surfaced to the UI (count-layer candidates, embeddings…).
    count_layer_candidates: list[str] = Field(default_factory=list)
    embeddings: list[str] = Field(default_factory=list)
    n_obs: int | None = None
    n_vars: int | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


# ---------------------------------------------------------------------------
# Markers
# ---------------------------------------------------------------------------
class MarkerRowError(_Model):
    row: int
    problem: str


class MarkerValidationReport(_Model):
    path: str
    valid: bool = False
    organism: Organism = Organism.UNKNOWN
    gene_id_namespace: GeneIdNamespace = GeneIdNamespace.SYMBOL
    columns: list[str] = Field(default_factory=list)
    n_cell_types: int = 0
    n_markers: int = 0  # distinct (cell_type, gene) pairs after dedup
    cell_types: list[str] = Field(default_factory=list)
    row_errors: list[MarkerRowError] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Gene mapping (Build_Plan §7.3)
# ---------------------------------------------------------------------------
class GeneMappingReport(_Model):
    n_markers_total: int = 0
    n_markers_mapped: int = 0
    n_markers_unmapped: int = 0
    unmapped_genes: list[str] = Field(default_factory=list)
    ambiguous_genes: list[str] = Field(default_factory=list)
    mapping_strategy_used: str = "none"

    @property
    def mapped_fraction(self) -> float:
        return self.n_markers_mapped / self.n_markers_total if self.n_markers_total else 0.0


# ---------------------------------------------------------------------------
# Planning inputs (Build_Plan §12.6 create-plan request options)
# ---------------------------------------------------------------------------
class ProcessingOptions(_Model):
    preset_id: str = "custom"
    experience_mode: ExperienceMode = ExperienceMode.AUTOMATIC
    organism: Organism | None = None
    assay: Assay | None = None
    reference_id: str | None = None
    marker_file_id: str | None = None
    count_layer: str | None = None
    # "auto" | True | False — CellBender only where a raw matrix exists.
    run_cellbender: str = "auto"
    run_doublet_detection: bool = True
    run_annotation: bool = True
    integration_batch_key: str | None = None
    pc_selection_mode: str = "auto_with_review"
    cluster_resolution_mode: str = "auto_with_review"
    # Allow proceeding despite a low marker-mapping fraction (§7.3 override).
    allow_low_marker_mapping: bool = False
    # Per-run overrides deep-merged over the preset.
    overrides: dict = Field(default_factory=dict)
