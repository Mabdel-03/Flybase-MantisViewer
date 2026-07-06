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
    # When true, StaticFiles serves the built Vite SPA from apps/web/dist.
    serve_web: bool = field(default=True)


def load_settings() -> Settings:
    repo_root = Path(__file__).resolve().parents[3]
    _load_dotenv(repo_root / ".env")
    # Umbrella config first (shared source of truth), then process env wins.
    env = {**paths_env(), **os.environ}
    return Settings(
        db_url=env.get("FLYBASE_DB_URL", f"sqlite:///{repo_root / 'flybase.db'}"),
        data_root=Path(env.get("FLYBASE_DATA_ROOT", DEFAULT_DATA_ROOT)),
        config_dir=Path(env.get("FLYBASE_CONFIG_DIR", str(repo_root / "configs"))),
        dev_user_id=env.get("FLYBASE_DEV_USER_ID", "user_dev"),
        dev_project_id=env.get("FLYBASE_DEV_PROJECT_ID", "proj_dev"),
        api_host=env.get("FLYBASE_API_HOST", "127.0.0.1"),
        api_port=int(env.get("FLYBASE_API_PORT", "8000")),
        serve_web=env.get("FLYBASE_SERVE_WEB", "1") not in ("0", "false", "False"),
    )
