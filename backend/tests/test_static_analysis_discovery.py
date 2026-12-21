from pathlib import Path

from app.services.static_analysis.discovery import discover_python_files


def _write(root: Path, relative_path: str, content: str = "") -> Path:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def test_discovers_py_files_sorted_by_path(tmp_path: Path) -> None:
    _write(tmp_path, "b_module.py", "x = 1\n")
    _write(tmp_path, "a_pkg/a_module.py", "y = 2\n")
    _write(tmp_path, "readme.md", "not python\n")

    result = discover_python_files(tmp_path, max_files=100, max_single_file_size_mb=2)

    assert [f.relative_path for f in result.files] == ["a_pkg/a_module.py", "b_module.py"]
    assert result.skipped == ()


def test_skips_git_directory(tmp_path: Path) -> None:
    _write(tmp_path, ".git/hooks/pre-commit.py", "ignored\n")
    _write(tmp_path, "main.py", "print(1)\n")

    result = discover_python_files(tmp_path, max_files=100, max_single_file_size_mb=2)

    assert [f.relative_path for f in result.files] == ["main.py"]


def test_skips_symlinked_file_and_directory(tmp_path: Path) -> None:
    real_dir = tmp_path / "real_pkg"
    real_dir.mkdir()
    (real_dir / "mod.py").write_text("z = 1\n")
    (tmp_path / "linked_pkg").symlink_to(real_dir, target_is_directory=True)

    real_file = tmp_path / "real_file.py"
    real_file.write_text("a = 1\n")
    (tmp_path / "linked_file.py").symlink_to(real_file)

    result = discover_python_files(tmp_path, max_files=100, max_single_file_size_mb=2)

    assert [f.relative_path for f in result.files] == ["real_file.py", "real_pkg/mod.py"]


def test_reports_oversized_file_as_skipped_without_dropping_others(tmp_path: Path) -> None:
    _write(tmp_path, "huge.py", "x = 1\n" * 300_000)  # ~1.8MB, over the 1MB cap below
    _write(tmp_path, "small.py", "y = 2\n")

    result = discover_python_files(tmp_path, max_files=100, max_single_file_size_mb=1)

    assert [f.relative_path for f in result.files] == ["small.py"]
    assert len(result.skipped) == 1
    assert result.skipped[0].relative_path == "huge.py"
    assert result.skipped[0].reason == "too_large"


def test_reports_overflow_past_max_files_as_skipped(tmp_path: Path) -> None:
    for i in range(5):
        _write(tmp_path, f"mod_{i}.py", "x = 1\n")

    result = discover_python_files(tmp_path, max_files=3, max_single_file_size_mb=2)

    assert [f.relative_path for f in result.files] == ["mod_0.py", "mod_1.py", "mod_2.py"]
    assert [s.relative_path for s in result.skipped] == ["mod_3.py", "mod_4.py"]
    assert all(s.reason == "max_files_exceeded" for s in result.skipped)


def test_empty_directory_yields_no_files(tmp_path: Path) -> None:
    result = discover_python_files(tmp_path, max_files=100, max_single_file_size_mb=2)

    assert result.files == ()
    assert result.skipped == ()
