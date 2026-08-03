"""Assistant API: a server-side OpenRouter agent with grounded read-only tools."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session
from starlette.responses import StreamingResponse

from ..auth import Principal, get_current_user
from ..config import load_settings
from ..db import get_session
from ..models.db_models import Dataset
from ..services.assistant_service import HistoryMessage, resolve_approval, run_chat

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    dataset_id: str | None = None
    page: str | None = None
    history: list[HistoryMessage] = Field(default_factory=list, max_length=12)
    map_context: dict = Field(default_factory=dict)
    agent_mode: str = Field(default="auto", pattern="^(auto|in_loop)$")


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
        agent_mode=request.agent_mode,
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


class ApprovalRequest(BaseModel):
    approval_id: str = Field(min_length=12, max_length=200)
    approved: bool


@router.post("/approve")
async def approve(
    request: ApprovalRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    return await resolve_approval(
        request.approval_id,
        approved=request.approved,
        session=session,
        project_id=principal.project_id,
        user_id=principal.user_id,
    )


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Stream bounded planning/tool progress as newline-delimited JSON."""
    if request.dataset_id:
        dataset = session.get(Dataset, request.dataset_id)
        if not dataset or dataset.project_id != principal.project_id or dataset.status == "archived":
            raise HTTPException(status_code=404, detail=f"dataset {request.dataset_id} not found")

    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def run() -> None:
        try:
            result = await run_chat(
                request.message.strip(),
                history=request.history,
                page=request.page,
                dataset_id=request.dataset_id,
                session=session,
                project_id=principal.project_id,
                user_id=principal.user_id,
                map_context=request.map_context,
                agent_mode=request.agent_mode,
                progress_callback=emit,
                settings=load_settings(),
            )
            await queue.put({
                "type": "response",
                "message_id": f"assistant-{principal.user_id}-{id(request)}",
                "result": {
                    **result,
                    "suggestions": [
                        "Explain this dataset's marker evidence",
                        "What analysis workflows fit this dataset?",
                    ],
                    "context": {"page": request.page, "dataset_id": request.dataset_id},
                },
            })
        except Exception as exc:
            await queue.put({"type": "error", "message": str(exc)})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())

    async def events():
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield json.dumps(event, default=str) + "\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
