"""D-60: local six-process runner must reject stale frontend dist builds.

The not-yet-delivered ITSM dist is the sole explicit D-89 exemption: it is
announced as pending, while any missing or stale non-ITSM dist remains fatal.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_local_runner():
    spec = importlib.util.spec_from_file_location(
        "local_subsystems_freshness_under_test", ROOT / "deploy" / "local_subsystems.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _touch(path: Path, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    os.utime(path, (mtime, mtime))


def _fake_repo(
    tmp_path: Path, *, dist_mtime: float, source_mtime: float, include_itsm: bool = True
) -> Path:
    root = tmp_path / "repo"
    frontend = root / "frontend"
    _touch(frontend / "src" / "main.ts", source_mtime)
    _touch(frontend / "apps" / "aam" / "main.ts", source_mtime - 10)
    _touch(frontend / "package.json", source_mtime - 20)
    _touch(frontend / "vite.config.ts", source_mtime - 30)
    for name in ("aam", "dev-release", "release-audit", "infra", "obs"):
        _touch(frontend / "dist" / name / "index.html", dist_mtime)
    if include_itsm:
        _touch(frontend / "dist" / "itsm" / "index.html", dist_mtime)
    return root


def _run_args(*, skip_dist_check: bool = False, allow_stale_dist: bool = False) -> argparse.Namespace:
    return argparse.Namespace(
        port_base=8181,
        admin_pass="LocalDemo!2026",
        no_seed=False,
        no_collector=False,
        timeout=1.0,
        keep_data=False,
        skip_dist_check=skip_dist_check,
        allow_stale_dist=allow_stale_dist,
    )


def _patch_runner(monkeypatch, local, root: Path):
    captured = {}

    def _abort_spawn(entry, repo_root):
        captured["spawned"] = entry["key"]
        raise RuntimeError("stop before launching uvicorn")

    monkeypatch.setattr(local, "ROOT", root)
    monkeypatch.setattr(local, "_spawn", _abort_spawn)
    return captured


def test_fresh_dist_build_passes_the_freshness_gate(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=2_000.0, source_mtime=1_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args()) == 1  # aborted at _spawn, i.e. the gate did not reject
    assert captured == {"spawned": "aam"}
    err = capsys.readouterr().err
    assert "stale:" not in err
    assert "已过期" not in err


def test_stale_dist_fails_with_exit_2_and_lists_every_stale_app(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=1_000.0, source_mtime=2_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args()) == 2
    assert captured == {}
    err = capsys.readouterr().err
    assert "cd frontend && npm ci && npm run build" in err
    for key in ("aam", "dev", "audit", "infra", "obs", "itsm"):
        assert f"stale: {key} (" in err
    assert "frontend/src/main.ts" in err


def test_allow_stale_dist_warns_and_continues(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=1_000.0, source_mtime=2_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args(allow_stale_dist=True)) == 1
    assert captured == {"spawned": "aam"}
    err = capsys.readouterr().err
    assert "stale: aam (" in err
    assert "--allow-stale-dist" in err


def test_skip_dist_check_bypasses_freshness_gate(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=1_000.0, source_mtime=2_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args(skip_dist_check=True)) == 1
    assert captured == {"spawned": "aam"}
    assert "stale:" not in capsys.readouterr().err


def test_missing_shared_source_is_undeterminable_and_does_not_fail(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = tmp_path / "repo"
    for name in ("aam", "dev-release", "release-audit", "infra", "obs", "itsm"):
        _touch(root / "frontend" / "dist" / name / "index.html", 1_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.latest_frontend_source(root / "frontend") is None
    assert local.run(_run_args()) == 1
    assert captured == {"spawned": "aam"}
    assert "无法判定" in capsys.readouterr().err


def test_missing_itsm_dist_is_disclosed_and_never_reported_as_fresh(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=2_000.0, source_mtime=1_000.0, include_itsm=False)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args()) == 1  # aborts at spawn only after the gate accepts the other five
    assert captured == {"spawned": "aam"}
    err = capsys.readouterr().err
    assert "[pending] itsm" in err
    assert "itsm" in err and "index.html" in err
    assert "deferred" in err
    assert "stale:" not in err


def test_missing_other_dist_still_fails_even_when_itsm_is_pending(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=2_000.0, source_mtime=1_000.0, include_itsm=False)
    (root / "frontend" / "dist" / "obs" / "index.html").unlink()
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(_run_args()) == 2
    assert captured == {}
    err = capsys.readouterr().err
    assert "[pending] itsm" in err
    assert "前端构建产物缺失" in err
    assert "obs" in err
    assert "itsm/index.html" not in err.split("缺少：", 1)[1]


def test_port_base_must_leave_five_successor_ports_within_range(tmp_path, monkeypatch, capsys):
    local = _load_local_runner()
    root = _fake_repo(tmp_path, dist_mtime=2_000.0, source_mtime=1_000.0)
    captured = _patch_runner(monkeypatch, local, root)

    assert local.run(argparse.Namespace(**{**_run_args().__dict__, "port_base": 65531})) == 2
    assert captured == {}
    assert "连续 6 个端口" in capsys.readouterr().err
    assert local.run(argparse.Namespace(**{**_run_args().__dict__, "port_base": 65530})) == 1
    assert captured == {"spawned": "aam"}


def test_latest_frontend_source_ignores_empty_dirs_and_picks_newest_file(tmp_path):
    local = _load_local_runner()
    frontend = tmp_path / "frontend"
    (frontend / "src").mkdir(parents=True)
    assert local.latest_frontend_source(frontend) is None

    _touch(frontend / "src" / "a.ts", 100.0)
    _touch(frontend / "apps" / "obs" / "b.ts", 300.0)
    _touch(frontend / "vite.config.ts", 200.0)
    found = local.latest_frontend_source(frontend)
    assert found is not None
    assert found[0] == 300.0
    assert found[1].name == "b.ts"


def test_cli_help_exposes_allow_stale_dist_flag():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "deploy" / "local_subsystems.py"), "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--allow-stale-dist" in proc.stdout
    assert "--skip-dist-check" in proc.stdout
