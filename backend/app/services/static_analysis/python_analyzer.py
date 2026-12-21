"""The `LanguageAnalyzer` interface (docs/ARCHITECTURE.md §2 "Static
analysis layer") and its Phase 2 Python implementation.

`PythonAstAnalyzer` only ever calls `ast.parse` — never `exec`, `eval`,
`importlib.import_module`, or `__import__` — so analyzing a repository
never runs any of its code (see docs/ARCHITECTURE.md §10 and the Phase 2
plan's explicit "do not execute untrusted repository code" requirement).
A malformed file is reported as a FILE node with parse_status="error"
and never raises out of `analyze_file`; one bad file must never abort a
whole job.
"""
from __future__ import annotations

import ast
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.models.enums import NodeType, StructuralFactType
from app.services.static_analysis.facts import (
    FileAnalysisResult,
    NodeFact,
    ReferenceFact,
    StructuralFactRecord,
)

ANALYZER_VERSION = "ast-v1"

_TEST_NAME_PREFIX = "test_"
_EXPRESSION_MAX_LENGTH = 500


class LanguageAnalyzer(ABC):
    """One implementation per supported language. `PythonAstAnalyzer` is
    the only implementation in Phase 2; a future `tree-sitter`-based
    analyzer (Phase 9+) slots in behind this same interface.
    """

    @abstractmethod
    def analyze_file(self, absolute_path: Path, relative_path: str) -> FileAnalysisResult:
        """Analyze one source file. Must never raise — any failure to
        read or parse the file is reported via the returned result's
        parse_status/parse_error_* fields instead.
        """
        raise NotImplementedError


def _truncate(text: str, limit: int = _EXPRESSION_MAX_LENGTH) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - ast.unparse is not expected to fail on a parsed tree
        return "<unparseable>"


def _format_parameters(args: ast.arguments) -> tuple[str, ...]:
    def fmt(arg: ast.arg, default: ast.expr | None) -> str:
        text = arg.arg
        if arg.annotation is not None:
            text += f": {_unparse(arg.annotation)}"
        if default is not None:
            text += f" = {_unparse(default)}"
        return text

    parts: list[str] = []
    all_positional = [*args.posonlyargs, *args.args]
    defaults_offset = len(all_positional) - len(args.defaults)
    for i, arg in enumerate(all_positional):
        default = args.defaults[i - defaults_offset] if i >= defaults_offset else None
        parts.append(fmt(arg, default))
        if args.posonlyargs and i == len(args.posonlyargs) - 1:
            parts.append("/")

    if args.vararg:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")

    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(fmt(arg, default))

    if args.kwarg:
        parts.append(f"**{args.kwarg.arg}")

    return tuple(parts)


@dataclass(frozen=True)
class _Frame:
    kind: str  # "class" | "function"
    qualified_name: str


