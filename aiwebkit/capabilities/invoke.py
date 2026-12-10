"""Check arguments against a capability's input schema and call it.

``invoke`` turns checked JSON arguments into the Python call: ``{"$step": name}`` becomes
the object in ``results[name]``, a limits or policy object becomes its dataclass, and a
list becomes the tuple the function expects. Gates:

* ``gate_scope == "call"`` (``web.search``, ``web.fetch``): refused with
  ``ApprovalRequiredError`` unless ``approve=True``;
* ``gate_scope == "plan"`` (``web.session.search``, ``web.session.fetch``): runs when the
  session's research plan was approved by a person (``ResearchSession.approve``) or
  ``approve=True``; the session's budget still applies.

The caller (a person, or the program acting for one) decides; never the agent alone. A
fetch policy carrying the test-only loopback switch is refused here whatever its origin.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Mapping
from typing import Any

from .._jsonschema import validate_instance
from ..errors import ApprovalRequiredError, InvalidParameterError
from ..fetch import FetchPolicy
from .types import Capability, ParamKind

__all__ = ["invoke", "result_to_json", "validate_instance"]


def _members(tp: Any) -> list[Any]:
    origin = typing.get_origin(tp)
    if origin is typing.Union or origin is types.UnionType:
        return [m for a in typing.get_args(tp) for m in _members(a)]
    return [tp]


def _convert(tp: Any, value: Any) -> Any:
    """A checked JSON value as the Python value the hint ``tp`` asks for."""
    for member in _members(tp):
        if (
            isinstance(member, type)
            and dataclasses.is_dataclass(member)
            and isinstance(value, dict)
        ):
            hints = typing.get_type_hints(member)
            return member(**{k: _convert(hints[k], v) for k, v in value.items()})
        origin = typing.get_origin(member)
        if isinstance(value, list) and origin in (tuple, frozenset, set, list):
            args = [a for a in typing.get_args(member) if a is not Ellipsis]
            item = args[0] if args else Any
            return origin(_convert(item, v) for v in value)
    return value


def _lookup(results: Mapping[str, Any] | None, ref: Any, name: str) -> Any:
    key = ref["$step"]
    if results is None or key not in results:
        raise InvalidParameterError(f"{name}: no earlier result named {key!r} in results")
    return results[key]


def invoke(
    capability: Capability,
    arguments: Mapping[str, Any],
    *,
    results: Mapping[str, Any] | None = None,
    approve: bool = False,
) -> Any:
    """Call ``capability`` with JSON ``arguments``; returns the Python result object (see
    ``result_to_json`` for its JSON form).

    Raises ``InvalidParameterError`` for arguments that break the input schema or name a
    missing earlier result, ``ApprovalRequiredError`` for a gated capability without the
    approval its scope needs, and whatever the function itself raises (``AIWebKitError``
    subclasses with stable codes).
    """
    errors = validate_instance(capability.input_schema, dict(arguments))
    if errors:
        raise InvalidParameterError(f"{capability.id}: " + "; ".join(errors[:5]))
    fn = capability.call
    if fn is None:
        raise InvalidParameterError(f"{capability.id}: no callable attached")
    hints = typing.get_type_hints(fn)
    kwargs: dict[str, Any] = {}
    target: Any = None
    for spec in capability.params:
        if spec.name not in arguments:
            continue
        value = arguments[spec.name]
        if spec.kind == ParamKind.STEP:
            value = _lookup(results, value, spec.name)
            if type(value).__name__ != spec.step_type:
                raise InvalidParameterError(
                    f"{spec.name}: expected a {spec.step_type}, got {type(value).__name__}"
                )
            if spec.name == capability.bound_to:
                target = value
                continue
        else:
            value = _convert(hints.get(spec.name, Any), value)
        if isinstance(value, FetchPolicy) and value.test_allow_loopback:
            raise InvalidParameterError(
                "a test-only fetch policy cannot be used through a tool call"
            )
        kwargs[spec.name] = value
    if capability.gated:
        plan_ok = (
            capability.gate_scope == "plan"
            and target is not None
            and bool(getattr(target, "approved", False))
        )
        if not (approve or plan_ok):
            raise ApprovalRequiredError(
                f"{capability.id} needs a person's approval: {capability.gate_reason}; "
                + (
                    "approve the research plan (ResearchSession.approve) or this call"
                    if capability.gate_scope == "plan"
                    else "call again with approve=True once approved"
                )
            )
        if capability.gate_scope == "plan" and approve:
            kwargs["approve"] = True
    if capability.bound_to:
        return getattr(target, fn.__name__)(**kwargs)
    return fn(**kwargs)


def result_to_json(result: Any) -> Any:
    """The JSON form of a capability result: ``to_dict()`` when it has one, lists element
    by element, plain values as they are."""
    if hasattr(result, "to_dict"):
        return result.to_dict()
    if isinstance(result, list | tuple):
        return [result_to_json(r) for r in result]
    return result
