"""Dataset registry endpoints (Build_Plan §12.9, §17.1) — registry-driven."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from flybase_shared.schemas import Dataset as DatasetSchema

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import Dataset
from ..services import dataset_service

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
    return [DatasetSchema.model_validate(r.model_dump()) for r in rows]


@router.get("/{dataset_id}", response_model=DatasetSchema)
def get_dataset(
    dataset_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    ds = session.get(Dataset, dataset_id)
    if not ds or ds.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")
    return DatasetSchema.model_validate(ds.model_dump())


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
    return DatasetSchema.model_validate(ds.model_dump())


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
