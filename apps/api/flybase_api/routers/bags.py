"""Reusable gene bags for the interpretation workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..auth import Principal, get_current_user
from ..db import get_session
from ..models.db_models import Dataset, GeneBag

router = APIRouter(prefix="/api/bags", tags=["bags"])


class GeneBagRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    genes: list[str] = Field(min_length=1, max_length=5000)
    dataset_id: str | None = None
    source: str = Field(default="manual", max_length=40)
    metadata: dict = Field(default_factory=dict)


def _payload(row: GeneBag) -> dict:
    return {
        "gene_bag_id": row.gene_bag_id,
        "project_id": row.project_id,
        "dataset_id": row.dataset_id,
        "name": row.name,
        "description": row.description,
        "genes": row.genes,
        "source": row.source,
        "metadata": row.metadata_json,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def _check_dataset(session: Session, dataset_id: str | None, project_id: str) -> None:
    if not dataset_id:
        return
    dataset = session.get(Dataset, dataset_id)
    if not dataset or dataset.project_id != project_id or dataset.status == "archived":
        raise HTTPException(status_code=404, detail=f"dataset {dataset_id} not found")


@router.get("")
def list_bags(
    dataset_id: str | None = None,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    statement = select(GeneBag).where(GeneBag.project_id == principal.project_id)
    if dataset_id:
        statement = statement.where(GeneBag.dataset_id == dataset_id)
    rows = session.exec(statement.order_by(GeneBag.created_at.desc())).all()
    return [_payload(row) for row in rows]


@router.get("/{bag_id}")
def get_bag(
    bag_id: str,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = session.get(GeneBag, bag_id)
    if not row or row.project_id != principal.project_id:
        raise HTTPException(status_code=404, detail=f"gene bag {bag_id} not found")
    return _payload(row)


@router.post("")
def create_bag(
    request: GeneBagRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _check_dataset(session, request.dataset_id, principal.project_id)
    genes = list(dict.fromkeys(gene.strip() for gene in request.genes if gene.strip()))
    if not genes:
        raise HTTPException(status_code=422, detail="genes must contain at least one non-empty symbol or ID")
    row = GeneBag(
        gene_bag_id=new_id("gene_bag"),
        project_id=principal.project_id,
        dataset_id=request.dataset_id,
        name=request.name.strip(),
        description=request.description.strip(),
        genes=genes,
        source=request.source,
        metadata_json=request.metadata,
        created_by=principal.user_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return _payload(row)
