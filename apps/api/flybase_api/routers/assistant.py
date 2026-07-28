"""Assistant API: a server-side OpenRouter agent with grounded read-only tools."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from ..auth import Principal, get_current_user
from ..config import load_settings
from ..db import get_session
from ..models.db_models import Dataset
from ..services.assistant_service import HistoryMessage, run_chat

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    dataset_id: str | None = None
    page: str | None = None
    history: list[HistoryMessage] = Field(default_factory=list, max_length=12)
    map_context: dict = Field(default_factory=dict)


@router.post("/chat")
async def chat(
    request: ChatRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Run one bounded co-scientist turn.

    The OpenRouter key stays on the API server. The model can request only the
    tools declared by ``assistant_service``; every tool result is returned to
    the UI for provenance and inspection.
    """

    if request.dataset_id:
        dataset = session.get(Dataset, request.dataset_id)
        if not dataset or dataset.project_id != principal.project_id or dataset.status == "archived":
            raise HTTPException(status_code=404, detail=f"dataset {request.dataset_id} not found")

    result = await run_chat(
        request.message.strip(),
        history=request.history,
        page=request.page,
        dataset_id=request.dataset_id,
        session=session,
        project_id=principal.project_id,
        user_id=principal.user_id,
        map_context=request.map_context,
        settings=load_settings(),
    )
    return {
        "message_id": f"assistant-{principal.user_id}-{id(request)}",
        **result,
        "suggestions": [
            "Explain this dataset's marker evidence",
            "What analysis workflows fit this dataset?",
        ],
        "context": {"page": request.page, "dataset_id": request.dataset_id},
    }
