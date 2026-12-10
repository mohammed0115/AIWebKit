"""Capability registry for agents and tools: what AIWebKit can do, machine-readable.

* one ``Capability`` per public operation (``web.search``, ``web.fetch``, ``web.extract``,
  ``web.scan``, ``web.signals``, ``web.passages``, ``web.cite``, ``web.session.*``), each
  with its input JSON Schema, output schema id and version, limits, code families, side
  effects, gate, privacy notes, preconditions and an example;
* built from the code (signature, type hints, docstring) plus a short declaration
  (``catalog``), so it cannot drift from the functions it describes;
* ``available()`` drops capabilities whose optional packages are missing (asked with
  ``importlib.util.find_spec``; nothing is imported);
* ``export_tools`` gives vendor-neutral tool definitions; ``call`` runs a capability and
  refuses gated ones without the approval their scope needs.

The record shape, the tool formats and the availability rule are the same as the sister
kits' registries (no import in either direction).

    from aiwebkit import capabilities as caps

    tools = caps.export_tools("input_schema")       # hand these to an agent
    s = caps.call("web.session.create", {"question": "..."})
    s.approve(approved_by="the person", budget=...)  # the person's decision, in Python
    entry = caps.call("web.session.fetch", {"session": {"$step": "s"}, "url": "https://..."},
                      results={"s": s})
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from typing import Any

from .._jsonschema import validate_instance
from .._version import __version__
from ..errors import ApprovalRequiredError, InvalidParameterError
from .availability import EXTRA_PACKAGES, extra_installed, installed_extras
from .catalog import NOT_CAPABILITIES, PUBLIC_MODULES, build_capabilities
from .introspect import CapabilityDeclarationError
from .invoke import invoke, result_to_json
from .tools import DIALECT, TOOL_FORMATS, capability_id_for_tool, tool_definitions, tool_name
from .types import CAPABILITY_SCHEMA, GATE_SCOPES, Capability, ParamKind, ParamSpec, SideEffect

__all__ = [
    "CAPABILITY_LIST_SCHEMA",
    "CAPABILITY_SCHEMA",
    "DIALECT",
    "EXTRA_PACKAGES",
    "GATE_SCOPES",
    "NOT_CAPABILITIES",
    "PUBLIC_MODULES",
    "TOOL_FORMATS",
    "ApprovalRequiredError",
    "Capability",
    "CapabilityDeclarationError",
    "ParamKind",
    "ParamSpec",
    "SideEffect",
    "available",
    "call",
    "capability_id_for_tool",
    "describe_capabilities",
    "export_tools",
    "extra_installed",
    "get_capability",
    "installed_extras",
    "is_available",
    "list_capabilities",
    "result_to_json",
    "tool_name",
    "validate_arguments",
    "validate_instance",
]

#: Schema id of ``describe_capabilities()``.
CAPABILITY_LIST_SCHEMA = "aiwebkit.capability_list/1"


def list_capabilities() -> tuple[Capability, ...]:
    """Every capability, installed or not, sorted by id."""
    return build_capabilities()


def get_capability(capability_id: str) -> Capability:
    """The capability with this id (a tool name is accepted too);
    ``InvalidParameterError`` naming close ids otherwise."""
    wanted = capability_id_for_tool(str(capability_id))
    for c in build_capabilities():
        if c.id == wanted:
            return c
    known = [c.id for c in build_capabilities()]
    close = difflib.get_close_matches(wanted, known, n=3, cutoff=0.6)
    hint = f" Did you mean {close}?" if close else ""
    raise InvalidParameterError(f"no capability is registered as {capability_id!r}.{hint}")


def is_available(capability: Capability) -> bool:
    """Whether the capability's own optional packages are installed now."""
    return extra_installed(capability.extra)


def available() -> tuple[Capability, ...]:
    """The capabilities that can run in this environment now."""
    return tuple(c for c in build_capabilities() if is_available(c))


def describe_capabilities(*, available_only: bool = False) -> dict[str, Any]:
    """JSON-safe listing: every capability with its availability, and the optional groups."""
    chosen = available() if available_only else build_capabilities()
    return {
        "schema": CAPABILITY_LIST_SCHEMA,
        "library": {"name": "aiwebkit", "version": __version__},
        "extras": installed_extras(),
        "capabilities": [c.to_dict(available=is_available(c)) for c in chosen],
    }


def export_tools(format: str = "json_schema", *, available_only: bool = True) -> Any:
    """The (available) capabilities as tool definitions; ``format`` is one of
    ``TOOL_FORMATS``."""
    chosen = available() if available_only else build_capabilities()
    return tool_definitions(chosen, format)


def validate_arguments(capability_id: str, arguments: Mapping[str, Any]) -> list[str]:
    """Every way ``arguments`` violates the capability's input schema. [] means valid."""
    return validate_instance(get_capability(capability_id).input_schema, dict(arguments))


def call(
    capability_id: str,
    arguments: Mapping[str, Any],
    *,
    results: Mapping[str, Any] | None = None,
    approve: bool = False,
) -> Any:
    """Run a capability (id or tool name) with JSON ``arguments``; returns the Python
    result (``result_to_json`` gives its JSON form). ``results`` maps the names used in
    ``{"$step": name}`` arguments to earlier results. A gated capability raises
    ``ApprovalRequiredError`` unless its scope's approval is present."""
    return invoke(get_capability(capability_id), arguments, results=results, approve=approve)
