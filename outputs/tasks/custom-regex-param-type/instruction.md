# Add RegExPattern ParamType for regular expression matching and named capture group extraction

Repository: `pallets/click`

## Overview
Click lacks a built-in parameter type that validates option and argument inputs against a regular expression pattern and optionally extracts named capture groups into structured dictionaries or matched strings, requiring developers to write custom validation logic boilerplate.

## Public API & Interaction Surface
- `src/click/types.py` (`RegExPattern`): `class RegExPattern(ParamType[str | dict[str, str], str | re.Pattern[str]])` — A new ParamType subclass that compiles a regular expression on initialization and validates string inputs against it, supporting optional named capture group extraction.

## Functional Requirements
1. Implement the RegExPattern class inheriting from ParamType, accepting a regular expression pattern (either as a string or a pre-compiled re.Pattern) and an optional boolean flag 'group_dict' defaulting to False.
2. Compile the regular expression using re.compile during initialization, raising an appropriate exception if an invalid regular expression pattern string is supplied.
3. In the convert method, accept string inputs or pre-compiled pattern inputs, match them against the compiled regular expression, and raise a BadParameter error if the input fails to match.
4. When group_dict is True and the regular expression contains named capture groups, return a dictionary of named capture groups extracted from the match; otherwise return the matched string (or full match / string value as appropriate).

## Edge Cases
- Handling invalid regular expression patterns passed to RegExPattern constructor by raising a ValueError or BadParameter.
- Handling inputs that do not match the configured regular expression pattern by invoking fail with a clear descriptive error message.
- Handling group_dict=True when the regular expression defines no named capture groups or when passed pre-compiled patterns.

## Backward Compatibility & Constraints
- Existing ParamType subclasses and helper functions remain fully unchanged and backward compatible.
- Type annotations and core parameter parsing behavior for existing parameter types are unaffected.
- Do not break any existing repository behavior or existing tests.
- Implementation must remain self-contained without external network calls.

## Acceptance Criteria
- RegExPattern successfully validates inputs matching the specified regular expression and returns the matched string value when group_dict is False.
- RegExPattern extracts named capture groups into a dictionary when group_dict is True.
- Invalid inputs correctly trigger a BadParameter exception with helpful mismatch details.
