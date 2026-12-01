"""Immutable Pydantic v2 domain models for schemas, typed cells, and sync plans."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ColumnOwner(StrEnum):
    """Ownership policy governing how a column is reconciled."""

    AGENT = "agent"
    HUMAN = "human"
    FORMULA = "formula"
    AGENT_PROMOTE_ONLY = "agent_promote_only"
    HUMAN_PRESERVE_IF_PREFIXED = "human_preserve_if_prefixed"


class ColumnType(StrEnum):
    """Logical column data type mapped directly to TypedCellValue variants."""

    INT = "int"
    FLOAT = "float"
    PERCENT_RATIO = "percent_ratio"
    STR = "str"
    ISO_DATE = "iso_date"
    CHIP = "chip"
    FORMULA = "formula"
    HYPERLINK = "hyperlink"
    BOOL = "bool"


class RowSyncMode(StrEnum):
    """Row-level reconciliation strategy for a sheet tab."""

    UPSERT_AND_SHRINK = "upsert_and_shrink"
    UPDATE_ONLY_MATCHED = "update_only_matched"
    FORMULA_AUDIT_ONLY = "formula_audit_only"


class SyncActionKind(StrEnum):
    """Atomic non-destructive row dimension actions allowed by the reconciler."""

    INSERT_ROWS = "insert_rows"
    DELETE_ROWS = "delete_rows"


class NumberCell(BaseModel):
    """Numeric value serialized as Sheets userEnteredValue.numberValue."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["number"] = "number"
    value: int | float


class StringCell(BaseModel):
    """Plain text or Dropdown Chip serialized as userEnteredValue.stringValue."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["string"] = "string"
    value: str


class BoolCell(BaseModel):
    """Boolean value serialized as userEnteredValue.boolValue."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["bool"] = "bool"
    value: bool


class FormulaCell(BaseModel):
    """Locale-aware formula serialized as userEnteredValue.formulaValue."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["formula"] = "formula"
    value: str = Field(..., pattern=r"^=")


class EmptyCell(BaseModel):
    """Explicitly clears userEnteredValue without touching formatting or Chips."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["empty"] = "empty"


TypedCellValue = NumberCell | StringCell | BoolCell | FormulaCell | EmptyCell


class ChipVocabulary(BaseModel):
    """Fixed dropdown Chip vocabulary definition."""

    model_config = ConfigDict(frozen=True)

    mode: Literal["single", "multi"]
    values: tuple[str, ...] = Field(..., min_length=1)


class SpreadsheetConfig(BaseModel):
    """Spreadsheet-level locale and environment variable configuration."""

    model_config = ConfigDict(frozen=True)

    id_env: str = Field(default="SHEETS_SPREADSHEET_ID", min_length=1)
    locale: str = "en_US"
    arg_separator: Literal[";", ","] = ","
    decimal_separator: Literal[",", "."] = "."


class SafetyGuards(BaseModel):
    """Fail-fast guardrails preventing destructive mutations."""

    model_config = ConfigDict(frozen=True)

    forbid_operations: tuple[str, ...] = ("updateTable", "uploadXlsxOverwrite")
    require_min_data_rows: int = Field(default=1, ge=1)
    max_shrink_ratio: float = Field(default=0.60, gt=0.0, le=1.0)


class PrimaryKeyPart(BaseModel):
    """Component of a composite primary key."""

    model_config = ConfigDict(frozen=True)

    source: Literal["hyperlink_drive_key", "cell_str", "cell_int"]
    column: str = Field(..., pattern=r"^[A-Z]+$")


class PrimaryKeySpec(BaseModel):
    """Primary key extraction rule for a tab."""

    model_config = ConfigDict(frozen=True)

    source: Literal["hyperlink_drive_key", "cell_str", "cell_int", "composite"]
    column: str | None = Field(default=None, pattern=r"^[A-Z]+$")
    parts: tuple[PrimaryKeyPart, ...] = ()

    @model_validator(mode="after")
    def _validate_spec(self) -> PrimaryKeySpec:
        if self.source == "composite" and not self.parts:
            raise ValueError("Composite primary key requires at least one part.")
        if self.source != "composite" and not self.column:
            raise ValueError(f"Primary key source '{self.source}' requires 'column'.")
        return self


class SkipRowsSpec(BaseModel):
    """Conditions under which a remote row must be skipped untouched."""

    model_config = ConfigDict(frozen=True)

    formula_in_any_column: tuple[str, ...] = ()


class ColumnSchema(BaseModel):
    """Declarative specification for a single column in a sheet tab."""

    model_config = ConfigDict(frozen=True)

    name: str
    owner: ColumnOwner
    type: ColumnType = ColumnType.STR
    vocab: str | None = None
    pull_back: bool = False
    prefix: str | None = None
    template: str | None = None
    preserve_values: tuple[str, ...] = ()


