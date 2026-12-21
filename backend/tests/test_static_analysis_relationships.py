import textwrap
from pathlib import Path

from app.models.enums import EdgeType, ResolutionStatus
from app.services.static_analysis.python_analyzer import PythonAstAnalyzer
from app.services.static_analysis.relationships import resolve_relationships


def _analyze(tmp_path: Path, files: dict[str, str]):
    results = []
    for relative_path, source in files.items():
        absolute_path = tmp_path / relative_path
        absolute_path.parent.mkdir(parents=True, exist_ok=True)
        absolute_path.write_text(textwrap.dedent(source))
        results.append(PythonAstAnalyzer().analyze_file(absolute_path, relative_path))
    return results


def _edges(edges, edge_type: EdgeType, src: str | None = None):
    return [
        e
        for e in edges
        if e.type == edge_type and (src is None or e.src_qualified_name == src)
    ]


def test_absolute_import_resolves_to_target_file(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/helpers.py": "def helper():\n    pass\n",
            "app.py": "from pkg.helpers import helper\n",
        },
    )

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="app.py")
    assert len(import_edges) == 1
    edge = import_edges[0]
    assert edge.resolution_status == ResolutionStatus.RESOLVED
    assert edge.dst_relative_path == "pkg/helpers.py"
    assert edge.dst_qualified_name == "helper"
    assert edge.extra_metadata["dependency_kind"] == "import"


def test_plain_import_of_module_resolves_to_file_node(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/helpers.py": "x = 1\n",
            "app.py": "import pkg.helpers\n",
        },
    )

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="app.py")
    assert len(import_edges) == 1
    assert import_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert import_edges[0].dst_relative_path == "pkg/helpers.py"
    assert import_edges[0].dst_qualified_name == "pkg/helpers.py"


def test_relative_import_resolves_within_package(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/sibling.py": "class Thing:\n    pass\n",
            "pkg/mod.py": "from .sibling import Thing\n",
        },
    )

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="pkg/mod.py")
    assert len(import_edges) == 1
    assert import_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert import_edges[0].dst_relative_path == "pkg/sibling.py"
    assert import_edges[0].dst_qualified_name == "Thing"


def test_relative_import_of_submodule_resolves_to_file_node(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/sub.py": "x = 1\n",
            "pkg/mod.py": "from . import sub\n",
        },
    )

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="pkg/mod.py")
    assert len(import_edges) == 1
    assert import_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert import_edges[0].dst_relative_path == "pkg/sub.py"
    assert import_edges[0].dst_qualified_name == "pkg/sub.py"


def test_import_of_external_package_is_unresolved_not_fabricated(tmp_path: Path) -> None:
    results = _analyze(tmp_path, {"app.py": "import os\n"})

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="app.py")
    assert len(import_edges) == 1
    assert import_edges[0].resolution_status == ResolutionStatus.UNRESOLVED
    assert import_edges[0].dst_relative_path is None
    assert import_edges[0].dst_qualified_name is None
    assert import_edges[0].extra_metadata["target_reference"] == "os"


def test_relative_import_above_repository_root_is_unresolved(tmp_path: Path) -> None:
    results = _analyze(tmp_path, {"mod.py": "from .. import sibling\n"})

    edges = resolve_relationships(results)
    import_edges = _edges(edges, EdgeType.DEPENDS_ON, src="mod.py")
    assert import_edges[0].resolution_status == ResolutionStatus.UNRESOLVED


def test_inheritance_resolves_across_files(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "base.py": "class Base:\n    pass\n",
            "derived.py": "from base import Base\n\nclass Derived(Base):\n    pass\n",
        },
    )

    edges = resolve_relationships(results)
    inheritance_edges = _edges(edges, EdgeType.DEPENDS_ON, src="Derived")
    assert len(inheritance_edges) == 1
    assert inheritance_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert inheritance_edges[0].dst_relative_path == "base.py"
    assert inheritance_edges[0].dst_qualified_name == "Base"
    assert inheritance_edges[0].extra_metadata["dependency_kind"] == "inheritance"


