# Add custom grid and boxed table layout formatting capabilities to HelpFormatter

Repository: `pallets/click`

## Overview
Click's HelpFormatter currently supports definition lists via write_dl, but lacks methods for rendering structured grid tables, boxed tables, and custom border/alignment-styled multi-column tabular data essential for advanced CLI help outputs.

## Public API & Interaction Surface
- `src/click/formatting.py` (`HelpFormatter`): `write_grid(self, rows: cabc.Iterable[tuple[str, ...]], headers: cabc.Sequence[str] | None = None, border: bool = True, col_spacing: int = 2) -> None` — Renders a structured grid table with optional headers, customizable borders, and automatic column alignment into the formatter buffer.

## Functional Requirements
1. HelpFormatter must provide a `write_grid` method accepting `rows` (an iterable of tuples of strings), optional `headers` (a sequence of strings), `border` (a boolean defaulting to True), and `col_spacing` (an integer defaulting to 2).
2. The `write_grid` method must compute column widths dynamically using cell content lengths (via `term_len`), respecting the current indentation level of the `HelpFormatter` instance.
3. When `border` is True, `write_grid` must draw standard box-drawing characters (or clean ASCII/Unicode borders such as `|`, `-`, `+`) around table cells and separate headers from data rows.
4. When `border` is False, `write_grid` must format columns separated by `col_spacing` spaces without surrounding box borders.
5. Multi-line cell values within table grid rows must be correctly split and wrapped across multiple internal line segments per row so that column vertical alignment is preserved.

## Edge Cases
- Handling multi-line cell values within table grid rows by wrapping or splitting lines appropriately without corrupting table borders or column alignments.
- Column wrapping and truncation when the available terminal width or `self.width` is smaller than the requested table width, ensuring graceful scaling or wrapping of wide cells.

## Backward Compatibility & Constraints
- All existing HelpFormatter methods (`write`, `indent`, `dedent`, `write_usage`, `write_heading`, `write_paragraph`, `write_text`, `write_dl`, `section`, `indentation`, `getvalue`) must retain their exact signatures, behaviors, and output formats.
- Do not break any existing repository behavior or existing tests.
- Implementation must remain self-contained without external network calls.

## Acceptance Criteria
- Calling `formatter.write_grid(rows, headers=['Name', 'Value'])` correctly appends the formatted boxed or grid table to `formatter.buffer` with appropriate header separation and cell padding.
- Disabling borders via `border=False` produces an aligned tabular column output matching the requested column spacing and current indentation level.
