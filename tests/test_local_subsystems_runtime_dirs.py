"""D-40: local six-process runner must isolate mutable runtime directories."""

import argparse
import importlib.util
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_local_runner():
    spec = importlib.util.spec_from_file_location(
        "local_subsystems_under_test", ROOT / "deploy" / "local_subsystems.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _run_args(*, keep_data: bool) -> argparse.Namespace:
    return argparse.Namespace(
        port_base=8181,
        admin_pass="LocalDemo!2026",
        no_seed=False,
        no_collector=False,
        timeout=1.0,
        keep_data=keep_data,
        skip_dist_check=True,
    )


def test_local_runtime_dirs_are_under_one_run_root_and_outside_repo_data(tmp_path):
    local = _load_local_runner()
    run_root = tmp_path / "dsh-local-subsystems-fixture"
    prepared = local.prepare_runtime_dirs(run_root)
    expected = {
        "OPS_UPLOAD_DIR": run_root / "uploads",
        "OPS_COMPLIANCE_ARCHIVE_DIR": run_root / "compliance_archives",
        "OPS_SSH_RECORDING_DIR": run_root / "recordings" / "ssh",
    }
    assert prepared == expected
    assert all(path.is_dir() for path in prepared.values())
    assert all(run_root in path.parents for path in prepared.values())

    repo_data = ROOT / "data"
    assert all(
        path != repo_data / relative
        for path, relative in zip(
            prepared.values(), ("uploads", "compliance_archives", "recordings/ssh"), strict=True
        )
    )

    plan = local.build_launch_plan(
        port_base=8181,
        admin_pass="LocalDemo!2026",
        client_secrets={
            app["client_id"]: "test-secret-" + app["client_id"] for app in local.APPS if app["client_id"]
        },
        runtime_dir=run_root,
        parent_env={"OPS_UPLOAD_DIR": "C:\\must-not-leak\\uploads", "PATH": "/usr/bin"},
    )
    assert [entry["key"] for entry in plan] == ["aam", "dev", "audit", "infra", "obs", "itsm"]
    for entry in plan:
        assert all(entry["env"][key] == str(path) for key, path in expected.items())

    assert local.runtime_dir_env(run_root) == {key: str(path) for key, path in expected.items()}

    default_plan = local.build_launch_plan(
        port_base=8181,
        client_secrets={
            app["client_id"]: "test-secret-" + app["client_id"] for app in local.APPS if app["client_id"]
        },
        parent_env={"PATH": "/usr/bin"},
    )
    default_env = default_plan[0]["env"]
    default_upload = Path(default_env["OPS_UPLOAD_DIR"])
    default_compliance = Path(default_env["OPS_COMPLIANCE_ARCHIVE_DIR"])
    default_recording = Path(default_env["OPS_SSH_RECORDING_DIR"])
    assert default_upload.name == "uploads"
    assert default_upload.parent.name.startswith("dsh-local-subsystems-")
    assert default_compliance.parent == default_upload.parent
    assert default_recording.parents[1] == default_upload.parent
    assert ROOT / "data" not in default_upload.parents
    assert ROOT / "data" not in default_compliance.parents
    assert ROOT / "data" not in default_recording.parents


def test_local_admin_password_is_explicit_or_random_per_run():
    local = _load_local_runner()
    supplied, generated = local.resolve_local_admin_password("Supplied!Password2026")
    assert supplied == "Supplied!Password2026"
    assert generated is False

    first, first_generated = local.resolve_local_admin_password(environ={})
    second, second_generated = local.resolve_local_admin_password(environ={})
    assert first_generated and second_generated
    assert first != second
    assert len(first) >= 24 and all(char in first for char in "Aa1!")
    assert "admin123" not in first.lower()


def test_local_admin_password_prefers_environment(monkeypatch):
    local = _load_local_runner()
    monkeypatch.setenv("OPS_ADMIN_PASS", "FromEnvironment!2026")
    password, generated = local.resolve_local_admin_password()
    assert password == "FromEnvironment!2026"
    assert generated is False


def _abort_before_launch(entry, root, captured, expected_root_prefix):
    assert Path(root) == ROOT
    upload = Path(entry["env"]["OPS_UPLOAD_DIR"])
    compliance = Path(entry["env"]["OPS_COMPLIANCE_ARCHIVE_DIR"])
    recording = Path(entry["env"]["OPS_SSH_RECORDING_DIR"])
    run_root = upload.parent
    assert run_root.name.startswith(expected_root_prefix)
    assert compliance.parent == run_root and recording.parents[1] == run_root
    assert upload.is_dir() and compliance.is_dir() and recording.is_dir()
    captured["root"] = run_root
    raise RuntimeError("stop before launching uvicorn")


def test_local_runner_without_keep_data_removes_runtime_directories(monkeypatch):
    local = _load_local_runner()
    captured = {}
    monkeypatch.setattr(
        local,
        "_spawn",
        lambda entry, root: _abort_before_launch(entry, root, captured, "dsh-local-subsystems-"),
    )
    assert local.run(_run_args(keep_data=False)) == 1
    run_root = captured["root"]
    assert not run_root.exists()


def test_local_runner_with_keep_data_preserves_runtime_directories(monkeypatch):
    local = _load_local_runner()
    captured = {}
    monkeypatch.setattr(
        local,
        "_spawn",
        lambda entry, root: _abort_before_launch(entry, root, captured, "dsh-local-subsystems-"),
    )
    assert local.run(_run_args(keep_data=True)) == 1
    run_root = captured["root"]
    try:
        assert run_root.is_dir()
        assert all(path.is_dir() for path in local.local_runtime_dirs(run_root).values())
    finally:
        shutil.rmtree(run_root, ignore_errors=True)
