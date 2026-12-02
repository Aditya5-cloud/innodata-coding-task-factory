import pytest
import click
from click.exceptions import ClickException, UsageError, BadParameter
from click.core import Context

def test_click_exception_to_dict():
    exc = ClickException('custom error message')
    d = exc.to_dict()
    assert d == {
        'error': 'ClickException',
        'message': 'custom error message',
        'exit_code': 1,
    }

def test_usage_error_to_dict_with_context():
    @click.command('my-cmd')
    @click.option('--foo')
    def cli(foo):
        pass

    ctx = Context(cli, info_name='my-cmd')
    exc = UsageError('missing foo', ctx=ctx)
    d = exc.to_dict()
    
    assert 'error' in d
    assert d['error'] == 'UsageError'
    assert d['message'] == 'missing foo'
    assert d['exit_code'] == 2
    assert 'command_path' in d
    assert 'usage' in d
    assert 'my-cmd' in d['command_path']

def test_usage_error_to_dict_without_context():
    exc = UsageError('orphan usage error')
    d = exc.to_dict()
    assert d['error'] == 'UsageError'
    assert d['message'] == 'orphan usage error'
    assert d['exit_code'] == 2
    assert 'command_path' not in d
    assert 'usage' not in d

def test_bad_parameter_to_dict():
    @click.command('test-cli')
    @click.option('--count', type=int)
    def cli(count):
        pass

    ctx = Context(cli, info_name='test-cli')
    param = cli.params[0]
    exc = BadParameter('invalid integer value', ctx=ctx, param=param, param_hint='--count')
    d = exc.to_dict()
    
    assert d['error'] == 'BadParameter'
    assert 'invalid integer value' in d['message']
    assert d['exit_code'] == 2
    assert d.get('parameter') == '--count'
    assert 'command_path' in d

def test_bad_parameter_to_dict_no_param_hint():
    exc = BadParameter('some bad value')
    d = exc.to_dict()
    assert d['error'] == 'BadParameter'
    assert 'some bad value' in d['message']
    assert 'parameter' not in d

def test_nested_or_chained_exceptions():
    try:
        try:
            raise ValueError('inner standard exception')
        except ValueError as e:
            raise ClickException('outer click exception') from e
    except ClickException as outer:
        d = outer.to_dict()
        assert d['error'] == 'ClickException'
        assert d['message'] == 'outer click exception'
        assert 'cause' in d or 'nested' in str(d).lower()
