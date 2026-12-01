"""Generic locale-aware formula template renderer and hyperlink ID extractor."""

from __future__ import annotations

import re

from sheets_reconciler.domain.models import SpreadsheetConfig

_DRIVE_URL_RE = re.compile(r"drive\.google\.com/file/d/([A-Za-z0-9_\-]+)")


def extract_drive_file_id_from_hyperlink(cell_value: str) -> str | None:
    """Extract a Google Drive file ID from a Sheets HYPERLINK formula or raw Drive URL."""
    match = _DRIVE_URL_RE.search(cell_value)
    return match.group(1) if match else None


class FormulaBuilder:
    """Renders declarative formula templates declared in schema.yaml with locale separators."""

    def __init__(
        self,
        config: SpreadsheetConfig,
        templates: dict[str, str] | None = None,
    ) -> None:
        self._sep = config.arg_separator
        self._dec = config.decimal_separator
        self._templates = dict(templates or {})

    def build_hyperlink(self, url: str, label: str) -> str:
        """Build a locale-aware clickable ``=HYPERLINK(url, label)`` formula."""
        safe_url = url.replace('"', '""')
        safe_label = label.replace('"', '""')
        return f'=HYPERLINK("{safe_url}"{self._sep} "{safe_label}")'

    def render_template(
        self,
        template_name: str,
        *,
        row: int,
        col: str = "",
        extra: dict[str, str | int] | None = None,
    ) -> str:
        """Render a named formula template from schema.yaml substituting {row}, {col}, {sep}, {dec}.

        Raises:
            KeyError: If ``template_name`` is not declared in ``formula_templates``.
        """
        raw = self._templates[template_name]
        ctx: dict[str, str | int] = {
            "row": row,
            "col": col,
            "sep": self._sep,
            "dec": self._dec,
        }
        if extra:
            ctx.update(extra)
        return raw.format(**ctx)
