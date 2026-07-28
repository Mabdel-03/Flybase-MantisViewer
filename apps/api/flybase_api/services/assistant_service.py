"""OpenRouter-backed co-scientist runtime and its read-only tools."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..config import Settings, load_settings
from ..models.db_models import Dataset, GeneBag
from . import analysis_service, dataset_service

logger = logging.getLogger(__name__)

FLYBASE_API_URL = "https://api.flybase.org/api/v1.0"

SYSTEM_PROMPT = """You are the Flybase Co-scientist, a careful research companion for Drosophila single-cell analysis.

Your job is to help a scientist interpret the currently open Flybase dataset while staying grounded in evidence.
Use tools whenever the question depends on dataset facts, FlyBase records, analysis capabilities, or current workspace state.
Never invent a gene function, cell type, GO annotation, expression pattern, paper claim, or numerical result.
Separate observations from hypotheses. State uncertainty when evidence is incomplete or conflicting.
Prefer Drosophila melanogaster terminology and preserve FlyBase IDs and gene symbols exactly as returned by tools.
When using FlyBase evidence, cite the returned source URL in Markdown and name the evidence source when available.
When interpreting a marker or cluster, explain which observed markers support the interpretation and which alternatives remain plausible.
You may create a gene bag only when the user explicitly asks you to save or create one. Map actions are reversible UI requests; never claim they succeeded unless the viewer acknowledges them.
Keep answers concise but scientifically useful. Ask for the dataset, cluster, gene, or selection when the request is underspecified.
"""


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_datasets",
            "description": "List available non-archived datasets in the current Flybase project.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_dataset",
            "description": "Inspect the registered metadata and analysis profile for one current dataset.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_analysis_capabilities",
            "description": "List the analysis workflows currently available in this Flybase installation.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_flybase_gene",
            "description": "Retrieve an official FlyBase automated gene summary and GO slim annotations. Use an FBgn gene ID when available.",
            "parameters": {
                "type": "object",
                "properties": {
                    "flybase_gene_id": {
                        "type": "string",
                        "description": "FlyBase gene ID such as FBgn0001234. The public API currently requires an FBgn ID.",
                    },
                    "include_go": {"type": "boolean", "default": True},
                },
                "required": ["flybase_gene_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_gene_bags",
            "description": "List saved gene bags for the current project or dataset.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_gene_bag",
            "description": "Save a named, reusable bag of gene symbols or FlyBase IDs. Only call this after the user explicitly asks to create or save a bag.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "description": {"type": "string"},
                    "dataset_id": {"type": "string"},
                },
                "required": ["name", "genes"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_map_action",
            "description": "Request a reversible action in the open map or show an explanatory overlay. Use only when the user asks to change or inspect the view.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["reset_view", "set_stain", "apply_subset", "show_explanation"]},
                    "field": {"type": "string"},
                    "mode": {"type": "string", "enum": ["include", "exclude"]},
                    "values": {"type": "array", "items": {"type": "string"}},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    },
]


def _catalog(session: Session, project_id: str) -> dict[str, Any]:
    datasets = dataset_service.list_datasets(session, project_id)
    return {
        "count": len(datasets),
        "datasets": [
            {
                "dataset_id": row.dataset_id,
                "name": row.name,
                "organism": row.organism,
                "assay": row.assay,
                "status": row.status,
                "cells": row.n_obs,
                "genes": row.n_vars,
            }
            for row in datasets
        ],
    }


def _profile(session: Session, dataset_id: str, project_id: str) -> dict[str, Any]:
    dataset = session.get(Dataset, dataset_id)
    if not dataset or dataset.project_id != project_id or dataset.status == "archived":
        return {"error": f"dataset {dataset_id} not found in the current project"}
    profile = dataset_service.public_analysis_profile(
        dataset_service.ensure_analysis_profile(session, dataset)
    )
    return {
        "dataset_id": dataset.dataset_id,
        "name": dataset.name,
        "organism": dataset.organism,
        "assay": dataset.assay,
        "cells": dataset.n_obs,
        "genes": dataset.n_vars,
        "default_color": dataset.default_color,
        "obs_columns": dataset.obs_columns,
        "analysis_h5ad_available": profile.get("analysis_h5ad_available", False),
        "analysis_fields": profile.get("obs_fields", []),
        "profile_errors": profile.get("errors", []),
    }


def _capabilities() -> dict[str, Any]:
    capabilities = analysis_service.list_capabilities()
    return {
        "count": len(capabilities),
        "capabilities": [
            {
                "type": item.get("type"),
                "title": item.get("title"),
                "description": item.get("description"),
                "requires_counts": item.get("requires_counts"),
            }
            for item in capabilities
        ],
    }


def _bag_payload(row: GeneBag) -> dict[str, Any]:
    return {
        "gene_bag_id": row.gene_bag_id,
        "dataset_id": row.dataset_id,
        "name": row.name,
        "description": row.description,
        "genes": row.genes,
        "source": row.source,
        "created_at": row.created_at,
    }


def _list_bags(session: Session, project_id: str, dataset_id: str | None = None) -> dict[str, Any]:
    statement = select(GeneBag).where(GeneBag.project_id == project_id)
    if dataset_id:
        statement = statement.where(GeneBag.dataset_id == dataset_id)
    rows = session.exec(statement.order_by(GeneBag.created_at.desc())).all()
    return {"count": len(rows), "bags": [_bag_payload(row) for row in rows]}


def _create_bag(
    session: Session,
    project_id: str,
    user_id: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    dataset_id = arguments.get("dataset_id")
    if dataset_id:
        dataset = session.get(Dataset, str(dataset_id))
        if not dataset or dataset.project_id != project_id or dataset.status == "archived":
            return {"error": f"dataset {dataset_id} not found in the current project"}
    genes = list(dict.fromkeys(str(gene).strip() for gene in arguments.get("genes", []) if str(gene).strip()))
    if not genes:
        return {"error": "A gene bag needs at least one gene symbol or FlyBase ID."}
    row = GeneBag(
        gene_bag_id=new_id("gene_bag"),
        project_id=project_id,
        dataset_id=str(dataset_id) if dataset_id else None,
        name=str(arguments.get("name", "Untitled gene bag")).strip()[:120],
        description=str(arguments.get("description", "")).strip()[:1000],
        genes=genes,
        source="assistant",
        metadata_json={"created_by_tool": "create_gene_bag"},
        created_by=user_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return _bag_payload(row)


def _map_action(arguments: dict[str, Any]) -> dict[str, Any]:
    action = arguments.get("action")
    allowed = {"reset_view", "set_stain", "apply_subset", "show_explanation"}
    if action not in allowed:
        return {"error": "Unsupported map action"}
    payload: dict[str, Any] = {"type": action}
    for key in ("field", "mode", "values", "title", "body"):
        if key in arguments and arguments[key] is not None:
            payload[key] = arguments[key]
    if action == "set_stain" and not payload.get("field"):
        return {"error": "set_stain requires a field"}
    if action == "apply_subset" and (not payload.get("field") or not payload.get("values")):
        return {"error": "apply_subset requires a field and values"}
    if action == "show_explanation" and not payload.get("body"):
        return {"error": "show_explanation requires body text"}
    return {"ui_action": payload, "status": "requested"}


def _flybase_id(value: str) -> str | None:
    match = re.fullmatch(r"(?i)(FBgn\d+)", value.strip())
    return match.group(1) if match else None


async def _flybase_gene(arguments: dict[str, Any]) -> dict[str, Any]:
    raw_id = str(arguments.get("flybase_gene_id", ""))
    gene_id = _flybase_id(raw_id)
    if not gene_id:
        return {
            "error": "FlyBase's public gene-summary endpoint requires an FBgn ID, for example FBgn0001234.",
            "report_url": f"https://flybase.org/search/{raw_id}",
        }

    include_go = bool(arguments.get("include_go", True))
    endpoints = {"summary": f"{FLYBASE_API_URL}/gene/summaries/auto/{gene_id}"}
    if include_go:
        endpoints["go_slim_bp"] = f"{FLYBASE_API_URL}/ribbon/go/BP/{gene_id}"

    result: dict[str, Any] = {
        "flybase_gene_id": gene_id,
        "report_url": f"https://flybase.org/reports/{gene_id}",
        "sources": list(endpoints.values()),
    }
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for name, url in endpoints.items():
                response = await client.get(url, headers={"Accept": "application/json"})
                response.raise_for_status()
                result[name] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("FlyBase API request failed for %s: %s", gene_id, exc)
        return {
            **result,
            "error": "FlyBase could not be reached for this request. The report URL is still available.",
        }
    return result


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    session: Session,
    project_id: str,
    user_id: str,
) -> dict[str, Any]:
    if name == "list_datasets":
        return _catalog(session, project_id)
    if name == "inspect_dataset":
        return _profile(session, str(arguments.get("dataset_id", "")), project_id)
    if name == "list_analysis_capabilities":
        return _capabilities()
    if name == "lookup_flybase_gene":
        return await _flybase_gene(arguments)
    if name == "list_gene_bags":
        return _list_bags(session, project_id, arguments.get("dataset_id"))
    if name == "create_gene_bag":
        return _create_bag(session, project_id, user_id, arguments)
    if name == "request_map_action":
        return _map_action(arguments)
    return {"error": f"Unknown assistant tool: {name}"}


def _fallback(
    message: str,
    *,
    session: Session,
    project_id: str,
    dataset_id: str | None,
) -> dict[str, Any]:
    lowered = message.casefold()
    tool_calls: list[dict[str, Any]] = []
    asks_for_catalog = any(term in lowered for term in ("dataset", "catalog", "available", "how many cells"))
    asks_for_profile = any(term in lowered for term in ("profile", "metadata", "columns", "obs fields", "genes", "cells"))
    asks_for_analysis = any(term in lowered for term in ("analysis", "differential", "deg", "transcription", "regulon", "proportion"))

    if dataset_id and (asks_for_profile or not asks_for_catalog):
        result = _profile(session, dataset_id, project_id)
        tool_calls.append({"name": "inspect_dataset", "label": "Inspect dataset profile", "arguments": {}, "result": result})
    elif asks_for_catalog:
        result = _catalog(session, project_id)
        tool_calls.append({"name": "list_datasets", "label": "List available datasets", "arguments": {}, "result": result})
    if asks_for_analysis:
        result = _capabilities()
        tool_calls.append({"name": "list_analysis_capabilities", "label": "List analysis capabilities", "arguments": {}, "result": result})

    if not tool_calls:
        answer = "I can inspect datasets and analysis capabilities. Configure OPENROUTER_API_KEY for model reasoning and FlyBase gene lookup."
    else:
        parts = []
        for call in tool_calls:
            result = call["result"]
            if call["name"] == "list_datasets":
                parts.append(f"I found {result['count']} available dataset(s).")
            elif call["name"] == "inspect_dataset":
                parts.append(f"{result.get('name', 'This dataset')} contains {result.get('cells', 0):,} cells and {result.get('genes', 0):,} genes.")
            elif call["name"] == "list_analysis_capabilities":
                parts.append(f"The workspace exposes {result['count']} analysis workflows.")
        answer = " ".join(parts)
    return {"answer": answer, "tool_calls": tool_calls, "mode": "fallback", "model": None}


async def run_chat(
    message: str,
    *,
    history: list[HistoryMessage],
    page: str | None,
    dataset_id: str | None,
    session: Session,
    project_id: str,
    user_id: str,
    settings: Settings | None = None,
    map_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = settings or load_settings()
    if not settings.openrouter_api_key:
        return _fallback(message, session=session, project_id=project_id, dataset_id=dataset_id)

    context = json.dumps({"page": page, "dataset_id": dataset_id, "map": map_context or {}}, separators=(",", ":"))
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend({"role": item.role, "content": item.content[:4000]} for item in history[-12:])
    messages.append({"role": "user", "content": f"Workspace context: {context}\n\nUser request: {message}"})
    traces: list[dict[str, Any]] = []

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
        "X-Title": settings.openrouter_app_name,
    }
    if settings.openrouter_site_url:
        headers["HTTP-Referer"] = settings.openrouter_site_url

    try:
        async with httpx.AsyncClient(timeout=settings.openrouter_timeout_seconds) as client:
            for _ in range(settings.openrouter_max_tool_rounds):
                payload: dict[str, Any] = {
                    "model": settings.openrouter_model,
                    "messages": messages,
                    "tools": TOOL_DEFINITIONS,
                    "tool_choice": "auto",
                    "parallel_tool_calls": False,
                    "temperature": 0.2,
                    "max_tokens": settings.openrouter_max_tokens,
                }
                if settings.openrouter_reasoning_effort:
                    payload["reasoning"] = {"effort": settings.openrouter_reasoning_effort}
                response = await client.post(f"{settings.openrouter_base_url}/chat/completions", headers=headers, json=payload)
                response.raise_for_status()
                body = response.json()
                assistant_message = body["choices"][0]["message"]
                requested_tools = assistant_message.get("tool_calls") or []
                if not requested_tools:
                    return {
                        "answer": assistant_message.get("content") or "I could not produce a response.",
                        "tool_calls": traces,
                        "mode": "openrouter",
                        "model": body.get("model", settings.openrouter_model),
                    }

                messages.append(assistant_message)
                for requested in requested_tools:
                    function = requested.get("function", {})
                    name = function.get("name", "")
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        arguments = {}
                    result = await execute_tool(name, arguments, session=session, project_id=project_id, user_id=user_id)
                    traces.append({
                        "name": name,
                        "label": name.replace("_", " ").title(),
                        "arguments": arguments,
                        "result": result,
                    })
                    messages.append({
                        "role": "tool",
                        "tool_call_id": requested.get("id", name),
                        "content": json.dumps(result, default=str),
                    })
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("OpenRouter assistant request failed: %s", exc)
        fallback = _fallback(message, session=session, project_id=project_id, dataset_id=dataset_id)
        fallback["provider_error"] = "OpenRouter is temporarily unavailable; used the local fallback."
        return fallback

    return {
        "answer": "I reached the tool-call limit before producing a final answer. Please narrow the question.",
        "tool_calls": traces,
        "mode": "openrouter",
        "model": settings.openrouter_model,
    }
