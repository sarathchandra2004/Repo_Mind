"""Plain, DB-free intermediate representation produced by a
`LanguageAnalyzer` (see python_analyzer.py) and consumed by
relationships.py/persistence.py.

Deliberately has no SQLAlchemy/Pydantic/DB imports: these are the facts
an analyzer can state about source text alone, before any of it is
resolved against other files or written to a database. Keeping this
layer dependency-free is what makes python_analyzer.py unit-testable
without a database (see Task #7 / tests/static_analysis/).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.models.enums import NodeType, StructuralFactType

ParseStatus = Literal["ok", "error", "skipped"]
ReferenceKind = Literal["import", "inheritance", "decorator", "call"]


@dataclass(frozen=True)
class NodeFact:
    """A symbol-granularity unit found in one file: a class, function,
    method, or the file itself. Equivalent to one eventual `nodes` row.
    """

    type: NodeType
    name: str
    qualified_name: str
    """CPython-style __qualname__, e.g. "Outer.inner" for a nested def,
    scoped to the containing file. Only unique *within* relative_path —
    two files can each define a top-level "Foo"; relationships.py and
    persistence.py must key on (relative_path, qualified_name), not
    qualified_name alone.
    """
    relative_path: str
    parent_qualified_name: str | None
    start_line: int
    end_line: int
    decorators: tuple[str, ...] = ()
    base_classes: tuple[str, ...] = ()
    parameters: tuple[str, ...] = ()
    return_annotation: str | None = None
    is_async: bool = False
    docstring: str | None = None
    extra_metadata: dict = field(default_factory=dict)
    """Additional type-specific fields, e.g. file nodes carry
    line_count/size_bytes/parse_status/parse_error_message/
    parse_error_line here.
    """


@dataclass(frozen=True)
class ReferenceFact:
    """A not-yet-resolved relationship originating from one node, to be
    turned into an `edges` row by relationships.py once targets across
    the whole repository are known.
    """

    kind: ReferenceKind
    relative_path: str
    """File the reference originates from — source_qualified_name is only
    unique within this file (see NodeFact.qualified_name)."""
    source_qualified_name: str
    """qualified_name of the NodeFact this reference originates from."""
    target_reference: str
    """Raw text describing the target, e.g. "os.path.join", "pkg.Base",
    or a decorator expression — always populated even if never resolved.
    """
    start_line: int | None = None
    end_line: int | None = None
    extra_metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class StructuralFactRecord:
    """A statement-level fact (branch/loop/try/call/...) inside a node's
    body, or at module level if owner_qualified_name is None.
    """

    fact_type: StructuralFactType
    relative_path: str
    owner_qualified_name: str | None
    start_line: int
    end_line: int
    expression: str | None = None
    extra_metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class FileAnalysisResult:
    """Everything extracted from one source file."""

    relative_path: str
    """Posix-style path relative to the repository root, e.g. "app/main.py"."""
    parse_status: ParseStatus
    size_bytes: int
    line_count: int | None = None
    parse_error_message: str | None = None
    parse_error_line: int | None = None
    nodes: tuple[NodeFact, ...] = ()
    references: tuple[ReferenceFact, ...] = ()
    structural_facts: tuple[StructuralFactRecord, ...] = ()
