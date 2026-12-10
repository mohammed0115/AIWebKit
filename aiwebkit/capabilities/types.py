"""The capability record: what one public operation offers an agent.

A ``Capability`` is built from the function itself (signature, type hints, docstring, read
by ``aiwebkit.capabilities.introspect``) plus a short declaration in
``aiwebkit.capabilities.catalog`` (output schema, limits, codes, side effects, gate,
privacy notes, example). Field names follow the capability record of the sister kits, so
an agent reads every registry the same way.

What it does not do: run anything (``aiwebkit.capabilities.invoke`` does, on request).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "CAPABILITY_JSON_SCHEMA",
    "CAPABILITY_SCHEMA",
    "GATE_SCOPES",
    "Capability",
    "ParamKind",
    "ParamSpec",
    "SideEffect",
]

#: Schema id of ``Capability.to_dict()``.
CAPABILITY_SCHEMA = "aiwebkit.capability/1"
#: ``call``: every call needs approval; ``plan``: a session whose research plan a person
#: approved (``ResearchSession.approve``) runs it within its budget.
GATE_SCOPES: tuple[str, ...] = ("call", "plan")


class ParamKind:
    """How an agent supplies one argument. Plain strings, so they serialise as they are."""

    #: A JSON value checked against the generated schema (a limits object becomes the
    #: dataclass, a list becomes the tuple the function expects).
    VALUE = "value"
    #: ``{"$step": "<name>"}``: the result object of an earlier call.
    STEP = "step"


class SideEffect:
    """What a capability does outside its arguments and result."""

    #: Talks to the network (a search provider or a web site).
    NETWORK = "network"
    #: Changes a research session held in memory (no network, no files).
    SESSION_STATE = "session_state"
    #: Computes from its arguments only.
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """One argument of a capability as an agent supplies it."""

    name: str
    kind: str
    schema: dict[str, Any]
    required: bool
    description: str = ""
    #: For ``STEP`` arguments: the Python type of the result expected (``Document``).
    step_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "name": self.name,
            "kind": self.kind,
            "required": self.required,
            "description": self.description,
            "step_type": self.step_type or None,
        }


@dataclass(frozen=True, slots=True)
class Capability:
    """One public operation, described for discovery and calling.

    ``id``: stable ``web.<...>`` identifier. ``engine``: its family (``search``, ``fetch``,
    ``extract``, ``scan``, ``signals``, ``cite``, ``passages``, ``session``). ``function``:
    dotted path of the callable. ``summary``: first paragraph of its docstring.
    ``params``: arguments an agent may supply; ``hidden``: arguments left at their
    defaults, with the reason. ``output_schema`` / ``output_version``: schema id and version
    of the result's ``to_dict()``. ``limits``: limit classes with their defaults.
    ``codes``: note code families the result can carry. ``errors``: error codes it may
    raise. ``side_effects``: ``SideEffect`` values. ``gated``: needs a person's approval
    (``gate_reason`` says why, ``gate_scope`` whether per call or per approved plan).
    ``privacy``: what is sent where. ``extra``: optional package group always needed.
    """

    id: str
    engine: str
    function: str
    summary: str
    params: tuple[ParamSpec, ...]
    hidden: Mapping[str, str]
    output_type: str
    output_schema: str | None
    output_version: str | None
    limits: Mapping[str, Mapping[str, Any]]
    codes: tuple[str, ...]
    errors: tuple[str, ...]
    side_effects: tuple[str, ...]
    gated: bool
    gate_reason: str
    gate_scope: str | None
    privacy: tuple[str, ...]
    preconditions: tuple[str, ...]
    example: Mapping[str, Any]
    extra: str | None = None
    #: For a method: the ``STEP`` argument that holds the object it is called on.
    bound_to: str = ""
    certification: str = "NOT_CERTIFIED"
    call: Callable[..., Any] | None = field(default=None, repr=False, compare=False)

    @property
    def input_schema(self) -> dict[str, Any]:
        """JSON Schema (draft 2020-12) of the arguments object."""
        return {
            "type": "object",
            "properties": {p.name: p.schema for p in self.params},
            "required": [p.name for p in self.params if p.required],
            "additionalProperties": False,
        }

    def param(self, name: str) -> ParamSpec | None:
        """The argument called ``name``, if an agent may supply it."""
        for p in self.params:
            if p.name == name:
                return p
        return None

    def to_dict(self, *, available: bool | None = None) -> dict[str, Any]:
        """JSON-safe mapping with a ``schema`` key; ``available`` when known."""
        return {
            "schema": CAPABILITY_SCHEMA,
            "id": self.id,
            "engine": self.engine,
            "function": self.function,
            "summary": self.summary,
            "inputs": self.input_schema,
            "parameters": [p.to_dict() for p in self.params],
            "hidden_parameters": dict(self.hidden),
            "outputs": {
                "type": self.output_type,
                "schema": self.output_schema,
                "schema_version": self.output_version,
            },
            "limits": {k: dict(v) for k, v in self.limits.items()},
            "codes": list(self.codes),
            "errors": list(self.errors),
            "side_effects": list(self.side_effects),
            "gated": self.gated,
            "gate_reason": self.gate_reason,
            "gate_scope": self.gate_scope,
            "privacy": list(self.privacy),
            "preconditions": list(self.preconditions),
            "example": dict(self.example),
            "extra": self.extra,
            "available": available,
            "certification": self.certification,
        }


_TEXT: dict[str, Any] = {"type": "string"}
_TEXTS: dict[str, Any] = {"type": "array", "items": _TEXT}
_NULL_TEXT: dict[str, Any] = {"type": ["string", "null"]}

#: JSON Schema (draft 2020-12) of ``Capability.to_dict()`` (``docs/capability.schema.json``).
CAPABILITY_JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": CAPABILITY_SCHEMA,
    "type": "object",
    "required": [
        "schema",
        "id",
        "engine",
        "function",
        "summary",
        "inputs",
        "parameters",
        "hidden_parameters",
        "outputs",
        "limits",
        "codes",
        "errors",
        "side_effects",
        "gated",
        "gate_reason",
        "gate_scope",
        "privacy",
        "preconditions",
        "example",
        "extra",
        "available",
        "certification",
    ],
    "properties": {
        "schema": {"const": CAPABILITY_SCHEMA},
        "id": {"type": "string", "pattern": r"^web(\.[a-z_]+)+$"},
        "engine": _TEXT,
        "function": _TEXT,
        "summary": _TEXT,
        "inputs": {"type": "object", "required": ["type", "properties", "required"]},
        "parameters": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "kind", "required", "description", "step_type"],
                "properties": {
                    "name": _TEXT,
                    "kind": {"enum": [ParamKind.VALUE, ParamKind.STEP]},
                    "required": {"type": "boolean"},
                    "description": _TEXT,
                    "step_type": _NULL_TEXT,
                },
            },
        },
        "hidden_parameters": {"type": "object", "additionalProperties": _TEXT},
        "outputs": {
            "type": "object",
            "required": ["type", "schema", "schema_version"],
            "properties": {"type": _TEXT, "schema": _NULL_TEXT, "schema_version": _NULL_TEXT},
        },
        "limits": {"type": "object", "additionalProperties": {"type": "object"}},
        "codes": _TEXTS,
        "errors": _TEXTS,
        "side_effects": {
            "type": "array",
            "items": {"enum": [SideEffect.NETWORK, SideEffect.SESSION_STATE, SideEffect.NONE]},
        },
        "gated": {"type": "boolean"},
        "gate_reason": _TEXT,
        "gate_scope": {"enum": [*GATE_SCOPES, None]},
        "privacy": _TEXTS,
        "preconditions": _TEXTS,
        "example": {"type": "object"},
        "extra": _NULL_TEXT,
        "available": {"type": ["boolean", "null"]},
        "certification": _TEXT,
    },
    "additionalProperties": False,
}
