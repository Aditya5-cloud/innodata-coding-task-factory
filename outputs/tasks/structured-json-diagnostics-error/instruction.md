# Add structured JSON formatting and machine-readable error payload generation to ClickException and UsageError

Repository: `pallets/click`

## Overview
Click currently formats command-line exceptions exclusively as plain text error messages sent to stderr or handled via string representations. Programmatic wrappers, API integrations, and automated test harnesses require structured, machine-readable JSON error payloads containing metadata such as error codes, parameter names, command context, and formatted messages.

## Public API & Interaction Surface
- `src/click/exceptions.py` (`ClickException`): `def to_dict(self) -> dict[str, t.Any]` — Returns a structured dictionary representation of the exception containing keys: 'error', 'message', and 'exit_code'.
- `src/click/exceptions.py` (`UsageError`): `def to_dict(self) -> dict[str, t.Any]` — Extends ClickException.to_dict to include usage error context details such as command name, command path, and context information when available.
- `src/click/exceptions.py` (`BadParameter`): `def to_dict(self) -> dict[str, t.Any]` — Extends UsageError.to_dict to include specific parameter metadata, including the parameter name or hint.

## Functional Requirements
1. Every instance of ClickException must implement a `to_dict(self) -> dict[str, t.Any]` method returning a dictionary containing at least 'error' (str), 'message' (str), and 'exit_code' (int).
2. UsageError.to_dict() must include additional keys for context-related metadata when `ctx` is provided, including 'command_path' and 'usage'.
3. BadParameter.to_dict() must include 'parameter' key representing the parameter hint or name when associated with a parameter or param_hint.
4. Nested or chained exceptions (such as `__cause__` or `__context__`) must be formatted cleanly and included under a 'cause' or nested error key in the resulting dictionary when present.

## Edge Cases
- Exceptions raised without an associated parameter or context must gracefully omit parameter and context fields without raising KeyError or AttributeError.
- Nested or chained exceptions formatting cleanly into structured JSON dictionaries even when inner exceptions are standard Python exceptions rather than ClickException instances.

## Backward Compatibility & Constraints
- Existing exception initialization signatures, attributes (`message`, `exit_code`, `ctx`, `param`, `param_hint`), `format_message()`, and `show()` methods must remain fully backward-compatible.
- Plain text output behavior via `show()` and string formatting (`__str__`) must remain completely unchanged.
- Do not break any existing repository behavior or existing tests.
- Implementation must remain self-contained without external network calls.

## Acceptance Criteria
- Calling `to_dict()` on a generic `ClickException('msg')` returns `{'error': 'ClickException', 'message': 'msg', 'exit_code': 1}`.
- Calling `to_dict()` on a `UsageError` with a context returns a dictionary containing 'command_path', 'usage', 'message', 'error', and 'exit_code'.
- Calling `to_dict()` on a `BadParameter` correctly serializes the parameter hint and validation error message into the dictionary structure.
