"""Dev-auth with real project/user semantics (Build_Plan §18.1).

MVP resolves a single seeded dev user + project, but every protected route depends
on ``require_project_access`` from day one, so swapping in real OIDC/Cloudflare
Access later touches only this module — no endpoint signatures change.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status

from .config import Settings, load_settings


@dataclass
class Principal:
    user_id: str
    project_id: str


def get_current_user(
    x_flybase_user: str | None = Header(default=None),
    x_flybase_project: str | None = Header(default=None),
    settings: Settings = Depends(load_settings),
) -> Principal:
    """Resolve the caller. In dev, headers may override the seeded defaults."""
    return Principal(
        user_id=x_flybase_user or settings.dev_user_id,
        project_id=x_flybase_project or settings.dev_project_id,
    )


def require_project_access(
    project_id: str,
    principal: Principal = Depends(get_current_user),
) -> Principal:
    """Fail-closed project authorization used by every data-touching route.

    In the MVP a principal may only act within their own project. Real membership
    lookup (project_members table) drops in here later.
    """
    if project_id != principal.project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"principal {principal.user_id} cannot access project {project_id}",
        )
    return principal
