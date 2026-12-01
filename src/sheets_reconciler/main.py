"""Composition root: configures stderr JSON logging and wires Gateways, Sources, and Service."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import structlog

from sheets_reconciler.config.settings import ReconcilerSettings
from sheets_reconciler.domain.models import ReconcilerSchema
from sheets_reconciler.repositories.gateways.antigravity_cli import AntigravityCliGateway
from sheets_reconciler.repositories.gateways.google_api import GoogleApiGateway
from sheets_reconciler.repositories.interfaces import LocalSourceRepository, SheetsGateway
from sheets_reconciler.repositories.plan_store import InMemoryPlanStore
from sheets_reconciler.repositories.sources.csv_source import CsvSourceRepository
from sheets_reconciler.repositories.sources.json_source import JsonSourceRepository
from sheets_reconciler.repositories.sources.sqlite_source import SqliteSourceRepository
from sheets_reconciler.services.reconciler import ReconcilerService


def configure_logging(level: str = "INFO") -> None:
    """Configure structlog JSON output strictly to stderr (safe for MCP stdio framing)."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=numeric_level,
        force=True,
    )
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.stdlib.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )


def build_gateway(
    settings: ReconcilerSettings,
    forbidden_ops: tuple[str, ...] = ("updateTable", "uploadXlsxOverwrite"),
) -> SheetsGateway:
    """Instantiate the configured SheetsGateway backend (google_api or antigravity_cli)."""
    if settings.gateway_backend == "antigravity_cli":
        return AntigravityCliGateway(
            gsheets_bin=settings.gsheets_bin,
            timeout_seconds=settings.gateway_timeout_seconds,
            forbidden_ops=forbidden_ops,
        )
    return GoogleApiGateway(
        credentials_path=settings.google_credentials_path,
        token_path=settings.google_token_path,
        timeout_seconds=settings.gateway_timeout_seconds,
        forbidden_ops=forbidden_ops,
    )


def build_source_repository(
    settings: ReconcilerSettings,
    schema: ReconcilerSchema,
) -> LocalSourceRepository | None:
    """Instantiate the configured local source repository (JSON, CSV, or SQLite)."""
    if settings.source_path is None:
        return None
    if settings.source_type == "csv":
        return CsvSourceRepository(settings.source_path, schema)
    if settings.source_type == "sqlite":
        return SqliteSourceRepository(settings.source_path, settings.sqlite_query, schema)
    return JsonSourceRepository(settings.source_path)


def build_reconciler(
    settings: ReconcilerSettings | None = None,
    *,
    base_dir: Path | None = None,
) -> ReconcilerService:
    """Instantiate the full ReconcilerService dependency graph from environment settings."""
    cfg = settings or ReconcilerSettings()
    configure_logging(cfg.log_level)

    root = base_dir or Path.cwd()
    schema_path = cfg.schema_path if cfg.schema_path.is_absolute() else (root / cfg.schema_path)
    schema = ReconcilerSchema.from_yaml(schema_path)

    gateway = build_gateway(cfg, forbidden_ops=schema.safety_guards.forbid_operations)
    source_repo = build_source_repository(cfg, schema)
    plan_store = InMemoryPlanStore(ttl_seconds=cfg.plan_ttl_seconds)

    return ReconcilerService(
        spreadsheet_id=cfg.spreadsheet_id,
        schema=schema,
        gateway=gateway,
        source_repo=source_repo,
        plan_store=plan_store,
    )
