"""Reference registry endpoints (Build_Plan §12.4 — list/get for MVP)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from flybase_shared.schemas import ReferenceGenome as RefSchema

from ..db import get_session
from ..models.db_models import ReferenceGenome

router = APIRouter(prefix="/api/references", tags=["references"])


@router.get("", response_model=list[RefSchema])
def list_references(active_only: bool = True, session: Session = Depends(get_session)):
    stmt = select(ReferenceGenome)
    if active_only:
        stmt = stmt.where(ReferenceGenome.active == True)  # noqa: E712
    return [RefSchema.model_validate(r.model_dump()) for r in session.exec(stmt).all()]


@router.get("/{reference_id}", response_model=RefSchema)
def get_reference(reference_id: str, session: Session = Depends(get_session)):
    ref = session.get(ReferenceGenome, reference_id)
    if not ref:
        raise HTTPException(status_code=404, detail=f"reference {reference_id} not found")
    return RefSchema.model_validate(ref.model_dump())
