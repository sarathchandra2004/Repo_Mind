"""Guards the Phase 2 plan's explicit requirement: static analysis must
never execute repository code. This is enforced structurally (ast.parse
only) in python_analyzer.py, but a lint-level check here guards against
a future change accidentally reintroducing a code-execution primitive.
"""
import ast
from pathlib import Path

_BANNED_CALLS = {"exec", "eval", "compile", "__import__"}
_BANNED_IMPORTS = {"importlib", "imp"}

_STATIC_ANALYSIS_DIR = Path(__file__).parent.parent / "app" / "services" / "static_analysis"


def _python_files() -> list[Path]:
    return sorted(_STATIC_ANALYSIS_DIR.glob("*.py"))


def test_static_analysis_package_exists_and_has_files() -> None:
    assert _python_files(), "expected app/services/static_analysis/*.py to exist"


def test_static_analysis_never_calls_banned_execution_primitives() -> None:
    violations = []
    for path in _python_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _BANNED_CALLS:
                violations.append(f"{path.name}:{node.lineno} calls {node.func.id}()")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names]
                module = getattr(node, "module", None)
                if any(n in _BANNED_IMPORTS for n in names) or module in _BANNED_IMPORTS:
                    violations.append(f"{path.name}:{node.lineno} imports {module or names}")

    assert not violations, "found code-execution primitives in static_analysis:\n" + "\n".join(violations)
