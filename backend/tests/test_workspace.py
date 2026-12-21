import os
import time

from app.services import workspace


def test_remove_workspace_removes_directory(tmp_path):
    target = tmp_path / "ws"
    target.mkdir()
    (target / "f.txt").write_text("x")

    workspace.remove_workspace(target)

    assert not target.exists()


def test_remove_workspace_is_noop_for_none_and_missing_path(tmp_path):
    workspace.remove_workspace(None)
    workspace.remove_workspace(tmp_path / "does-not-exist")


def test_workspace_path_for_job_creates_root(tmp_path, settings, monkeypatch):
    import uuid

    root = tmp_path / "workspaces-root"
    monkeypatch.setattr(settings, "workspace_root", root)

    job_id = uuid.uuid4()
    path = workspace.workspace_path_for_job(settings, job_id)

    assert root.exists()
    assert path == root / str(job_id)


def test_sweep_expired_workspaces_removes_only_old_dirs(tmp_path, settings, monkeypatch):
    monkeypatch.setattr(settings, "workspace_root", tmp_path)
    monkeypatch.setattr(settings, "workspace_retention_hours", 1)

    old_dir = tmp_path / "old-job"
    old_dir.mkdir()
    (old_dir / "f.txt").write_text("x")
    old_time = time.time() - 3700
    os.utime(old_dir, (old_time, old_time))

    fresh_dir = tmp_path / "fresh-job"
    fresh_dir.mkdir()

    removed = workspace.sweep_expired_workspaces(settings)

    assert str(old_dir) in removed
    assert not old_dir.exists()
    assert fresh_dir.exists()


def test_sweep_expired_workspaces_handles_missing_root(tmp_path, settings, monkeypatch):
    monkeypatch.setattr(settings, "workspace_root", tmp_path / "does-not-exist")
    assert workspace.sweep_expired_workspaces(settings) == []
