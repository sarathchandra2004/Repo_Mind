"""The citation contract shared by prompt construction
(`app/services/semantic/prompt.py`) and source-reference validation
(`app/services/semantic/validation.py`): the single, deterministic set of
strings an `EvidenceReference.symbol` is allowed to equal for one node's
generation request.

Root cause this module fixes: `validation.py`'s structural check only
ever recognized a `symbol` that matched a parsed AST node's
`qualified_name` (functions/classes/methods persisted as `Node` rows).
Phase 3B's function-level prompt hands the model real source text plus
parameter names, call targets, and import names, and instructs it to
cite "facts you were actually given" — but never told it which strings
in that larger fact set were valid `symbol` values, and the validator
never recognized any of them either. A real model, citing in good faith,
named exactly what it saw (a parameter, a call target, an imported
name) — all structurally grounded, none of them invented — and every one
was rejected.

`citable_symbols()` is the one place that decides what counts as a valid
`symbol`, computed purely from facts already in the database (never from
anything the model said). Both the prompt (which strings the model is
told it may use) and the validator (which strings a citation is checked
against) call this same function, so they can never drift apart again.
A `symbol` that doesn't appear in this set is not "a slightly different
spelling of a real thing" — it is either a free-form expression/snippet
(which should have been cited by file_path/line range alone, with
`symbol` omitted) or genuinely fabricated, and rejecting it is correct.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.models.node import Node

if TYPE_CHECKING:
    from app.services.semantic.function_context import FunctionContext


def _with_short_form(symbols: set[str], value: str | None) -> None:
    if not value:
        return
    symbols.add(value)
    short = value.rsplit(".", 1)[-1]
    if short:
        symbols.add(short)


def citable_symbols(node: Node, function_context: "FunctionContext | None" = None) -> frozenset[str]:
    """The closed set of strings this node's generation request is
    allowed to cite as `symbol`, given only what was actually handed to
    the model: the node's own name/qualified name, and — when
    `function_context` is provided (Phase 3B function/method
    explanations) — its parameters, parent class, resolved/unresolved
    outgoing call targets, known callers, and the containing file's
    imports. Every entry here is a verbatim string taken from a Phase 2
    fact already in the database; nothing here is derived from LLM
    output.
    """
    symbols: set[str] = set()
    _with_short_form(symbols, node.metadata_.get("qualified_name"))
    if node.name:
        symbols.add(node.name)

    if function_context is None:
        return frozenset(symbols)

    if function_context.parent_class_name:
        symbols.add(function_context.parent_class_name)

    for param in node.metadata_.get("parameters") or []:
        if isinstance(param, str) and param:
            symbols.add(param)

    for call in function_context.outgoing_calls:
        _with_short_form(symbols, call.qualified_name)
        _with_short_form(symbols, call.target_reference)

    for call in function_context.incoming_calls:
        _with_short_form(symbols, call.qualified_name)

    for imp in function_context.imports:
        _with_short_form(symbols, imp)

    return frozenset(s for s in symbols if s)
