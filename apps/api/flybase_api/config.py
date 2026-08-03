"""API settings, sourced from the ``FLYBASE_*`` environment.

The environment is produced by the umbrella ``config/paths.sh`` (via
``flybase_shared.paths.paths_env``), so the API, SDK, and shell serving stack all
read one source of truth. ``.env`` overrides are honored for local dev.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from flybase_shared.paths import DEFAULT_DATA_ROOT, paths_env


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no dependency); does not override real env vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Settings:
    db_url: str
    data_root: Path
    config_dir: Path
    dev_user_id: str
    dev_project_id: str
    api_host: str
    api_port: int
    openrouter_api_key: str = ""
    openrouter_model: str = "~openai/gpt-latest"
    openrouter_fast_model: str = ""
    openrouter_quality_model: str = ""
    openrouter_routing_mode: str = "balanced"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_site_url: str = ""
    openrouter_app_name: str = "Flybase Platform"
    # Provider reasoning is opt-in because it can increase latency and token cost.
    # The assistant still shows its deterministic plan and tool trace by default.
    openrouter_reasoning_effort: str = ""
    openrouter_timeout_seconds: float = 45.0
    openrouter_max_tool_rounds: int = 8
    openrouter_max_tokens: int = 2048
    # When true, StaticFiles serves the built Vite SPA from apps/web/dist.
    serve_web: bool = field(default=True)


def _resolve_path(raw: str | None, repo_root: Path, default: str) -> Path:
    """Resolve a relative path against repo_root so CWD doesn't matter."""
    p = Path(raw if raw else default)
    return repo_root / p if not p.is_absolute() else p


def _safe_int(raw: str | None, default: int, minimum: int = 1) -> int:
    try:
        value = int(raw) if raw is not None and raw.strip() != "" else default
    except ValueError:
        value = default
    return max(minimum, value)


def _resolve_db_url(raw: str | None, repo_root: Path) -> str:
    if raw is None:
        return f"sqlite:///{repo_root / 'flybase.db'}"
    prefix = "sqlite:///"
    if raw.startswith(prefix):
        p = Path(raw[len(prefix):])
        if not p.is_absolute():
            raw = f"{prefix}{repo_root / p}"
    return raw


def load_settings() -> Settings:
    repo_root = Path(__file__).resolve().parents[3]
    _load_dotenv(repo_root / ".env")
    # Umbrella config first (shared source of truth), then process env wins.
    env = {**paths_env(), **os.environ}
    return Settings(
        db_url=_resolve_db_url(env.get("FLYBASE_DB_URL"), repo_root),
        data_root=_resolve_path(env.get("FLYBASE_DATA_ROOT"), repo_root, DEFAULT_DATA_ROOT),
        config_dir=_resolve_path(env.get("FLYBASE_CONFIG_DIR"), repo_root, "configs"),
        dev_user_id=env.get("FLYBASE_DEV_USER_ID", "user_dev"),
        dev_project_id=env.get("FLYBASE_DEV_PROJECT_ID", "proj_dev"),
        api_host=env.get("FLYBASE_API_HOST", "127.0.0.1"),
        api_port=int(env.get("FLYBASE_API_PORT", "8000")),
        serve_web=env.get("FLYBASE_SERVE_WEB", "1") not in ("0", "false", "False"),
        openrouter_api_key=env.get("OPENROUTER_API_KEY", ""),
        openrouter_model=env.get("OPENROUTER_MODEL", "~openai/gpt-latest"),
        openrouter_fast_model=env.get("OPENROUTER_FAST_MODEL", "").strip(),
        openrouter_quality_model=env.get("OPENROUTER_QUALITY_MODEL", "").strip(),
        openrouter_routing_mode=env.get("OPENROUTER_ROUTING_MODE", "balanced").strip().lower(),
        openrouter_base_url=env.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/"),
        openrouter_site_url=env.get("OPENROUTER_SITE_URL", ""),
        openrouter_app_name=env.get("OPENROUTER_APP_NAME", "Flybase Platform"),
        openrouter_reasoning_effort=env.get("OPENROUTER_REASONING_EFFORT", "").strip(),
        openrouter_timeout_seconds=float(env.get("OPENROUTER_TIMEOUT_SECONDS", "45")),
        openrouter_max_tool_rounds=_safe_int(env.get("OPENROUTER_MAX_TOOL_ROUNDS"), 8),
        openrouter_max_tokens=_safe_int(env.get("OPENROUTER_MAX_TOKENS"), 2048),
    )
