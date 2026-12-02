import re
import pytest
import click
from click.types import RegExPattern
from click.exceptions import BadParameter
from click.testing import CliRunner


def test_regex_pattern_init_invalid():
    # Invalid regex pattern should raise ValueError or similar compilation error
    with pytest.raises((ValueError, re.error)):
        RegExPattern(r"[")


def test_regex_pattern_match_string_success():
    param = RegExPattern(r"^[a-z]+[0-9]+$")
    val = param.convert("abc123", None, None)
    assert val == "abc123"


def test_regex_pattern_match_failure():
    param = RegExPattern(r"^[0-9]+$")
    with pytest.raises(BadParameter) as exc_info:
        param.convert("not-a-number", None, None)
    assert "not-a-number" in str(exc_info.value)


def test_regex_pattern_group_dict_extraction():
    param = RegExPattern(r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})", group_dict=True)
    val = param.convert("2023-10-25", None, None)
    assert isinstance(val, dict)
    assert val == {"year": "2023", "month": "10", "day": "25"}


def test_regex_pattern_group_dict_no_named_groups():
    param = RegExPattern(r"\d{4}-\d{2}-\d{2}", group_dict=True)
    val = param.convert("2023-10-25", None, None)
    # When no named capture groups, behavior should gracefully return the matched string or empty dict
    assert val == "2023-10-25" or val == {}


def test_regex_pattern_precompiled_pattern():
    pattern = re.compile(r"(?P<name>[A-Za-z]+)")
    param = RegExPattern(pattern, group_dict=True)
    val = param.convert("Click", None, None)
    assert val == {"name": "Click"}


def test_regex_pattern_cli_integration():
    @click.command()
    @click.option("--code", type=RegExPattern(r"^[A-Z]{3}-\d{3}$"))
    def cli(code):
        click.echo(f"CODE: {code}")

    runner = CliRunner()
    result = runner.invoke(cli, ["--code", "ABC-123"])
    assert result.exit_code == 0
    assert "CODE: ABC-123" in result.output

    result_fail = runner.invoke(cli, ["--code", "abc123"])
    assert result_fail.exit_code != 0
    assert "Error" in result_fail.output
