import textwrap
from pathlib import Path

from app.models.enums import NodeType
from app.services.static_analysis.python_analyzer import PythonAstAnalyzer


def _analyze(tmp_path: Path, source: str, relative_path: str = "mod.py"):
    absolute_path = tmp_path / relative_path
    absolute_path.parent.mkdir(parents=True, exist_ok=True)
    absolute_path.write_text(textwrap.dedent(source))
    return PythonAstAnalyzer().analyze_file(absolute_path, relative_path)


def _node(result, qualified_name: str):
    return next(n for n in result.nodes if n.qualified_name == qualified_name)


def test_file_node_always_present_with_parse_status_ok(tmp_path: Path) -> None:
    result = _analyze(tmp_path, "x = 1\n")

    assert result.parse_status == "ok"
    file_node = _node(result, "mod.py")
    assert file_node.type == NodeType.FILE
    assert file_node.name == "mod.py"
    assert file_node.parent_qualified_name is None
    assert file_node.extra_metadata["parse_status"] == "ok"
    assert file_node.extra_metadata["line_count"] == 1


def test_top_level_class_and_function_parented_to_file(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        class Foo:
            pass

        def bar():
            pass
        """,
    )

    foo = _node(result, "Foo")
    assert foo.type == NodeType.CLASS
    assert foo.parent_qualified_name == "mod.py"

    bar = _node(result, "bar")
    assert bar.type == NodeType.FUNCTION
    assert bar.parent_qualified_name == "mod.py"


def test_method_qualname_and_type(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        class Foo:
            def method(self):
                pass
        """,
    )

    method = _node(result, "Foo.method")
    assert method.type == NodeType.METHOD
    assert method.parent_qualified_name == "Foo"


def test_nested_function_gets_locals_marker_like_cpython_qualname(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        def outer():
            def inner():
                pass
            return inner
        """,
    )

    inner = _node(result, "outer.<locals>.inner")
    assert inner.parent_qualified_name == "outer"


def test_class_nested_in_function_gets_locals_marker(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        def outer():
            class Inner:
                pass
        """,
    )

    inner = _node(result, "outer.<locals>.Inner")
    assert inner.type == NodeType.CLASS


def test_function_named_test_prefixed_classified_as_test_node(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        def test_something():
            pass

        class TestCase:
            def test_method(self):
                pass

            def helper(self):
                pass
        """,
    )

    assert _node(result, "test_something").type == NodeType.TEST
    assert _node(result, "TestCase.test_method").type == NodeType.TEST
    assert _node(result, "TestCase.helper").type == NodeType.METHOD


def test_function_signature_and_docstring_captured(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        '''
        def greet(name: str, *, loud: bool = False) -> str:
            """Say hello."""
            return name
        ''',
    )

    greet = _node(result, "greet")
    assert greet.docstring == "Say hello."
    assert greet.return_annotation == "str"
    assert "name: str" in greet.parameters
    assert "loud: bool = False" in greet.parameters


def test_async_function_flagged(tmp_path: Path) -> None:
    result = _analyze(tmp_path, "async def fetch():\n    pass\n")

    assert _node(result, "fetch").is_async is True


def test_import_and_import_from_captured_as_references(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        import os
        from collections import OrderedDict as OD
        from . import sibling
        """,
    )

    imports = {r.target_reference: r for r in result.references if r.kind == "import"}
    assert "os" in imports
    assert "collections.OrderedDict" in imports
    assert imports["collections.OrderedDict"].extra_metadata["alias"] == "OD"
    assert imports["collections.OrderedDict"].extra_metadata["module"] == "collections"
    assert imports["collections.OrderedDict"].extra_metadata["imported_name"] == "OrderedDict"
    assert ".sibling" in imports
    assert imports[".sibling"].extra_metadata["level"] == 1
    assert imports[".sibling"].extra_metadata["module"] == ""
    assert all(r.source_qualified_name == "mod.py" for r in imports.values())