class TabSchema(BaseModel):
    """Declarative specification for a single tab or a homogeneous group of tabs."""

    model_config = ConfigDict(frozen=True)

    key: str
    title: str | None = None
    titles: tuple[str, ...] = ()
    template_tab: str | None = None
    structured_table: bool = True
    frozen_rows: int = Field(default=1, ge=0)
    primary_key: PrimaryKeySpec | None = None
    skip_rows_when: SkipRowsSpec | None = None
    row_sync_mode: RowSyncMode
    columns: dict[str, ColumnSchema] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_titles(self) -> TabSchema:
        if not self.title and not self.titles:
            raise ValueError(f"Tab '{self.key}' must define either 'title' or 'titles'.")
        return self

    def resolved_titles(self) -> tuple[str, ...]:
        """Return all concrete sheet tab titles covered by this schema entry."""
        if self.titles:
            return self.titles
        return (self.title,) if self.title else ()


class ReconcilerSchema(BaseModel):
    """Root declarative schema loaded from YAML."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = Field(..., ge=1)
    spreadsheet: SpreadsheetConfig = Field(default_factory=SpreadsheetConfig)
    safety_guards: SafetyGuards = Field(default_factory=SafetyGuards)
    chip_vocabularies: dict[str, ChipVocabulary] = Field(default_factory=dict)
    formula_templates: dict[str, str] = Field(default_factory=dict)
    tabs: tuple[TabSchema, ...]

    @classmethod
    def from_yaml(cls, path: Path) -> ReconcilerSchema:
        """Load and validate a ReconcilerSchema from a YAML file."""
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)

    def get_tab_by_title(self, tab_title: str) -> TabSchema:
        """Look up the TabSchema matching an exact sheet tab title."""
        for tab in self.tabs:
            if tab_title in tab.resolved_titles():
                return tab
        raise KeyError(f"No TabSchema found for sheet title '{tab_title}'.")


class RowDimensionMutation(BaseModel):
    """Non-destructive row insertion or deletion inside Structured Table boundaries."""

    model_config = ConfigDict(frozen=True)

    sheet_title: str
    action: SyncActionKind
    start_index: int = Field(..., ge=1)
    end_index: int = Field(..., gt=1)
    inherit_from_before: bool = True

    @model_validator(mode="after")
    def _validate_bounds(self) -> RowDimensionMutation:
        if self.end_index <= self.start_index:
            raise ValueError("end_index must be strictly greater than start_index.")
        return self


class GridCellPatch(BaseModel):
    """Contiguous rectangular block of typed cells for updateCells."""

    model_config = ConfigDict(frozen=True)

    sheet_title: str
    start_row_index: int = Field(..., ge=1)
    start_col_index: int = Field(..., ge=0)
    rows: tuple[tuple[TypedCellValue, ...], ...]


class DriftItem(BaseModel):
    """Schema or structural drift detected prior to applying changes."""

    model_config = ConfigDict(frozen=True)

    tab_title: str
    severity: Literal["info", "warning", "error"]
    code: str
    message: str


class SyncPlan(BaseModel):
    """Deterministic execution plan produced by the pure diff engine."""

    model_config = ConfigDict(frozen=True)

    plan_id: str
    tab_title: str
    rows_to_insert: int = Field(..., ge=0)
    rows_to_update: int = Field(..., ge=0)
    rows_to_delete: int = Field(..., ge=0)
    preserved_human_cells: int = Field(..., ge=0)
    dimension_mutations: tuple[RowDimensionMutation, ...] = ()
    cell_patches: tuple[GridCellPatch, ...] = ()
    drifts: tuple[DriftItem, ...] = ()

    @property
    def is_noop(self) -> bool:
        """Return True when the plan requires zero sheet mutations."""
        return not self.dimension_mutations and not self.cell_patches


class PullSummary(BaseModel):
    """Summary returned after pulling human-owned columns back to local storage."""

    model_config = ConfigDict(frozen=True)

    tab_title: str
    records_matched: int = Field(..., ge=0)
    overrides_saved: int = Field(..., ge=0)


class ApplySummary(BaseModel):
    """Summary returned after atomically applying a SyncPlan."""

    model_config = ConfigDict(frozen=True)

    plan_id: str
    tab_title: str
    applied: bool
    requests_sent: int = Field(..., ge=0)
    rows_inserted: int = Field(..., ge=0)
    rows_updated: int = Field(..., ge=0)
    rows_deleted: int = Field(..., ge=0)


class BootstrapSummary(BaseModel):
    """Summary returned after cloning a hidden _Template_* tab via duplicateSheet."""

    model_config = ConfigDict(frozen=True)

    template_tab: str
    target_title: str
    new_sheet_id: int
    dropdown_columns_verified: int = Field(..., ge=0)
