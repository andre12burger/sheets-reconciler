"""12-Factor environment-driven settings loaded via Pydantic Settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ReconcilerSettings(BaseSettings):
    """Runtime settings for sheets-reconciler loaded from environment or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    spreadsheet_id: str = Field(
        default="",
        alias="SHEETS_SPREADSHEET_ID",
        description="Target Google Sheets spreadsheet ID.",
    )
    gateway_backend: Literal["google_api", "antigravity_cli"] = Field(
        default="google_api",
        alias="SHEETS_GATEWAY_BACKEND",
        description="Google Sheets transport backend.",
    )
    google_credentials_path: Path | None = Field(
        default=None,
        alias="GOOGLE_CREDENTIALS_PATH",
        description="Path to a Google Service Account JSON key file.",
    )
    google_token_path: Path | None = Field(
        default=None,
        alias="GOOGLE_TOKEN_PATH",
        description="Path to an OAuth2 Desktop authorized user token.json file.",
    )
    schema_path: Path = Field(
        default=Path("schema.yaml"),
        alias="SHEETS_SCHEMA_PATH",
        description="Path to the declarative YAML schema file.",
    )
    source_path: Path | None = Field(
        default=None,
        alias="SHEETS_SOURCE_PATH",
        description="Optional path to local JSON, CSV, or SQLite data source.",
    )
    source_type: Literal["json", "csv", "sqlite"] = Field(
        default="json",
        alias="SHEETS_SOURCE_TYPE",
        description="Local source adapter type.",
    )
    sqlite_query: str = Field(
        default="",
        alias="SHEETS_SQLITE_QUERY",
        description="Read-only SELECT query when SHEETS_SOURCE_TYPE=sqlite.",
    )
    gsheets_bin: str = Field(
        default="gsheets",
        alias="GSHEETS_BIN",
        description="Executable name or path for AntigravityCliGateway.",
    )
    gateway_timeout_seconds: float = Field(
        default=60.0,
        alias="GATEWAY_TIMEOUT_SECONDS",
        gt=0.0,
        description="HTTP or subprocess timeout in seconds.",
    )
    plan_ttl_seconds: float = Field(
        default=900.0,
        alias="PLAN_TTL_SECONDS",
        gt=0.0,
        description="Expiration TTL in seconds for stored SyncPlans.",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO",
        alias="LOG_LEVEL",
        description="Structured JSON logging level (always routed to stderr).",
    )
