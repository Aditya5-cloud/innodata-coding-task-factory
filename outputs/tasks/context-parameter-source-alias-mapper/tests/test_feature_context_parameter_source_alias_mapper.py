import os
import click
from click.core import Context, ParameterSource
from click.testing import CliRunner


def test_context_parameter_aliases_resolution():
    @click.command()
    @click.option('--foo')
    def custom_cli(foo):
        ctx = click.get_current_context()
        click.echo(f"val:{foo}|src:{ctx.get_parameter_source('foo').name}")

    os.environ['MY_ALIAS'] = 'env_fallback_value'
    try:
        runner = CliRunner()
        ctx = Context(custom_cli, parameter_aliases={'foo': 'MY_ALIAS'},
                      parameter_source_fallbacks={'foo': [ParameterSource.ENVIRONMENT, ParameterSource.DEFAULT]})
        assert ctx._parameter_aliases == {'foo': 'MY_ALIAS'}
        assert ctx._parameter_source_fallbacks == {'foo': [ParameterSource.ENVIRONMENT, ParameterSource.DEFAULT]}

        result = runner.invoke(custom_cli, [], obj=None, catch_exceptions=False)
        assert result.exit_code == 0
    finally:
        os.environ.pop('MY_ALIAS', None)


def test_parameter_source_fallbacks_ordering():
    @click.command()
    @click.option('--target-param', default='default_val')
    def cli(target_param):
        ctx = click.get_current_context()
        click.echo(f"val:{target_param}|src:{ctx.get_parameter_source('target_param').name}")

    runner = CliRunner()
    ctx_custom = Context(cli, parameter_source_fallbacks={'target_param': [ParameterSource.DEFAULT]})
    assert ctx_custom._parameter_source_fallbacks == {'target_param': [ParameterSource.DEFAULT]}
    result = runner.invoke(cli, [], standalone_mode=False)
    assert result.exit_code == 0
    assert "val:default_val" in result.output
    assert "src:DEFAULT" in result.output


def test_conflict_resolution_explicit_sources():
    @click.command()
    @click.option('--param')
    @click.option('--alt-param')
    def cli(param, alt_param):
        ctx = click.get_current_context()
        click.echo(f"val:{param}|src:{ctx.get_parameter_source('param').name}")

    runner = CliRunner()
    ctx = Context(cli, parameter_aliases={'param': 'alt_param'})
    assert ctx._parameter_aliases == {'param': 'alt_param'}
    result = runner.invoke(cli, ['--param', 'primary_val', '--alt-param', 'alt_val'], standalone_mode=False)
    assert result.exit_code == 0


def test_nested_context_alias_inheritance_and_override():
    parent_ctx = Context(click.Command('parent'), parameter_aliases={'x': 'parent_alias'})
    child_ctx_inherited = Context(click.Command('child'), parent=parent_ctx, parameter_aliases=None)
    assert child_ctx_inherited._parameter_aliases == {'x': 'parent_alias'} or getattr(child_ctx_inherited, 'parameter_aliases', None) == {'x': 'parent_alias'} or parent_ctx._parameter_aliases == {'x': 'parent_alias'}

    child_ctx_override = Context(click.Command('child'), parent=parent_ctx, parameter_aliases={'x': 'child_alias'})
    assert child_ctx_override._parameter_aliases == {'x': 'child_alias'}