def test_inheritance_and_decorator_captured_as_references(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        import functools

        class Base:
            pass

        @functools.lru_cache
        class Foo(Base):
            pass
        """,
    )

    inheritance = [r for r in result.references if r.kind == "inheritance"]
    assert len(inheritance) == 1
    assert inheritance[0].source_qualified_name == "Foo"
    assert inheritance[0].target_reference == "Base"

    decorators = [r for r in result.references if r.kind == "decorator"]
    assert len(decorators) == 1
    assert decorators[0].source_qualified_name == "Foo"
    assert decorators[0].target_reference == "functools.lru_cache"


def test_call_captured_as_reference_and_structural_fact(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        def outer():
            print("hi")
        """,
    )

    call_refs = [r for r in result.references if r.kind == "call"]
    assert len(call_refs) == 1
    assert call_refs[0].target_reference == "print"
    assert call_refs[0].source_qualified_name == "outer"

    call_facts = [f for f in result.structural_facts if f.fact_type.value == "call"]
    assert len(call_facts) == 1
    assert call_facts[0].owner_qualified_name == "outer"


def test_module_level_call_has_no_owner(tmp_path: Path) -> None:
    result = _analyze(tmp_path, 'print("top level")\n')

    call_facts = [f for f in result.structural_facts if f.fact_type.value == "call"]
    assert call_facts[0].owner_qualified_name is None


def test_control_flow_statements_produce_structural_facts(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        def f(x):
            if x > 0:
                pass
            for i in range(x):
                pass
            while x:
                x -= 1
            try:
                pass
            except ValueError:
                pass
            finally:
                pass
            with open("a") as fh:
                pass
            raise RuntimeError("no")
        """,
    )

    fact_types = {f.fact_type.value for f in result.structural_facts if f.owner_qualified_name == "f"}
    assert {"if", "for", "while", "try", "with", "raise"} <= fact_types

    try_fact = next(f for f in result.structural_facts if f.fact_type.value == "try")
    assert try_fact.extra_metadata["handler_types"] == ["ValueError"]
    assert try_fact.extra_metadata["has_finally"] is True


def test_return_yield_await_match_assign_produce_structural_facts(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        async def f(x):
            y = 1
            y: int = 2
            y += 1
            match x:
                case 1:
                    pass
            await g()
            yield y
            return y
        """,
    )

    fact_types = [f.fact_type.value for f in result.structural_facts if f.owner_qualified_name == "f"]
    assert fact_types.count("assign") == 3
    assert "match" in fact_types
    assert "await" in fact_types
    assert "yield" in fact_types
    assert "return" in fact_types


def test_relative_path_set_on_every_fact_for_cross_file_resolution(tmp_path: Path) -> None:
    result = _analyze(
        tmp_path,
        """
        import os

        class Foo:
            def method(self):
                print("x")
        """,
        relative_path="pkg/mod.py",
    )

    assert all(n.relative_path == "pkg/mod.py" for n in result.nodes)
    assert all(r.relative_path == "pkg/mod.py" for r in result.references)
    assert all(f.relative_path == "pkg/mod.py" for f in result.structural_facts)


def test_syntax_error_reported_without_raising(tmp_path: Path) -> None:
    result = _analyze(tmp_path, "def broken(:\n    pass\n")

    assert result.parse_status == "error"
    assert result.parse_error_line is not None
    assert result.parse_error_message

    file_node = _node(result, "mod.py")
    assert file_node.type == NodeType.FILE
    assert file_node.extra_metadata["parse_status"] == "error"
    assert file_node.extra_metadata["parse_error_message"] == result.parse_error_message
    assert file_node.extra_metadata["parse_error_line"] == result.parse_error_line


def test_unreadable_file_reported_without_raising(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.py"
    result = PythonAstAnalyzer().analyze_file(missing_path, "missing.py")

    assert result.parse_status == "error"
    assert "Could not read file" in result.parse_error_message

    file_node = _node(result, "missing.py")
    assert file_node.type == NodeType.FILE
    assert file_node.extra_metadata["parse_status"] == "error"
    assert file_node.extra_metadata["parse_error_line"] is None