def test_decorator_resolves_within_same_file(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            def deco(f):
                return f

            @deco
            def target():
                pass
            """,
        },
    )

    edges = resolve_relationships(results)
    decorator_edges = _edges(edges, EdgeType.DEPENDS_ON, src="target")
    assert len(decorator_edges) == 1
    assert decorator_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert decorator_edges[0].dst_relative_path == "mod.py"
    assert decorator_edges[0].dst_qualified_name == "deco"


def test_call_to_sibling_function_in_same_file_resolves(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            def helper():
                pass

            def caller():
                helper()
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="caller")
    assert len(call_edges) == 1
    assert call_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert call_edges[0].dst_relative_path == "mod.py"
    assert call_edges[0].dst_qualified_name == "helper"


def test_self_method_call_resolves_to_class_method(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            class Foo:
                def a(self):
                    self.b()

                def b(self):
                    pass
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="Foo.a")
    assert len(call_edges) == 1
    assert call_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert call_edges[0].dst_qualified_name == "Foo.b"


def test_call_to_nested_local_function_resolves(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            def outer():
                def inner():
                    pass
                inner()
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="outer")
    assert len(call_edges) == 1
    assert call_edges[0].resolution_status == ResolutionStatus.RESOLVED
    assert call_edges[0].dst_qualified_name == "outer.<locals>.inner"


def test_call_matching_two_equally_plausible_candidates_is_ambiguous(tmp_path: Path) -> None:
    # A bare `helper()` call inside `Foo.caller` could plausibly be either
    # the module-level `helper` function or the sibling `Foo.helper`
    # method — there is no real evidence favoring one over the other, so
    # the resolver must report AMBIGUOUS (listing both candidates)
    # rather than guessing/fabricating a single destination.
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            class Foo:
                def caller(self):
                    helper()

                def helper(self):
                    pass

            def helper():
                pass
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="Foo.caller")
    assert len(call_edges) == 1
    edge = call_edges[0]
    assert edge.resolution_status == ResolutionStatus.AMBIGUOUS
    assert edge.dst_relative_path is None
    assert edge.dst_qualified_name is None
    assert set(edge.extra_metadata["ambiguous_candidates"]) == {"mod.py:helper", "mod.py:Foo.helper"}


def test_call_to_unknown_builtin_is_unresolved(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            def caller():
                print("hi")
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="caller")
    assert len(call_edges) == 1
    assert call_edges[0].resolution_status == ResolutionStatus.UNRESOLVED
    assert call_edges[0].dst_relative_path is None


def test_tested_by_edge_derived_from_resolved_call_out_of_test_node(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "app.py": "def add(a, b):\n    return a + b\n",
            "test_app.py": "from app import add\n\ndef test_add():\n    add(1, 2)\n",
        },
    )

    edges = resolve_relationships(results)
    tested_by = _edges(edges, EdgeType.TESTED_BY)
    assert len(tested_by) == 1
    edge = tested_by[0]
    assert edge.resolution_status == ResolutionStatus.RESOLVED
    assert edge.src_relative_path == "app.py"
    assert edge.src_qualified_name == "add"
    assert edge.dst_relative_path == "test_app.py"
    assert edge.dst_qualified_name == "test_add"
    assert edge.extra_metadata["derived_from"] == "calls"


def test_no_tested_by_edge_when_call_target_unresolved(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "test_app.py": "def test_something():\n    print('hi')\n",
        },
    )

    edges = resolve_relationships(results)
    assert _edges(edges, EdgeType.TESTED_BY) == []


def test_repeated_calls_to_same_unresolved_target_each_preserved_with_own_line(tmp_path: Path) -> None:
    # Mirrors pypa/sampleproject's noxfile.py, where a session object's
    # `.run(...)` method is called three times in the same function at
    # different lines — all three are genuine, distinct call sites that
    # happen to share a target_reference and resolution_status. The
    # resolver must not collapse or dedupe them; each call site's own
    # line number is the only thing that tells them apart.
    results = _analyze(
        tmp_path,
        {
            "noxfile.py": """
            def build_and_check_dists(session):
                session.run("check-manifest")
                session.run("python", "-m", "build")
                session.run("python", "-m", "twine", "check")
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = sorted(_edges(edges, EdgeType.CALLS, src="build_and_check_dists"), key=lambda e: e.start_line)
    assert len(call_edges) == 3
    assert [e.start_line for e in call_edges] == [3, 4, 5]
    assert all(e.resolution_status == ResolutionStatus.UNRESOLVED for e in call_edges)
    assert all(e.extra_metadata["target_reference"] == "session.run" for e in call_edges)


def test_recursive_looking_call_resolves_to_actual_distinct_caller(tmp_path: Path) -> None:
    # Mirrors pypa/sampleproject's noxfile.py, where `tests()` calls
    # `build_and_check_dists()` — the literal call-site text inside
    # `tests` is the string "build_and_check_dists", which (confusingly,
    # but correctly) is also the callee's own name. This must resolve to
    # an edge from `tests` to `build_and_check_dists`, never a
    # self-referencing edge from `build_and_check_dists` to itself.
    results = _analyze(
        tmp_path,
        {
            "noxfile.py": """
            def build_and_check_dists(session):
                session.install("build")

            def tests(session):
                build_and_check_dists(session)
            """,
        },
    )

    edges = resolve_relationships(results)
    call_edges = _edges(edges, EdgeType.CALLS, src="tests")
    assert len(call_edges) == 1
    edge = call_edges[0]
    assert edge.resolution_status == ResolutionStatus.RESOLVED
    assert edge.src_qualified_name == "tests"
    assert edge.dst_qualified_name == "build_and_check_dists"
    assert edge.src_qualified_name != edge.dst_qualified_name
    # build_and_check_dists has its own genuine outgoing call (to
    # session.install) but no self-referencing edge back to itself.
    self_calls = [
        e
        for e in _edges(edges, EdgeType.CALLS, src="build_and_check_dists")
        if e.dst_qualified_name == "build_and_check_dists"
    ]
    assert self_calls == []


def test_every_reference_produces_exactly_one_edge(tmp_path: Path) -> None:
    results = _analyze(
        tmp_path,
        {
            "mod.py": """
            import os

            class Foo:
                def method(self):
                    print("x")
            """,
        },
    )

    edges = resolve_relationships(results)
    reference_count = sum(len(r.references) for r in results)
    non_derived_edges = [e for e in edges if "derived_from" not in e.extra_metadata]
    assert len(non_derived_edges) == reference_count
