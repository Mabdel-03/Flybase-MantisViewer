"""Health + capability checks (Build_Plan §12.1)."""

from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends

from flybase_shared.paths import data_root

from ..config import Settings, load_settings
from ..models.api_models import HealthResponse

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("", response_model=HealthResponse)
def health(settings: Settings = Depends(load_settings)) -> HealthResponse:
    from flybase_api import __version__

    return HealthResponse(status="ok", version=__version__)


@router.get("/hpc", response_model=HealthResponse)
def health_hpc() -> HealthResponse:
    from flybase_api import __version__

    has_sbatch = shutil.which("sbatch") is not None
    return HealthResponse(
        status="ok" if has_sbatch else "degraded",
        version=__version__,
        checks={"sbatch": has_sbatch, "squeue": shutil.which("squeue") is not None},
    )


@router.get("/storage", response_model=HealthResponse)
def health_storage() -> HealthResponse:
    from flybase_api import __version__

    root = data_root()
    exists = root.exists()
    checks: dict = {"data_root": str(root), "exists": exists}
    if exists:
        usage = shutil.disk_usage(root)
        checks["free_gb"] = round(usage.free / 1e9, 1)
    return HealthResponse(status="ok" if exists else "degraded", version=__version__, checks=checks)