@dataclass
class _Visitor(ast.NodeVisitor):
    relative_path: str
    scope_stack: list[_Frame] = field(default_factory=list)
    nodes: list[NodeFact] = field(default_factory=list)
    references: list[ReferenceFact] = field(default_factory=list)
    structural_facts: list[StructuralFactRecord] = field(default_factory=list)

    def _node_parent_qualified_name(self) -> str:
        """Parent for a NEW node fact: the enclosing symbol, or the file
        itself (root of this file's CONTAINS hierarchy via parent_id).
        """
        return self.scope_stack[-1].qualified_name if self.scope_stack else self.relative_path

    def _reference_source_qualified_name(self) -> str:
        return self._node_parent_qualified_name()

    def _structural_fact_owner(self) -> str | None:
        """None means module-level — not inside any function/class, per
        StructuralFact.node_id's documented semantics.
        """
        return self.scope_stack[-1].qualified_name if self.scope_stack else None

    def _child_qualified_name(self, name: str) -> str:
        if not self.scope_stack:
            return name
        parent = self.scope_stack[-1]
        prefix = f"{parent.qualified_name}.<locals>" if parent.kind == "function" else parent.qualified_name
        return f"{prefix}.{name}"

    def _record_structural_fact(
        self,
        fact_type: StructuralFactType,
        node: ast.AST,
        *,
        expression: str | None = None,
        extra_metadata: dict | None = None,
    ) -> None:
        self.structural_facts.append(
            StructuralFactRecord(
                fact_type=fact_type,
                relative_path=self.relative_path,
                owner_qualified_name=self._structural_fact_owner(),
                start_line=node.lineno,
                end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
                expression=_truncate(expression) if expression is not None else None,
                extra_metadata=extra_metadata or {},
            )
        )

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified_name = self._child_qualified_name(node.name)
        parent_qualified_name = self._node_parent_qualified_name()
        base_classes = tuple(_unparse(base) for base in node.bases)
        decorators = tuple(_unparse(dec) for dec in node.decorator_list)

        self.nodes.append(
            NodeFact(
                type=NodeType.CLASS,
                name=node.name,
                qualified_name=qualified_name,
                relative_path=self.relative_path,
                parent_qualified_name=parent_qualified_name,
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                decorators=decorators,
                base_classes=base_classes,
                docstring=ast.get_docstring(node),
            )
        )

        for base, base_text in zip(node.bases, base_classes):
            self.references.append(
                ReferenceFact(
                    kind="inheritance",
                    relative_path=self.relative_path,
                    source_qualified_name=qualified_name,
                    target_reference=base_text,
                    start_line=base.lineno,
                    end_line=base.end_lineno,
                )
            )
        for dec, dec_text in zip(node.decorator_list, decorators):
            self.references.append(
                ReferenceFact(
                    kind="decorator",
                    relative_path=self.relative_path,
                    source_qualified_name=qualified_name,
                    target_reference=dec_text,
                    start_line=dec.lineno,
                    end_line=dec.end_lineno,
                )
            )

        self.scope_stack.append(_Frame(kind="class", qualified_name=qualified_name))
        self.generic_visit(node)
        self.scope_stack.pop()

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef, *, is_async: bool) -> None:
        qualified_name = self._child_qualified_name(node.name)
        parent_qualified_name = self._node_parent_qualified_name()
        is_method = bool(self.scope_stack) and self.scope_stack[-1].kind == "class"
        is_test = node.name == "test" or node.name.startswith(_TEST_NAME_PREFIX)
        node_type = NodeType.TEST if is_test else (NodeType.METHOD if is_method else NodeType.FUNCTION)
        decorators = tuple(_unparse(dec) for dec in node.decorator_list)

        self.nodes.append(
            NodeFact(
                type=node_type,
                name=node.name,
                qualified_name=qualified_name,
                relative_path=self.relative_path,
                parent_qualified_name=parent_qualified_name,
                start_line=node.lineno,
                end_line=node.end_lineno or node.lineno,
                decorators=decorators,
                parameters=_format_parameters(node.args),
                return_annotation=_unparse(node.returns) if node.returns is not None else None,
                is_async=is_async,
                docstring=ast.get_docstring(node),
            )
        )

        for dec, dec_text in zip(node.decorator_list, decorators):
            self.references.append(
                ReferenceFact(
                    kind="decorator",
                    relative_path=self.relative_path,
                    source_qualified_name=qualified_name,
                    target_reference=dec_text,
                    start_line=dec.lineno,
                    end_line=dec.end_lineno,
                )
            )

        self.scope_stack.append(_Frame(kind="function", qualified_name=qualified_name))
        self.generic_visit(node)
        self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, is_async=True)

    def visit_Import(self, node: ast.Import) -> None:
        source_qualified_name = self._reference_source_qualified_name()
        for alias in node.names:
            self.references.append(
                ReferenceFact(
                    kind="import",
                    relative_path=self.relative_path,
                    source_qualified_name=source_qualified_name,
                    target_reference=alias.name,
                    start_line=node.lineno,
                    end_line=node.end_lineno,
                    extra_metadata={"alias": alias.asname} if alias.asname else {},
                )
            )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        source_qualified_name = self._reference_source_qualified_name()
        module = node.module or ""
        dots = "." * node.level
        for alias in node.names:
            target = f"{dots}{module}.{alias.name}" if module else f"{dots}{alias.name}"
            extra_metadata = {"level": node.level, "module": module, "imported_name": alias.name}
            if alias.asname:
                extra_metadata["alias"] = alias.asname
            self.references.append(
                ReferenceFact(
                    kind="import",
                    relative_path=self.relative_path,
                    source_qualified_name=source_qualified_name,
                    target_reference=target,
                    start_line=node.lineno,
                    end_line=node.end_lineno,
                    extra_metadata=extra_metadata,
                )
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        callee_repr = _unparse(node.func)
        self.references.append(
            ReferenceFact(
                kind="call",
                relative_path=self.relative_path,
                source_qualified_name=self._reference_source_qualified_name(),
                target_reference=callee_repr,
                start_line=node.lineno,
                end_line=node.end_lineno,
                extra_metadata={"arg_count": len(node.args)},
            )
        )
        self._record_structural_fact(
            StructuralFactType.CALL, node, expression=callee_repr, extra_metadata={"arg_count": len(node.args)}
        )
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        self._record_structural_fact(StructuralFactType.IF, node, expression=_unparse(node.test))
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        expression = f"{_unparse(node.target)} in {_unparse(node.iter)}"
        self._record_structural_fact(StructuralFactType.FOR, node, expression=expression)
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        expression = f"{_unparse(node.target)} in {_unparse(node.iter)}"
        self._record_structural_fact(
            StructuralFactType.FOR, node, expression=expression, extra_metadata={"is_async": True}
        )
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self._record_structural_fact(StructuralFactType.WHILE, node, expression=_unparse(node.test))
        self.generic_visit(node)

    def _visit_try(self, node: ast.Try) -> None:
        handler_types = [_unparse(h.type) if h.type is not None else "BaseException" for h in node.handlers]
        self._record_structural_fact(
            StructuralFactType.TRY,
            node,
            extra_metadata={
                "handler_types": handler_types,
                "has_finally": bool(node.finalbody),
                "has_else": bool(node.orelse),
            },
        )
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_try(node)

    def visit_TryStar(self, node: ast.AST) -> None:  # Python 3.11+ exception groups
        self._visit_try(node)  # type: ignore[arg-type]

    def _visit_with(self, node: ast.With, *, is_async: bool) -> None:
        items = [_unparse(item.context_expr) for item in node.items]
        self._record_structural_fact(
            StructuralFactType.WITH, node, extra_metadata={"items": items, "is_async": is_async}
        )
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        self._visit_with(node, is_async=False)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_with(node, is_async=True)  # type: ignore[arg-type]

    def visit_Raise(self, node: ast.Raise) -> None:
        expression = _unparse(node.exc) if node.exc is not None else None
        self._record_structural_fact(StructuralFactType.RAISE, node, expression=expression)
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        expression = _unparse(node.value) if node.value is not None else None
        self._record_structural_fact(StructuralFactType.RETURN, node, expression=expression)
        self.generic_visit(node)

    def visit_Yield(self, node: ast.Yield) -> None:
        expression = _unparse(node.value) if node.value is not None else None
        self._record_structural_fact(StructuralFactType.YIELD, node, expression=expression)
        self.generic_visit(node)

    def visit_YieldFrom(self, node: ast.YieldFrom) -> None:
        self._record_structural_fact(
            StructuralFactType.YIELD, node, expression=_unparse(node.value), extra_metadata={"from": True}
        )
        self.generic_visit(node)

    def visit_Await(self, node: ast.Await) -> None:
        self._record_structural_fact(StructuralFactType.AWAIT, node, expression=_unparse(node.value))
        self.generic_visit(node)

    def visit_Match(self, node: ast.Match) -> None:
        self._record_structural_fact(StructuralFactType.MATCH, node, expression=_unparse(node.subject))
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        targets = ", ".join(_unparse(t) for t in node.targets)
        expression = f"{targets} = {_unparse(node.value)}"
        self._record_structural_fact(StructuralFactType.ASSIGN, node, expression=expression)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        expression = f"{_unparse(node.target)}: {_unparse(node.annotation)}"
        if node.value is not None:
            expression += f" = {_unparse(node.value)}"
        self._record_structural_fact(StructuralFactType.ASSIGN, node, expression=expression)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        expression = f"{_unparse(node.target)} {_unparse(node.op)}= {_unparse(node.value)}"
        self._record_structural_fact(StructuralFactType.ASSIGN, node, expression=expression)
        self.generic_visit(node)


class PythonAstAnalyzer(LanguageAnalyzer):
    """ast-based analyzer. Parses source text only; never executes it."""

    version = ANALYZER_VERSION

    def analyze_file(self, absolute_path: Path, relative_path: str) -> FileAnalysisResult:
        try:
            source_bytes = absolute_path.read_bytes()
        except OSError as exc:
            return self._error_result(
                relative_path, size_bytes=0, line_count=None, message=f"Could not read file: {exc}", error_line=None
            )

        size_bytes = len(source_bytes)
        decoded = source_bytes.decode("utf-8", errors="replace")
        line_count = decoded.count("\n") + (1 if decoded and not decoded.endswith("\n") else 0)

        try:
            tree = ast.parse(source_bytes, filename=relative_path)
        except SyntaxError as exc:
            return self._error_result(
                relative_path, size_bytes=size_bytes, line_count=line_count, message=exc.msg, error_line=exc.lineno
            )
        except (ValueError, RecursionError) as exc:
            return self._error_result(
                relative_path, size_bytes=size_bytes, line_count=line_count, message=str(exc), error_line=None
            )

        visitor = _Visitor(relative_path=relative_path)
        visitor.visit(tree)

        file_node = NodeFact(
            type=NodeType.FILE,
            name=PurePosixPath(relative_path).name,
            qualified_name=relative_path,
            relative_path=relative_path,
            parent_qualified_name=None,
            start_line=1,
            end_line=max(line_count, 1),
            docstring=ast.get_docstring(tree),
            extra_metadata={"line_count": line_count, "size_bytes": size_bytes, "parse_status": "ok"},
        )

        return FileAnalysisResult(
            relative_path=relative_path,
            parse_status="ok",
            size_bytes=size_bytes,
            line_count=line_count,
            nodes=(file_node, *visitor.nodes),
            references=tuple(visitor.references),
            structural_facts=tuple(visitor.structural_facts),
        )

    def _error_result(
        self,
        relative_path: str,
        *,
        size_bytes: int,
        line_count: int | None,
        message: str,
        error_line: int | None,
    ) -> FileAnalysisResult:
        """Still emits a FILE node (parse_status="error" in its metadata)
        rather than an empty result, so a file that fails to parse is
        just as queryable/visible downstream (persistence.py, the
        parse-errors API) as one that succeeds — not silently dropped.
        """
        file_node = NodeFact(
            type=NodeType.FILE,
            name=PurePosixPath(relative_path).name,
            qualified_name=relative_path,
            relative_path=relative_path,
            parent_qualified_name=None,
            start_line=1,
            end_line=max(line_count or 1, 1),
            extra_metadata={
                "line_count": line_count,
                "size_bytes": size_bytes,
                "parse_status": "error",
                "parse_error_message": message,
                "parse_error_line": error_line,
            },
        )
        return FileAnalysisResult(
            relative_path=relative_path,
            parse_status="error",
            size_bytes=size_bytes,
            line_count=line_count,
            parse_error_message=message,
            parse_error_line=error_line,
            nodes=(file_node,),
        )
