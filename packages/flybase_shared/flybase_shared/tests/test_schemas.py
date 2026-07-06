"""Core object model round-trips + id/enum sanity (Step-1 exit criteria)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from flybase_shared.enums import JobStatus, Organism
from flybase_shared.ids import PREFIXES, new_id
from flybase_shared.schemas import CORE_MODELS, Dataset, ProcessingJob

NOW = datetime(2026, 7, 6, tzinfo=timezone.utc)


def test_every_core_object_has_a_model():
    # Build_Plan §5 objects (minus the plan sub-objects folded into ProcessingPlan).
    expected = {
        "project", "upload", "upload_file", "dataset_input", "reference",
        "marker_file", "processing_plan", "processing_job", "job_event",
        "artifact", "dataset", "viewer_session",
    }
    assert expected <= set(CORE_MODELS)


def test_dataset_roundtrips():
    ds = Dataset(
        dataset_id=new_id("dataset"),
        project_id=new_id("project"),
        name="Annotated fly dataset v1",
        organism=Organism.DROSOPHILA,
        assay="single_nucleus_rna",
        n_obs=100,
        n_vars=2000,
        obs_columns=["sample_id", "cell_type"],
        created_at=NOW,
    )
    again = Dataset.model_validate_json(ds.model_dump_json())
    assert again == ds
    assert again.organism == "drosophila"  # use_enum_values -> serializes as str


def test_invalid_status_rejected():
    with pytest.raises(Exception):
        ProcessingJob(
            processing_job_id=new_id("processing_job"),
            processing_plan_id=new_id("processing_plan"),
            project_id=new_id("project"),
            status="not_a_real_status",
            submitted_by=new_id("user"),
            created_at=NOW,
        )


def test_valid_status_accepted():
    job = ProcessingJob(
        processing_job_id=new_id("processing_job"),
        processing_plan_id=new_id("processing_plan"),
        project_id=new_id("project"),
        status=JobStatus.WAITING_FOR_DECISION,
        submitted_by=new_id("user"),
        created_at=NOW,
    )
    assert job.status == "waiting_for_decision"


def test_ids_are_prefixed_and_unique():
    ids = {new_id("project") for _ in range(1000)}
    assert len(ids) == 1000  # no collisions
    for i in ids:
        assert i.startswith("proj_")
        assert len(i) == len("proj_") + 26  # prefix + 26-char ULID
    for kind, prefix in PREFIXES.items():
        assert new_id(kind).startswith(prefix + "_")


def test_unknown_id_kind_raises():
    with pytest.raises(KeyError):
        new_id("nonsense")
