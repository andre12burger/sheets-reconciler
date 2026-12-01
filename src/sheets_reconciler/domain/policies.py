"""Pure column ownership, row-skip, and Chip vocabulary validation policies."""

from __future__ import annotations

from sheets_reconciler.domain.exceptions import ChipVocabularyError
from sheets_reconciler.domain.models import (
    BoolCell,
    ChipVocabulary,
    ColumnOwner,
    ColumnSchema,
    ColumnType,
    EmptyCell,
    FormulaCell,
    NumberCell,
    SkipRowsSpec,
    StringCell,
    TypedCellValue,
)

RawCellScalar = str | int | float | bool | None


def col_letter_to_index(col: str) -> int:
    """Convert an A1 column letter (e.g. 'A', 'J', 'AA') into a 0-based column index."""
    idx = 0
    for ch in col.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def index_to_col_letter(index: int) -> str:
    """Convert a 0-based column index into an A1 column letter."""
    n = index + 1
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def should_skip_row(remote_row: list[RawCellScalar], skip_spec: SkipRowsSpec | None) -> bool:
    """Return True if a remote row matches skip_rows_when."""
    if skip_spec is None:
        return False
    for col_letter in skip_spec.formula_in_any_column:
        col_idx = col_letter_to_index(col_letter)
        if col_idx < len(remote_row):
            val = remote_row[col_idx]
            if isinstance(val, str) and val.startswith("="):
                return True
    return False


def validate_chip_value(
    value: str,
    vocab_name: str,
    vocabularies: dict[str, ChipVocabulary],
    column_name: str,
) -> None:
    """Validate a single-select or multi-select Dropdown Chip value against its fixed vocabulary."""
    vocab = vocabularies.get(vocab_name)
    if vocab is None:
        raise ChipVocabularyError(
            f"Unknown chip vocabulary '{vocab_name}' referenced by column '{column_name}'."
        )
    allowed = set(vocab.values)
    if vocab.mode == "single":
        if value not in allowed:
            raise ChipVocabularyError(
                f"Invalid chip value '{value}' for column '{column_name}'. "
                f"Allowed ({vocab_name}): {sorted(allowed)}"
            )
    else:
        tokens = [tok.strip() for tok in value.split(",") if tok.strip()]
        if not tokens:
            raise ChipVocabularyError(f"Empty multi-select chip value for column '{column_name}'.")
        invalid = [tok for tok in tokens if tok not in allowed]
        if invalid:
            raise ChipVocabularyError(
                f"Invalid multi-select chip token(s) {invalid} for column '{column_name}'. "
                f"Allowed ({vocab_name}): {sorted(allowed)}"
            )


def to_typed_cell(
    raw_value: RawCellScalar,
    col_schema: ColumnSchema,
    vocabularies: dict[str, ChipVocabulary],
) -> TypedCellValue:
    """Convert a Python scalar into a validated TypedCellValue for Sheets updateCells."""
    if raw_value is None or raw_value == "":
        return EmptyCell()

    ctype = col_schema.type
    if ctype in (ColumnType.FORMULA, ColumnType.HYPERLINK):
        s_val = str(raw_value)
        if s_val.startswith("="):
            return FormulaCell(value=s_val)
        return StringCell(value=s_val)

    if ctype == ColumnType.BOOL:
        return BoolCell(value=bool(raw_value))

    if ctype == ColumnType.INT:
        if isinstance(raw_value, bool):
            return NumberCell(value=int(raw_value))
        if isinstance(raw_value, (int, float)):
            return NumberCell(value=int(raw_value))
        s_val = str(raw_value).strip()
        if s_val.lstrip("-").isdigit():
            return NumberCell(value=int(s_val))
        return StringCell(value=s_val)

    if ctype in (ColumnType.FLOAT, ColumnType.PERCENT_RATIO):
        if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
            return NumberCell(value=float(raw_value))
        return NumberCell(value=float(str(raw_value).replace(",", ".")))

    if ctype == ColumnType.CHIP:
        s_val = str(raw_value).strip()
        if col_schema.vocab:
            validate_chip_value(s_val, col_schema.vocab, vocabularies, col_schema.name)
        return StringCell(value=s_val)

    return StringCell(value=str(raw_value))


def resolve_cell_ownership(
    col_schema: ColumnSchema,
    desired_value: RawCellScalar,
    remote_value: RawCellScalar,
    vocabularies: dict[str, ChipVocabulary],
) -> tuple[TypedCellValue | None, bool]:
    """Apply column ownership policy to determine the reconciled cell value."""
    owner = col_schema.owner

    if owner == ColumnOwner.HUMAN:
        preserved = remote_value is not None and str(remote_value).strip() != ""
        return None, preserved

    if owner == ColumnOwner.AGENT_PROMOTE_ONLY:
        remote_str = "" if remote_value is None else str(remote_value).strip()
        desired_str = "" if desired_value is None else str(desired_value).strip()
        if remote_str in col_schema.preserve_values:
            return None, True
        if desired_str == "Yes" and remote_str != "Yes":
            return to_typed_cell("Yes", col_schema, vocabularies), False
        return None, False

    if owner == ColumnOwner.HUMAN_PRESERVE_IF_PREFIXED:
        remote_str = "" if remote_value is None else str(remote_value).strip()
        prefix = col_schema.prefix or "[HUMAN]"
        if remote_str.startswith(prefix):
            return None, True
        return to_typed_cell(desired_value, col_schema, vocabularies), False

    return to_typed_cell(desired_value, col_schema, vocabularies), False
