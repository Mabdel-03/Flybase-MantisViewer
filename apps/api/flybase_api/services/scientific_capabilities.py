"""Research capability registry used by the co-scientist and UI.

This registry deliberately separates what the product can compute today from
what it can only recommend. A research assistant must never turn a planned
workflow into a claimed result just because the topic is biologically familiar.
"""

from __future__ import annotations

from typing import Any


CAPABILITIES: list[dict[str, Any]] = [
    {
        "id": "dataset_readiness",
        "title": "Dataset readiness audit",
        "status": "implemented",
        "evidence": "matrix accessibility, count layers, annotations, sample metadata, and basic warnings",
        "requires": ["registered dataset"],
    },
    {
        "id": "cell_identity",
        "title": "Cell identity and marker evidence",
        "status": "implemented",
        "evidence": "dataset markers, cell-type counts, fuzzy-resolved annotations, and FlyBase grounding",
        "requires": ["cell matrix", "annotation or clustering column"],
    },
    {
        "id": "gene_expression",
        "title": "Gene expression, coexpression, and similar patterns",
        "status": "implemented",
        "evidence": "per-cell and grouped expression statistics from the H5AD",
        "requires": ["registered H5AD"],
    },
    {
        "id": "composition",
        "title": "Cell-type composition",
        "status": "implemented",
        "evidence": "observed counts and percentages; inferential comparison requires replicates",
        "requires": ["cell-type annotation"],
    },
    {
        "id": "differential_expression",
        "title": "Differential expression",
        "status": "implemented",
        "evidence": "analysis run with preflight and stored results",
        "requires": ["counts or compatible expression", "group/condition", "sample or donor for inferential claims"],
    },
    {
        "id": "pathways",
        "title": "Pathway and gene-program interpretation",
        "status": "partial",
        "evidence": "gene expression, saved gene bags, and available analysis resources",
        "requires": ["versioned gene-set resource for formal enrichment/activity"],
    },
    {
        "id": "tf_regulons",
        "title": "TF activity and regulons",
        "status": "partial",
        "evidence": "analysis jobs when a compatible TF network resource is registered",
        "requires": ["organism-matched TF network or regulon resource"],
    },
    {
        "id": "communication",
        "title": "Cell-cell communication",
        "status": "partial",
        "evidence": "candidate ligand-receptor references plus measured expression where available",
        "requires": ["versioned ligand-receptor resource", "sender/receiver populations", "replication for testing"],
    },
    {
        "id": "trajectory",
        "title": "Trajectory and pseudotime",
        "status": "partial",
        "evidence": "existing pseudotime artifacts or bounded Scanpy diffusion pseudotime with explicit root",
        "requires": ["root/lineage specification", "replicate-aware validation for publication claims"],
    },
    {
        "id": "multi_sample",
        "title": "Multi-sample and condition comparison",
        "status": "implemented",
        "evidence": "donor-aware analysis specifications and stored run artifacts",
        "requires": ["sample/donor and condition metadata"],
    },
]


def list_capabilities() -> list[dict[str, Any]]:
    return [dict(item) for item in CAPABILITIES]
