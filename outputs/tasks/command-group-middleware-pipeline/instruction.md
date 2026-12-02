# Add middleware interception hooks to Group command dispatch and invocation lifecycle

Repository: `pallets/click`

## Overview
Click groups lack an interception mechanism to run custom setup, logging, or timing logic around subcommand execution without manually wrapping subcommand callbacks or subclassing Group. We need to add a robust middleware registration and decorator method on Group that intercepts subcommand invocation.

## Public API & Interaction Surface
- `src/click/core.py` (`Group`): `def middleware(self, __func: t.Callable[..., t.Any] | None = None) -> t.Callable[..., t.Any]` — Decorator method on Group to register a middleware function that intercepts subcommand invocation.
- `src/click/core.py` (`Group`): `def __init__(self, *args: t.Any, middlewares: cabc.Sequence[t.Callable[..., t.Any]] | None = None, **kwargs: t.Any) -> None` — Accepts an optional initial sequence of middleware functions in Group initialization.

## Functional Requirements
1. Group must maintain an ordered collection of registered middleware callables.
2. The Group.middleware method must support both usage as a decorator (@group.middleware) and direct registration.
3. Each middleware callable must accept the exact signature `middleware_fn(ctx: Context, call_next: t.Callable[[], t.Any]) -> t.Any`, where `ctx` is the current Context and `call_next` is a zero-argument callable invoking the subsequent middleware or ultimate subcommand invocation.
4. Middleware execution must follow FIFO order (first registered middleware runs outermost, executing its pre-invocation logic first and post-invocation logic last).
5. If a middleware raises an exception, subcommand execution and downstream middleware must be bypassed, propagating the exception outward.

## Edge Cases
- Middleware raising an exception before invoking call_next bypasses subcommand execution entirely and triggers standard error handling/exit propagation.
- Multiple registered middleware execute in strict FIFO order, correctly nesting their pre- and post-invocation phases.

## Backward Compatibility & Constraints
- Existing Group instantiation and subcommand invocation without any registered middleware must behave identically to standard Click releases.
- Do not break any existing repository behavior or existing tests.
- Implementation must remain self-contained without external network calls.

## Acceptance Criteria
- Calling `group.middleware` registers a valid middleware function that successfully intercepts group invocation and subcommand dispatch.
- Middleware can inspect the invocation context, modify state, or catch/raise exceptions around `call_next()`.
