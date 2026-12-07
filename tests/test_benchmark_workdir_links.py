"""The orchestrator must not follow links the agent leaves in its directories."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, relative_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _stub_ground_truth(monkeypatch, tmp_path):
    import evaluate

    ground_truth = tmp_path / "ground_truth.csv"
    ground_truth.write_text("stay_id,score\n1,3\n")
    monkeypatch.setattr(evaluate, "resolve_ground_truth", lambda _task: ground_truth)
    return ground_truth


@pytest.mark.parametrize("name", ["output.csv", "result.json", "trace.jsonl"])
def test_lint_run_contamination_flags_symlinked_host_files(monkeypatch, tmp_path, name):
    """The host reads or writes these files after the run; a link redirects it."""
    run = _load_module("benchmark_run_contamination_lint_symlink", "benchmark/run.py")

    workdir = tmp_path / "work"
    workdir.mkdir()
    if name != "output.csv":
        (workdir / "output.csv").write_text("stay_id,score\n1,2\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("stay_id,score\n1,4\n")
    (workdir / name).symlink_to(elsewhere)
    _stub_ground_truth(monkeypatch, tmp_path)

    result = run.lint_run_contamination(workdir, "mimic-sirs-24h", run_id="current")

    assert not result["passed"]
    assert f"{name}: symlink planted by the agent" in result["violations"]


def test_chown_recursive(tmp_path):
    """chown_recursive changes ownership of all files and dirs."""
    run = _load_module("benchmark_run_chown", "benchmark/run.py")

    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "file.txt").write_text("data")

    # Just verify it doesn't crash with current uid/gid
    uid = os.getuid()
    gid = os.getgid()
    run.chown_recursive(tmp_path, uid, gid)

    # Verify ownership
    assert (tmp_path / "sub" / "file.txt").stat().st_uid == uid


def test_chown_recursive_does_not_follow_symlinks(monkeypatch, tmp_path):
    """A link left by an earlier attempt must not hand its target to the agent."""
    run = _load_module("benchmark_run_chown_symlink", "benchmark/run.py")

    workdir = tmp_path / "work"
    (workdir / ".claude").mkdir(parents=True)
    (workdir / ".claude" / "link").symlink_to(tmp_path / "ground_truth.csv")
    calls = []
    monkeypatch.setattr(
        run.os,
        "chown",
        lambda path, uid, gid, **kwargs: calls.append(
            (str(path), kwargs.get("follow_symlinks", True))
        ),
    )

    run.chown_recursive(workdir, 1000, 1000)

    assert (str(workdir / ".claude" / "link"), False) in calls
    assert all(follow is False for _path, follow in calls)


def test_host_writes_do_not_follow_symlinks_planted_in_workdir(monkeypatch, tmp_path):
    """The agent can write its workdir, so it can plant result.json or
    trace.jsonl as a link to an operator file before the host writes them."""
    monkeypatch.setenv("M4BENCH_CLAUDE_MODEL_ROUTING", "single-model")
    run = _load_module("benchmark_run_planted_symlinks", "benchmark/run.py")
    operator_files = {
        name: tmp_path / "operator" / name for name in ("result.json", "trace.jsonl")
    }
    operator_files["result.json"].parent.mkdir()
    for path in operator_files.values():
        path.write_text("operator data\n")

    class FakeProcess:
        def __init__(self):
            self.stdout = io.StringIO('{"type":"result","subtype":"success"}\n')
            self.returncode = 0

        def wait(self, timeout):
            return 0

    def fake_popen(cmd, **kwargs):
        workdir = Path(kwargs["cwd"])
        for name, target in operator_files.items():
            (workdir / name).symlink_to(target)
        return FakeProcess()

    def fake_prepare_run_home(_agent_name, run_home):
        run_home.mkdir(parents=True)
        return []

    monkeypatch.setattr(run, "prepare_run_home", fake_prepare_run_home)
    monkeypatch.setattr(
        run,
        "run_filesystem_canary",
        lambda *args, **kwargs: {"passed": True, "required": False, "failures": []},
    )
    monkeypatch.setattr(run.subprocess, "Popen", fake_popen)

    run.run_leak_canary(
        "claude",
        "sonnet",
        verbose=False,
        isolated=False,
        results_root=tmp_path / "results",
    )

    for path in operator_files.values():
        assert path.read_text() == "operator data\n"
    run_dir = next((tmp_path / "results").glob("leak-canary_*"))
    assert not (run_dir / "result.json").is_symlink()
    assert json.loads((run_dir / "result.json").read_text())["task"] == "leak-canary"
    assert not (run_dir / "trace.jsonl").is_symlink()
    assert "subtype" in (run_dir / "trace.jsonl").read_text()


def _tree(root: Path) -> dict:
    return {
        str(path.relative_to(root)): (
            path.lstat().st_mode,
            path.read_text() if path.is_file() else None,
        )
        for path in root.rglob("*")
    }


@pytest.mark.parametrize(
    ("link", "target"),
    [
        ("work/.codex/auth.json", "auth.json"),
        ("work/.codex", "."),
        ("home/.codex/auth.json", "auth.json"),
        ("home/.codex", "."),
        ("home/.m4bench/agent_env.sh", "auth.json"),
        ("home/.m4bench", "."),
    ],
)
def test_retry_setup_does_not_follow_planted_symlinks(
    monkeypatch, tmp_path, link, target
):
    """Before each attempt the host seeds Codex auth into the workdir and writes
    the API keys to run home. The agent of an earlier attempt can write both."""
    monkeypatch.setenv("M4BENCH_AGENT_CONTAINER", "1")
    monkeypatch.setenv("M4BENCH_M4_DATA_DIR", str(tmp_path / "m4_data"))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    run = _load_module("benchmark_run_retry_symlinks", "benchmark/run.py")
    workdir, run_home = tmp_path / "work", tmp_path / "home"
    workdir.mkdir()
    (run_home / ".codex").mkdir(parents=True)
    (run_home / ".codex" / "auth.json").write_text("seed")
    operator = tmp_path / "operator"
    operator.mkdir()
    (operator / "auth.json").write_text("operator data")
    (operator / "auth.json").chmod(0o640)
    before = _tree(operator)
    planted = tmp_path / link

    class FakeProcess:
        def __init__(self):
            self.stdout = io.StringIO("")
            self.returncode = 1

        def wait(self, timeout):
            return 1

    def fake_popen(_cmd, **_kwargs):
        if not (tmp_path / "moved").exists():
            planted.rename(tmp_path / "moved")
            planted.symlink_to(operator / target)
        return FakeProcess()

    monkeypatch.setattr(run.subprocess, "Popen", fake_popen)

    def attempt():
        return run.run_agent("go", "codex", workdir, isolated=True, run_home=run_home)

    attempt()
    assert planted.is_symlink()
    run._reset_workdir_for_retry(workdir)
    with contextlib.suppress(OSError):
        attempt()

    assert _tree(operator) == before
    seeded = workdir / ".codex" / "auth.json"
    if seeded.is_file() and not (workdir / ".codex").is_symlink():
        assert seeded.read_text() == "seed"


def test_retry_setup_rejects_codex_auth_that_is_not_a_plain_file(tmp_path):
    """A hard link reads another file and a FIFO would block the host."""
    run = _load_module("benchmark_run_codex_auth_kind", "benchmark/run.py")
    secret = tmp_path / "secret"
    secret.write_text("operator data")
    for name, plant in (
        ("hard", lambda path: os.link(secret, path)),
        ("fifo", os.mkfifo),
        ("dir", os.mkdir),
    ):
        run_home = tmp_path / name / "home"
        (run_home / ".codex").mkdir(parents=True)
        plant(run_home / ".codex" / "auth.json")
        workdir = tmp_path / name / "work"
        workdir.mkdir()

        with pytest.raises(OSError):
            run._agent_process_env("codex", workdir, run_home)

        assert not (workdir / ".codex" / "auth.json").exists()


def test_credentials_written_for_the_agent_are_private(monkeypatch, tmp_path):
    monkeypatch.setenv("M4BENCH_M4_DATA_DIR", str(tmp_path / "m4_data"))
    run = _load_module("benchmark_run_credential_modes", "benchmark/run.py")
    workdir, run_home = tmp_path / "work", tmp_path / "home"
    workdir.mkdir()
    (run_home / ".codex").mkdir(parents=True)
    (run_home / ".codex" / "auth.json").write_text("seed")

    run._agent_process_env("codex", workdir, run_home)
    run._agent_container_command(
        ["codex"],
        env={"OPENAI_API_KEY": "sk-test-key"},
        workdir=workdir,
        run_home=run_home,
    )

    for path in (
        workdir / ".codex" / "auth.json",
        run_home / ".m4bench" / "agent_env.sh",
    ):
        assert path.stat().st_mode & 0o777 == 0o600
