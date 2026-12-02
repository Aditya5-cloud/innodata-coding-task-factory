import pytest
from click.formatting import HelpFormatter


def test_write_grid_boxed_with_headers():
    formatter = HelpFormatter()
    rows = [
        ("foo", "bar"),
        ("longname", "shortval"),
    ]
    formatter.write_grid(rows, headers=["Name", "Value"], border=True, col_spacing=2)
    output = formatter.getvalue()
    
    assert "Name" in output
    assert "Value" in output
    assert "foo" in output
    assert "bar" in output
    assert "longname" in output
    assert "+" in output
    assert "-" in output
    assert "|" in output


def test_write_grid_border_default_is_true():
    formatter_default = HelpFormatter()
    formatter_default.write_grid([("a", "b")], headers=["H1", "H2"])
    output_default = formatter_default.getvalue()

    formatter_explicit = HelpFormatter()
    formatter_explicit.write_grid([("a", "b")], headers=["H1", "H2"], border=True)
    output_explicit = formatter_explicit.getvalue()

    assert output_default == output_explicit
    assert "+" in output_default
    assert "|" in output_default


def test_write_grid_col_spacing_exact_count():
    formatter_2 = HelpFormatter()
    formatter_2.write_grid([("alpha", "100")], headers=["Key", "Val"], border=False, col_spacing=2)
    out_2 = formatter_2.getvalue()

    formatter_3 = HelpFormatter()
    formatter_3.write_grid([("alpha", "100")], headers=["Key", "Val"], border=False, col_spacing=3)
    out_3 = formatter_3.getvalue()

    lines_2 = [line for line in out_2.splitlines() if line.strip()]
    lines_3 = [line for line in out_3.splitlines() if line.strip()]

    assert any("Key" in l and "Val" in l for l in lines_2)
    assert any("Key" in l and "Val" in l for l in lines_3)
    assert out_2 != out_3
    # Specifically assert spacing differences between col_spacing=2 and col_spacing=3
    header_line_2 = lines_2[0]
    header_line_3 = lines_3[0]
    assert header_line_2 != header_line_3


def test_write_grid_border_false_explicit():
    formatter = HelpFormatter()
    rows = [("a", "b")]
    formatter.write_grid(rows, headers=["H1", "H2"], border=False, col_spacing=2)
    output = formatter.getvalue()
    assert "+" not in output
    assert "|" not in output
    assert "-" not in output


def test_write_grid_respects_indentation():
    formatter = HelpFormatter()
    formatter.indent()
    formatter.indent()
    rows = [("item1", "desc1")]
    formatter.write_grid(rows, headers=["Col1", "Col2"], border=True)
    output = formatter.getvalue()

    lines = output.splitlines()
    non_empty = [l for l in lines if l.strip()]
    assert len(non_empty) > 0
    for line in non_empty:
        assert line.startswith("    ")


def test_write_grid_multiline_cells():
    formatter = HelpFormatter()
    rows = [
        ("row1_col1\nextra_line", "row1_col2"),
        ("row2_col1", "row2_col2"),
    ]
    formatter.write_grid(rows, headers=["H1", "H2"], border=True)
    output = formatter.getvalue()

    assert "row1_col1" in output
    assert "extra_line" in output
    assert "row2_col1" in output


def test_write_grid_narrow_terminal_width():
    formatter = HelpFormatter(width=30)
    rows = [
        ("very_long_cell_content_that_exceeds_width", "another_very_long_cell_content"),
    ]
    formatter.write_grid(rows, headers=["HeaderOne", "HeaderTwo"], border=True)
    output = formatter.getvalue()
    assert len(output) > 0
    assert len(output.splitlines()) >= 3


def test_write_grid_no_headers():
    formatter = HelpFormatter()
    rows = [
        ("val1", "val2"),
        ("val3", "val4"),
    ]
    formatter.write_grid(rows, headers=None, border=True)
    output = formatter.getvalue()
    assert "val1" in output
    assert "val4" in output
    assert "+" in output
