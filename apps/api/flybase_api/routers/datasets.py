"""Dataset registry endpoints (Build_Plan §12.9, §17.1) — registry-driven."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import Session

from flybase_shared.schemas import Dataset as DatasetSchema

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import Dataset
from ..services import dataset_service
from ..services import metadata_service

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


class RegisterDatasetRequest(BaseModel):
    name: str
    organism: str
    assay: str = "unknown"
    viewer_h5ad_path: str
    analysis_h5ad_path: str | None = None
    sidecar_dir: str | None = None
    default_color: str | None = "cell_type"
    n_obs: int = 0
    n_vars: int = 0
    obs_columns: list[str] = []


@router.get("", response_model=list[DatasetSchema])
def list_datasets(
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    rows = dataset_service.list_datasets(session, principal.project_id)
    result: list[DatasetSchema] = []
    for row in rows:
        dataset_service.ensure_analysis_profile(session, row)
        # Profile backfills commit their transaction and expire other ORM rows,
        # so materialize each response while the refreshed row is still loaded.
        payload = row.model_dump()
        payload["analysis_profile"] = dataset_service.public_analysis_profile(row.analysis_profile)
        result.append(DatasetSchema.model_validate(payload))
    return result


@router.get("/{dataset_id}", response_model=DatasetSchema)
def get_dataset(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    dataset_service.ensure_analysis_profile(session, ds)
    payload = ds.model_dump()
    payload["analysis_profile"] = dataset_service.public_analysis_profile(ds.analysis_profile)
    return DatasetSchema.model_validate(payload)


@router.get("/{dataset_id}/analysis-profile")
def analysis_profile(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    return dataset_service.public_analysis_profile(
        dataset_service.ensure_analysis_profile(session, ds)
    )


@router.get("/{dataset_id}/metadata")
def list_metadata(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    return [
        metadata_service.public_payload(row)
        for row in metadata_service.list_attachments(session, dataset_id, principal.project_id)
    ]


@router.post("/{dataset_id}/metadata")
def attach_metadata(
    dataset_id: str,
    key_column: str = Form(...),
    local_path: str | None = Form(None),
    file: UploadFile | None = File(None),
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    try:
        row = metadata_service.create_attachment(
            session,
            dataset=ds,
            project_id=principal.project_id,
            user_id=principal.user_id,
            key_column=key_column,
            upload=file,
            local_path=local_path,
        )
        return metadata_service.public_payload(row)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/register", response_model=DatasetSchema)
def register(
    req: RegisterDatasetRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = dataset_service.register_dataset(
        session,
        project_id=principal.project_id,
        name=req.name,
        organism=req.organism,
        assay=req.assay,
        viewer_h5ad_path=req.viewer_h5ad_path,
        analysis_h5ad_path=req.analysis_h5ad_path,
        sidecar_dir=req.sidecar_dir,
        default_color=req.default_color,
        n_obs=req.n_obs,
        n_vars=req.n_vars,
        obs_columns=req.obs_columns,
    )
    payload = ds.model_dump()
    payload["analysis_profile"] = dataset_service.public_analysis_profile(ds.analysis_profile)
    return DatasetSchema.model_validate(payload)


@router.post("/{dataset_id}/archive")
def archive(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    ds.status = "archived"
    session.add(ds)
    session.commit()
    return {"dataset_id": dataset_id, "status": "archived"}
