# Add custom parameter source mapping and alias fallback rules to Context resolution

Repository: `pallets/click`

## Overview
Click lacks built-in mechanisms for Context-level parameter source fallback rules and name/environment variable aliasing. CLI developers need the ability to configure alias chains and parameter source source mapping rules so parameters missing from direct arguments can automatically transparently query aliased environment variables or secondary config keys while accurately tracking ParameterSource metadata.

## Public API & Interaction Surface
- `src/click/core.py` (`Context`): `parameter_aliases: cabc.Mapping[str, str | list[str]] | None = None, parameter_source_fallbacks: cabc.Mapping[str, list[ParameterSource]] | None = None` — Adds parameter_aliases and parameter_source_fallbacks configuration parameters to Context.__init__ and stores them as instance attributes _parameter_aliases and _parameter_source_fallbacks.
- `src/click/core.py` (`Context`): `get_parameter_source(self, name: str) -> ParameterSource` — Extends get_parameter_source to consult parameter aliases and fallback source mapping rules when resolving parameter source provenance.

## Functional Requirements
1. Context must accept `parameter_aliases` (mapping primary parameter names to alternative parameter names or environment variable names) and `parameter_source_fallbacks` (mapping parameter names to ordered fallback sequences of ParameterSource values) in its constructor.
2. When querying parameter values or parameter sources via Context methods, if a parameter is missing from the primary source, resolution must transparently check configured aliases and fallback rules.
3. ParameterSource tracking tags must correctly reflect the actual source from which the value was retrieved during fallback resolution.
4. Conflict resolution must respect priority order when both primary and alias sources are present with different values, favoring more explicit sources or explicit configuration order.

## Edge Cases
- Conflict resolution when both primary and alias sources are present with different values
- Preserving correct ParameterSource tracking tags during fallback resolution when nested contexts inherit or override parameter aliases

## Backward Compatibility & Constraints
- Existing Context initialization parameters and default behaviors must remain fully backwards compatible when `parameter_aliases` and `parameter_source_fallbacks` are not provided (defaulting to None).
- Standard ParameterSource enum values and comparisons must continue to function unchanged.
- Do not break any existing repository behavior or existing tests.
- Implementation must remain self-contained without external network calls.

## Acceptance Criteria
- Instantiating Context with `parameter_aliases` successfully resolves parameter values from aliased keys when primary keys are absent.
- Instantiating Context with `parameter_source_fallbacks` correctly orders and queries parameter sources according to the fallback sequence.
- Calling `ctx.get_parameter_source(name)` returns the correct ParameterSource enum member for aliased and fallback-resolved parameters.
