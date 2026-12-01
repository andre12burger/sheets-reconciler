"""Custom domain exceptions for declarative Google Sheets reconciliation."""

from __future__ import annotations


class SheetsReconcilerError(Exception):
    """Base exception for all sheets-reconciler domain errors."""


class SchemaDriftError(SheetsReconcilerError):
    """Raised when live sheet structure drifts incompatibly from the declared schema."""


class DestructiveOpBlockedError(SheetsReconcilerError):
    """Raised when a forbidden API operation (such as updateTable) is attempted."""


class ChipVocabularyError(SheetsReconcilerError):
    """Raised when a cell value violates a fixed Dropdown Chip vocabulary."""


class ShrinkGuardError(SheetsReconcilerError):
    """Raised when a sync plan attempts to delete more rows than max_shrink_ratio allows."""


class PrimaryKeyError(SheetsReconcilerError):
    """Raised when a required primary key cannot be extracted or is duplicated."""


class GatewayExecutionError(SheetsReconcilerError):
    """Raised when a Sheets gateway HTTP call or subprocess fails or times out."""


class StalePlanError(SheetsReconcilerError):
    """Raised when remote sheet state changed between plan_sync and apply_sync."""


class PlanNotFoundError(SheetsReconcilerError):
    """Raised when an apply_sync plan_id does not exist or has expired."""


class SourceConfigurationError(SheetsReconcilerError):
    """Raised when a local data source is misconfigured or uses an unsafe SQL query."""
