import pytest
import click
from click.core import Group, Context
from click.testing import CliRunner


def test_group_init_with_middlewares():
    executed = []

    def mw1(ctx, call_next):
        executed.append("mw1_pre")
        res = call_next()
        executed.append("mw1_post")
        return res

    @click.group(cls=Group, middlewares=[mw1])
    def cli():
        pass

    @cli.command()
    def sub():
        executed.append("sub")

    runner = CliRunner()
    result = runner.invoke(cli, ["sub"], standalone_mode=False)
    assert result.exit_code == 0
    assert executed == ["mw1_pre", "sub", "mw1_post"]


def test_group_middleware_decorator_variants():
    log = []

    @click.group()
    def cli():
        pass

    @cli.middleware
    def mw_bare(ctx, call_next):
        log.append("bare_pre")
        val = call_next()
        log.append(
            "bare_post"
        )
        return val

    @cli.middleware()
    def mw_called(ctx, call_next):
        log.append("called_pre")
        val = call_next()
        log.append("called_post")
        return val

    def mw_direct(ctx, call_next):
        log.append("direct_pre")
        val = call_next()
        log.append("direct_post")
        return val

    registered = cli.middleware(mw_direct)
    assert registered is mw_direct

    @cli.command()
    def hello():
        log.append("cmd")

    runner = CliRunner()
    result = runner.invoke(cli, ["hello"], standalone_mode=False)
    assert result.exit_code == 0

    # FIFO order: bare, called, direct
    # Outermost runs pre first, post last.
    assert log == [
        "bare_pre",
        "called_pre",
        "direct_pre",
        "cmd",
        "direct_post",
        "called_post",
        "bare_post",
    ]


def test_middleware_inspects_context_and_modifies_state():
    @click.group()
    def cli():
        pass

    @cli.middleware
    def add_meta(ctx, call_next):
        ctx.meta["interceptor"] = "active"
        return call_next()

    @cli.command()
    @click.pass_context
    def show(ctx):
        click.echo(f"meta={ctx.meta.get('interceptor')}")

    runner = CliRunner()
    result = runner.invoke(cli, ["show"], standalone_mode=False)
    assert result.exit_code == 0
    assert "meta=active" in result.output


def test_middleware_raises_exception_bypasses_subcommand():
    sub_executed = []

    @click.group()
    def cli():
        pass

    @cli.middleware
    def failing_mw(ctx, call_next):
        raise RuntimeError("middleware blocked execution")

    @cli.command()
    def sub():
        sub_executed.append(True)

    runner = CliRunner()
    result = runner.invoke(cli, ["sub"], standalone_mode=False)
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    assert "middleware blocked execution" in str(result.exception)
    assert sub_executed == []


def test_middleware_catch_and_modify_exception():
    @click.group()
    def cli():
        pass

    @cli.middleware
    def error_handler(ctx, call_next):
        try:
            return call_next()
        except ValueError:
            click.echo("caught value error in middleware")
            return 42

    @click.command()
    def raise_err():
        raise ValueError("bad value")

    cli.add_command(raise_err)

    runner = CliRunner()
    result = runner.invoke(cli, ["raise-err"], standalone_mode=False)
    assert result.exit_code == 0
    assert "caught value error in middleware" in result.output
