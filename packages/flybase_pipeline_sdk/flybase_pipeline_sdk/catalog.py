"""Versioned, typed processing-module catalog.

The catalog is the single source of truth for the planner, API and generic web
form.  New processing capabilities are added here (or by registering another
``ProcessingModuleDefinition``), not by adding UI-specific branches.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from math import prod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from flybase_shared.enums import ExperienceMode, InputKind
from flybase_shared.schemas import ParameterChoice, ProcessingSection

CATALOG_VERSION = "processing_catalog_v1"
MAX_SWEEP_CANDIDATES = 12


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParameterDefinition(_Model):
    key: str
    label: str
    description: str = ""
    options: list[Any]
    default: Any
    sweepable: bool = False
    advanced: bool = False


class MethodDefinition(_Model):
    method_id: str
    label: str
    description: str
    stage_names: list[str]
    parameters: list[ParameterDefinition] = Field(default_factory=list)
    tool_id: str | None = None


class DiagnosticDefinition(_Model):
    key: str
    label: str
    kind: str = "plot_png"


class ProcessingModuleDefinition(_Model):
    module_id: str
    title: str
    description: str
    order: int
    required: bool = False
    scientific: bool = True
    applicable_input_kinds: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    methods: list[MethodDefinition]
    diagnostics: list[DiagnosticDefinition] = Field(default_factory=list)
    resource_profile: str = "medium_cpu"
    runner: str = "flybase_pipeline_sdk.cli:run-section"
    output_validator: str = "flybase_pipeline_sdk.ann_data_contracts:validate_checkpoint"
    artifact_collector: str = "flybase_pipeline_sdk.diagnostics:generate_section_diagnostics"
    recommendation_rule: str = "flybase_rules_v1"


class ToolCapability(_Model):
    tool_id: str
    available: bool
    executable: str | None = None
    version: str | None = None
    reason: str | None = None


def _p(key: str, label: str, options: list[Any], default: Any, *, sweep: bool = False,
       advanced: bool = False, description: str = "") -> ParameterDefinition:
    return ParameterDefinition(key=key, label=label, options=options, default=default,
                               sweepable=sweep, advanced=advanced, description=description)


MODULES: tuple[ProcessingModuleDefinition, ...] = (
    ProcessingModuleDefinition(
        module_id="input_validation", title="Input validation",
        description="Verify the input contract and preserve immutable provenance.", order=10,
        required=True, scientific=False,
        methods=[MethodDefinition(method_id="validate", label="Flybase validation",
                                  description="Structural and count-layer checks.",
                                  stage_names=["validate_input"])],
        diagnostics=[DiagnosticDefinition(key="input_summary", label="Input summary", kind="report_json")],
        resource_profile="small_cpu",
    ),
    ProcessingModuleDefinition(
        module_id="quantification", title="Quantification",
        description="Turn GEX FASTQs into raw and filtered feature-barcode matrices.", order=20,
        applicable_input_kinds=[InputKind.FASTQ_BUNDLE.value],
        depends_on=["input_validation"],
        methods=[MethodDefinition(
            method_id="cellranger", label="Cell Ranger count",
            description="10x Genomics GEX quantification, one task per GEM well.",
            stage_names=["cellranger_count"], tool_id="cellranger",
            parameters=[
                _p("expect_cells", "Expected cells", ["auto", 1000, 3000, 5000, 10000], "auto", sweep=True),
                _p("include_introns", "Include introns", ["auto", True, False], "auto"),
                _p("chemistry", "Chemistry", ["auto", "threeprime", "fiveprime"], "auto"),
                _p("create_bam", "Create BAM", [False, True], False, advanced=True),
            ],
        )],
        diagnostics=[
            DiagnosticDefinition(key="barcode_rank", label="Barcode-rank plot"),
            DiagnosticDefinition(key="cellranger_summary", label="Cell Ranger summary", kind="report_html"),
            DiagnosticDefinition(key="mapping_summary", label="Mapping and sequencing summary", kind="metrics_csv"),
        ], resource_profile="cellranger",
    ),
    ProcessingModuleDefinition(
        module_id="ambient_rna", title="Ambient RNA + empty droplets",
        description="Remove ambient/background RNA while retaining empty-droplet evidence.", order=30,
        applicable_input_kinds=[InputKind.FASTQ_BUNDLE.value, InputKind.CELLRANGER_H5.value],
        depends_on=["input_validation"],
        methods=[
            MethodDefinition(
                method_id="cellbender", label="CellBender remove-background",
                description="GPU variational background-removal model.",
                stage_names=["cellbender_remove_background"], tool_id="cellbender",
                parameters=[
                    _p("expected_cells", "Expected cells", ["auto", 1000, 3000, 5000, 10000], "auto", sweep=True),
                    _p("total_droplets_included", "Droplets included", ["auto", 10000, 25000, 50000], "auto", sweep=True),
                    _p("fpr", "False-positive rate", [0.01, 0.05, 0.1, 0.2], 0.01, sweep=True),
                    _p("model", "Model", ["full", "ambient", "simple"], "full", sweep=True, advanced=True),
                    _p("epochs", "Training epochs", [150, 300, 500], 150, sweep=True, advanced=True),
                ],
            ),
            MethodDefinition(method_id="skip", label="No ambient correction",
                             description="Continue with the Cell Ranger matrix.", stage_names=[]),
        ],
        diagnostics=[
            DiagnosticDefinition(key="ambient_before_after", label="Before/after barcode ranks"),
            DiagnosticDefinition(key="removed_counts", label="Removed-count distribution"),
            DiagnosticDefinition(key="cellbender_report", label="CellBender report", kind="report_pdf"),
        ], resource_profile="cellbender_gpu",
    ),
    ProcessingModuleDefinition(
        module_id="conversion", title="Internal count format",
        description="Convert 10x/CellBender matrices into the Flybase AnnData contract.", order=40,
        required=True, scientific=False,
        applicable_input_kinds=[InputKind.FASTQ_BUNDLE.value, InputKind.CELLRANGER_H5.value,
                                InputKind.CELLBENDER_H5.value],
        depends_on=["input_validation"],
        methods=[MethodDefinition(method_id="anndata", label="AnnData conversion",
                                  description="Preserve raw counts in layers['counts'].",
                                  stage_names=["convert_counts_to_h5ad"])],
        diagnostics=[DiagnosticDefinition(key="conversion_summary", label="Conversion summary", kind="report_json")],
    ),
    ProcessingModuleDefinition(
        module_id="quality_control", title="Quality control",
        description="Compute transparent cell/gene metrics and apply optional filtering.", order=50,
        depends_on=["input_validation"],
        methods=[MethodDefinition(
            method_id="scanpy_percentile", label="Scanpy percentile QC",
            description="Dataset-adaptive percentile thresholds plus organism-aware gene roles.",
            stage_names=["qc_metrics", "qc_filter"],
            parameters=[
                _p("counts_low_pct", "Low-count percentile", [0.5, 1.0, 2.0, 5.0], 2.0, sweep=True),
                _p("counts_high_pct", "High-count percentile", [95.0, 98.0, 99.0, 99.5], 98.0, sweep=True),
                _p("genes_low_pct", "Low-gene percentile", [0.5, 1.0, 2.0, 5.0], 2.0, sweep=True),
                _p("mt_pct_threshold", "Maximum mitochondrial %", [5.0, 10.0, 15.0, 20.0, 30.0], 20.0, sweep=True),
                _p("min_genes_floor", "Minimum detected genes", [100, 200, 300, 500], 200, sweep=True),
            ],
        )],
        diagnostics=[
            DiagnosticDefinition(key="qc_distributions", label="Pre/post QC distributions"),
            DiagnosticDefinition(key="qc_threshold_scatter", label="QC threshold scatterplots"),
            DiagnosticDefinition(key="cell_retention", label="Retained-cell summary", kind="metrics_json"),
        ],
    ),
    ProcessingModuleDefinition(
        module_id="doublet_detection", title="Doublet detection",
        description="Score likely doublets per sample with a selectable framework.", order=60,
        depends_on=["quality_control"],
        methods=[
            MethodDefinition(method_id="scrublet", label="Scrublet",
                             description="Local Python doublet detection.", stage_names=["doublet_detection"],
                             parameters=[
                                 _p("expected_doublet_rate", "Expected rate", ["auto", 0.04, 0.08, 0.12], "auto", sweep=True),
                                 _p("per_sample", "Run per sample", [True, False], True),
                             ]),
            MethodDefinition(method_id="scdblfinder", label="scDblFinder",
                             description="Bioconductor doublet detection.", stage_names=["doublet_detection"],
                             tool_id="rscript", parameters=[
                                 _p("expected_doublet_rate", "Expected rate", ["auto", 0.04, 0.08, 0.12], "auto", sweep=True),
                                 _p("per_sample", "Run per sample", [True, False], True),
                             ]),
            MethodDefinition(method_id="skip", label="Skip doublet detection",
                             description="Retain all cells.", stage_names=[]),
        ],
        diagnostics=[DiagnosticDefinition(key="doublet_scores", label="Doublet-score distribution"),
                     DiagnosticDefinition(key="doublet_rates", label="Doublet rates by sample")],
    ),
    ProcessingModuleDefinition(
        module_id="normalization_pca", title="Normalization, HVGs + PCA",
        description="Normalize counts, select informative genes and compute principal components.", order=70,
        depends_on=["quality_control"],
        methods=[MethodDefinition(
            method_id="scanpy_log1p", label="Scanpy log normalization",
            description="Normalize total, log1p, HVG selection and PCA.",
            stage_names=["normalization_hvg_pca"], parameters=[
                _p("target_sum", "Target library size", ["median", 10000, 100000], "median", sweep=True),
                _p("hvg_flavor", "HVG method", ["seurat_v3", "cell_ranger"], "seurat_v3", sweep=True),
                _p("n_hvgs", "Highly variable genes", [1000, 2000, 3000, 5000], 2000, sweep=True),
                _p("n_pcs", "Principal components", [15, 30, 50], 30, sweep=True),
            ],
        )],
        diagnostics=[DiagnosticDefinition(key="hvg_diagnostic", label="HVG diagnostic"),
                     DiagnosticDefinition(key="pca_elbow", label="PCA elbow"),
                     DiagnosticDefinition(key="pca_variance", label="Cumulative variance")],
    ),
    ProcessingModuleDefinition(
        module_id="batch_integration", title="Batch integration",
        description="Correct selected technical batch effects before neighborhood construction.", order=80,
        depends_on=["normalization_pca"],
        methods=[
            MethodDefinition(method_id="harmony", label="Harmony",
                             description="Integrate the PCA representation.", stage_names=["batch_integration"],
                             parameters=[
                                 _p("batch_key", "Batch column", ["none", "sample_id", "batch"], "none"),
                                 _p("harmony_theta", "Harmony theta", [0.0, 1.0, 2.0, 4.0, 8.0], 2.0, sweep=True),
                             ]),
            MethodDefinition(method_id="skip", label="No integration",
                             description="Use the unintegrated PCA basis.", stage_names=[]),
        ],
        diagnostics=[DiagnosticDefinition(key="batch_before_after", label="Batch embeddings before/after"),
                     DiagnosticDefinition(key="batch_mixing", label="Neighborhood mixing scores")],
    ),
    ProcessingModuleDefinition(
        module_id="clustering", title="Neighbors, clustering + embedding",
        description="Build the cell graph, Leiden clusters and UMAP.", order=90,
        depends_on=["normalization_pca"],
        methods=[MethodDefinition(
            method_id="leiden_umap", label="Leiden + UMAP",
            description="Scanpy neighborhood graph, Leiden grid and UMAP.",
            stage_names=["neighbors_clustering_umap"], parameters=[
                _p("n_neighbors", "Neighbors", [10, 15, 30, 50], 15, sweep=True),
                _p("neighbor_metric", "Distance metric", ["cosine", "euclidean"], "cosine", sweep=True),
                _p("leiden_resolutions", "Leiden grid", ["0.2,0.5,1.0", "0.5,1.0,1.5", "1.0,1.5,2.0"], "0.2,0.5,1.0", sweep=True),
                _p("umap_min_dist", "UMAP minimum distance", [0.05, 0.15, 0.3, 0.5], 0.15, sweep=True),
            ],
        )],
        diagnostics=[DiagnosticDefinition(key="umap_resolution_grid", label="UMAP resolution grid"),
                     DiagnosticDefinition(key="cluster_sizes", label="Cluster sizes"),
                     DiagnosticDefinition(key="cluster_stability", label="Stability and silhouette")],
        resource_profile="integration_xl",
    ),
    ProcessingModuleDefinition(
        module_id="annotation", title="Cell-type annotation",
        description="Assign evidence-backed cell labels from a marker panel.", order=100,
        depends_on=["clustering"],
        methods=[
            MethodDefinition(method_id="aucell", label="AUCell", description="Per-cell marker-set activity.",
                             stage_names=["marker_annotation", "annotation_confidence_report"],
                             parameters=[
                                 _p("annotation_cluster_key", "Cluster resolution", ["leiden_res0_2", "leiden_res0_5", "leiden_res1_0", "leiden_res1_5"], "leiden_res0_5", sweep=True),
                                 _p("confidence_threshold", "Confidence threshold", [0.05, 0.1, 0.2, 0.3], 0.1, sweep=True),
                             ]),
            MethodDefinition(method_id="ora", label="Over-representation analysis", description="Cluster marker enrichment.",
                             stage_names=["marker_annotation", "annotation_confidence_report"],
                             parameters=[_p("annotation_cluster_key", "Cluster resolution", ["leiden_res0_2", "leiden_res0_5", "leiden_res1_0", "leiden_res1_5"], "leiden_res0_5", sweep=True),
                                         _p("confidence_threshold", "Confidence threshold", [0.05, 0.1, 0.2, 0.3], 0.1, sweep=True)]),
            MethodDefinition(method_id="score_genes", label="Scanpy marker scoring", description="Dependency-light marker scoring.",
                             stage_names=["marker_annotation", "annotation_confidence_report"],
                             parameters=[_p("annotation_cluster_key", "Cluster resolution", ["leiden_res0_2", "leiden_res0_5", "leiden_res1_0", "leiden_res1_5"], "leiden_res0_5", sweep=True)]),
            MethodDefinition(method_id="skip", label="No annotation", description="Keep cluster labels only.", stage_names=[]),
        ],
        diagnostics=[DiagnosticDefinition(key="annotation_umap", label="Annotated UMAP"),
                     DiagnosticDefinition(key="annotation_confidence", label="Annotation confidence"),
                     DiagnosticDefinition(key="marker_heatmap", label="Marker heatmap and coverage")],
    ),
    ProcessingModuleDefinition(
        module_id="finalization", title="Outputs + registration",
        description="Validate analysis/viewer contracts and register the finished dataset.", order=110,
        required=True, scientific=False,
        methods=[MethodDefinition(method_id="flybase_outputs", label="Flybase outputs",
                                  description="Analysis H5AD, viewer H5AD and dataset registration.",
                                  stage_names=["analysis_h5ad_write", "viewer_prep", "register_dataset"])],
        diagnostics=[DiagnosticDefinition(key="cell_retention_flow", label="Cell-retention flow"),
                     DiagnosticDefinition(key="output_contract", label="Output contract", kind="report_json")],
    ),
)

MODULE_BY_ID = {m.module_id: m for m in MODULES}


def tool_capabilities() -> list[ToolCapability]:
    specs = {
        "cellranger": (os.environ.get("FLYBASE_CELLRANGER_BIN"), "cellranger"),
        "cellbender": (os.environ.get("FLYBASE_CELLBENDER_BIN"), "cellbender"),
        "rscript": (os.environ.get("FLYBASE_RSCRIPT_BIN"), "Rscript"),
    }
    out: list[ToolCapability] = []
    for tool_id, (configured, fallback) in specs.items():
        executable = configured or shutil.which(fallback)
        if not executable or not Path(executable).exists():
            out.append(ToolCapability(tool_id=tool_id, available=False,
                                      reason=f"Configure FLYBASE_{tool_id.upper()}_BIN"))
            continue
        version = None
        try:
            flag = "--version"
            result = subprocess.run([executable, flag], capture_output=True, text=True, timeout=5)
            version = (result.stdout or result.stderr).strip().splitlines()[0][:120]
        except Exception:  # noqa: BLE001 - availability is still useful
            version = "configured"
        out.append(ToolCapability(tool_id=tool_id, available=True,
                                  executable=str(Path(executable).resolve()), version=version))
    return out


def unavailable_method_reasons(sections: list[ProcessingSection]) -> list[str]:
    """Return deployment capability errors for enabled catalog selections."""
    capabilities = {item.tool_id: item for item in tool_capabilities()}
    errors: list[str] = []
    for section in sections:
        if not section.enabled or section.method_id == "skip":
            continue
        method = method_for(section)
        capability = capabilities.get(method.tool_id) if method.tool_id else None
        if capability and not capability.available:
            errors.append(
                f"{MODULE_BY_ID[section.module_id].title}: {method.label} is unavailable "
                f"({capability.reason})"
            )
    return errors


def is_applicable(module: ProcessingModuleDefinition, input_kind: str) -> bool:
    return not module.applicable_input_kinds or input_kind in module.applicable_input_kinds


def section_from_module(module: ProcessingModuleDefinition, *, mode: str, input_kind: str,
                        method_id: str | None = None) -> ProcessingSection:
    method = next((m for m in module.methods if m.method_id == method_id), module.methods[0])
    approval = "automatic" if mode == ExperienceMode.AUTOMATIC.value or not module.scientific else "pause"
    parameters = {p.key: ParameterChoice(mode="fixed", value=p.default) for p in method.parameters}
    return ProcessingSection(
        section_id=module.module_id, module_id=module.module_id, title=module.title,
        method_id=method.method_id, enabled=is_applicable(module, input_kind), required=module.required,
        approval_policy=approval, reason="required platform step" if module.required else "planner recommendation",
        parameters=parameters, expected_diagnostics=[d.key for d in module.diagnostics],
    )


def default_sections(*, mode: str, input_kind: str, needs_processing: bool = True,
                     needs_annotation: bool = True) -> list[ProcessingSection]:
    sections: list[ProcessingSection] = []
    for module in MODULES:
        applicable = is_applicable(module, input_kind)
        if mode == ExperienceMode.MANUAL.value and not module.required:
            continue
        if not applicable and module.module_id not in {"input_validation", "finalization"}:
            continue
        section = section_from_module(module, mode=mode, input_kind=input_kind)
        if not needs_processing and module.module_id in {
            "quality_control", "doublet_detection", "normalization_pca", "batch_integration", "clustering"
        }:
            section.enabled = False
            section.reason = "input already contains processed embeddings"
        if not needs_annotation and module.module_id == "annotation":
            section.enabled = False
            section.reason = "annotation not requested"
        if module.module_id == "ambient_rna" and input_kind == InputKind.CELLRANGER_H5.value:
            # The inspector/planner will disable this for filtered-only matrices.
            section.reason = "raw Cell Ranger matrix supports empty-droplet modeling"
        if mode == ExperienceMode.AUTOMATIC.value:
            # Small, auditable sweeps give the deterministic selector evidence
            # without turning automatic runs into unbounded searches.
            automatic_sweeps = {
                "ambient_rna": {"fpr": [0.01, 0.05]},
                "quality_control": {"mt_pct_threshold": [10.0, 20.0]},
                "clustering": {"leiden_resolutions": ["0.2,0.5,1.0", "0.5,1.0,1.5"]},
            }
            for key, values in automatic_sweeps.get(module.module_id, {}).items():
                if key in section.parameters:
                    section.parameters[key] = ParameterChoice(
                        mode="sweep", value=None, values=values
                    )
        sections.append(section)
    return sections


def method_for(section: ProcessingSection) -> MethodDefinition:
    module = MODULE_BY_ID[section.module_id]
    try:
        return next(m for m in module.methods if m.method_id == section.method_id)
    except StopIteration as exc:
        raise ValueError(f"unknown method {section.method_id!r} for {section.module_id}") from exc


def candidate_count(section: ProcessingSection) -> int:
    sizes = [len(choice.values) for choice in section.parameters.values()
             if choice.mode == "sweep" and choice.values]
    return prod(sizes) if sizes else 1


def validate_sections(sections: list[ProcessingSection], *, input_kind: str,
                      require_dependencies: bool = True) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    order = -1
    for section in sections:
        module = MODULE_BY_ID.get(section.module_id)
        if not module:
            errors.append(f"unknown module {section.module_id}")
            continue
        if module.order <= order:
            errors.append("sections must remain in canonical catalog order")
        order = module.order
        if section.module_id in seen:
            errors.append(f"duplicate section {section.module_id}")
        seen.add(section.module_id)
        if module.required and not section.enabled:
            errors.append(f"{module.title} is required")
        if section.enabled and not is_applicable(module, input_kind):
            errors.append(f"{module.title} is not applicable to {input_kind}")
        if section.enabled:
            if require_dependencies:
                for dep in module.depends_on:
                    if dep not in seen and dep not in {"quality_control", "normalization_pca", "clustering"}:
                        errors.append(f"{module.title} requires {dep}")
            try:
                method = method_for(section)
            except ValueError as exc:
                errors.append(str(exc)); continue
            defs = {p.key: p for p in method.parameters}
            for key, choice in section.parameters.items():
                definition = defs.get(key)
                if not definition:
                    errors.append(f"unknown parameter {section.module_id}.{key}")
                    continue
                values = choice.values if choice.mode == "sweep" else [choice.value]
                if choice.mode not in {"fixed", "sweep"}:
                    errors.append(f"invalid choice mode for {section.module_id}.{key}")
                if choice.mode == "sweep" and not definition.sweepable:
                    errors.append(f"{section.module_id}.{key} is not sweepable")
                if not values or any(v not in definition.options for v in values):
                    errors.append(f"invalid value for {section.module_id}.{key}")
            count = candidate_count(section)
            section.estimated_candidates = count
            if count > MAX_SWEEP_CANDIDATES:
                errors.append(f"{module.title} has {count} candidates; maximum is {MAX_SWEEP_CANDIDATES}")
    for required in ("input_validation", "finalization"):
        if required not in seen:
            errors.append(f"missing required section {required}")
    if (require_dependencies and input_kind == InputKind.FASTQ_BUNDLE.value
            and "conversion" in seen and "quantification" not in seen):
        errors.append("FASTQ conversion requires the quantification section")
    return errors


def catalog_payload(input_kind: str | None = None,
                    metadata_columns: list[str] | None = None) -> dict[str, Any]:
    kind = input_kind or InputKind.UNKNOWN.value
    metadata = list(dict.fromkeys(
        str(column) for column in (metadata_columns or [])
        if column and len(str(column)) <= 128
    ))[:100]
    caps = {c.tool_id: c for c in tool_capabilities()}
    modules = []
    for module in MODULES:
        item = module.model_dump(mode="json")
        item["applicable"] = is_applicable(module, kind)
        for method in item["methods"]:
            tool_id = method.get("tool_id")
            method["available"] = not tool_id or caps[tool_id].available
            method["unavailable_reason"] = caps[tool_id].reason if tool_id and not caps[tool_id].available else None
            for parameter in method["parameters"]:
                if module.module_id == "batch_integration" and parameter["key"] == "batch_key":
                    parameter["options"] = list(dict.fromkeys(["none", *metadata, *parameter["options"]]))
                if module.module_id == "annotation" and parameter["key"] == "annotation_cluster_key":
                    detected_clusters = [column for column in metadata if column.startswith("leiden")]
                    parameter["options"] = list(dict.fromkeys([*detected_clusters, *parameter["options"]]))
        modules.append(item)
    return {"catalog_version": CATALOG_VERSION, "max_sweep_candidates": MAX_SWEEP_CANDIDATES,
            "input_kind": kind, "metadata_columns": metadata,
            "modules": modules, "tools": [c.model_dump(mode="json") for c in caps.values()]}
