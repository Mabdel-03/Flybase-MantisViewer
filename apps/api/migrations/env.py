"""Alembic environment. Reads the DB URL from FLYBASE_DB_URL and targets the
SQLModel metadata so autogenerate sees all tables.
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Make the app package importable (migrations/ lives under apps/api/).
API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parents[1]
for p in [str(API_ROOT), str(REPO_ROOT / "packages" / "flybase_shared")]:
    if p not in sys.path:
        sys.path.insert(0, p)

from sqlmodel import SQLModel  # noqa: E402

from flybase_api.config import load_settings  # noqa: E402
from flybase_api.models import db_models  # noqa: E402,F401  (registers tables)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Inject the runtime DB URL (blank in alembic.ini on purpose).
config.set_main_option("sqlalchemy.url", load_settings().db_url)

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite-safe ALTERs
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
