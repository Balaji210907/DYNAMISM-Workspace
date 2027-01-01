"""Disposable Git remotes only. No project history, tokens, GitHub or local services required."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def command(directory, *args, success=True):
    result = subprocess.run(args, cwd=directory, capture_output=True, timeout=65, encoding="utf-8", errors="replace")
    if success:
        assert not result.returncode, (args, result.stdout, result.stderr)
    return result


def git(directory, *args):
    return command(directory, "git", *args).stdout.strip()


def commit(directory, changes):
    for name, text in changes.items():
        path = directory / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text + "\n", encoding="utf-8")
    git(directory, "add", ".")
    git(directory, "commit", "-qm", "Test revision")
    return git(directory, "rev-parse", "HEAD")


def publish(seed, changes):
    revision = commit(seed, changes)
    git(seed.parent / "team.git", "fetch", str(seed), "refs/heads/main:refs/heads/main")
    return revision


def run(repo, *args, expected=0, wrapper=None):
    if wrapper == "ps":
        program = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", repo / "scripts/update.ps1"]
    elif wrapper == "bash":
        binary = "bash"
        if os.name == "nt":
            # Git Bash and PowerShell expose different git.exe paths on the same installation.
            home = Path(shutil.which("git")).resolve().parents[1]
            if home.name.lower() in {"ucrt64", "mingw64", "mingw32", "usr"}:
                home = home.parent
            binary = home / "bin/bash.exe"
        program = [binary, (repo / "scripts/update.sh").as_posix()]
    else:
        program = [sys.executable, "-I", repo / "scripts/git_sync.py"]
    result = command(repo.parent if wrapper else repo, *program, *args, success=False)
    assert result.returncode == expected, (args, result.returncode, result.stdout, result.stderr)
    return json.loads(result.stdout)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("DYNAMISM_OFFLINE", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    for key in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(key + "_NAME", "Isolated fixture")
        monkeypatch.setenv(key + "_EMAIL", "fixture@example.invalid")
    seed = tmp_path / "owner"
    team = tmp_path / "team.git"
    repo = tmp_path / "team checkout"
    git(tmp_path, "init", "-q", "-b", "main", str(seed))
    (seed / "scripts").mkdir()
    for name in ("update.sh", "update.ps1", "git_sync.py"):
        source = ROOT / "scripts" / name
        (seed / "scripts" / name).write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
    commit(seed, {".gitignore": ".run/\n.env", "a file.txt": "shared", "b.txt": "shared"})
    git(tmp_path, "clone", "--bare", "-q", str(seed), str(team))
    git(team, "branch", "feature")
    git(tmp_path, "clone", "-q", "-b", "feature", str(team), str(repo))
    (repo / ".run").mkdir()
    (repo / ".env").write_text("LOCAL_ONLY", encoding="ascii")
    yield seed, repo
    if (repo / ".run/git-sync.pid").exists():
        run(repo, "--stop")
    assert git(repo, "branch", "--show-current") == "feature"
    assert (repo / ".env").read_text(encoding="ascii") == "LOCAL_ONLY"


def wait_for(repo, predicate):
    limit = time.monotonic() + 35
    path = repo / ".run/git-sync.status.json"
    state = {}
    while time.monotonic() < limit:
        if path.exists():
            state = json.loads(path.read_text(encoding="utf-8"))
            if predicate(state):
                return state
        time.sleep(0.2)
    pytest.fail(f"Watcher timeout: {state}")


def test_current_check_and_custom_remote(repos):
    seed, repo = repos
    assert run(repo, "--check")["state"] == "CURRENT"
    start = git(repo, "rev-parse", "HEAD")
    publish(seed, {"apps/web/page.tsx": "new"})
    git(repo, "remote", "rename", "origin", "team")
    info = run(repo, "--check")
    assert info["state"] == "UPDATE" and info["base_ref"] == "team/main"
    assert info["base_divergence"] == {"ahead": 0, "behind": 1}
    assert info["upstream_divergence"] == {"ahead": 0, "behind": 0}
    assert git(repo, "rev-parse", "HEAD") == start
    assert run(repo, "--integrate-main", "--base-ref", "team/main")["state"] == "APPLIED"


def test_two_remotes_ff_then_preflight_and_merge(repos):
    seed, repo = repos
    git(repo, "remote", "add", "upstream", str(seed))
    own = seed.parent / "coworker"
    git(seed.parent, "clone", "-q", "-b", "feature", str(seed.parent / "team.git"), str(own))
    new = commit(own, {"apps/api/dynamism/worker.py": "feature update"})
    git(seed.parent / "team.git", "fetch", str(own), "refs/heads/feature:refs/heads/feature")
    main = commit(seed, {"apps/web/page.tsx": "base update"})
    info = run(repo, "--integrate-main", "--base-ref", "upstream/main")
    assert info["state"] == "APPLIED" and info["upstream"] == "origin/feature"
    assert git(repo, "rev-parse", "HEAD^1") == new and git(repo, "rev-parse", "HEAD^2") == main
    assert any("worker" in item for item in info["reload_actions"])
    assert any("Fast Refresh" in item for item in info["reload_actions"])
    assert git(repo, "rev-parse", "@{u}") == new


def test_upstream_only_and_divergence(repos):
    seed, repo = repos
    own = seed.parent / "parallel"
    team = seed.parent / "team.git"
    git(seed.parent, "clone", "-q", "-b", "feature", str(team), str(own))
    new = commit(own, {"first": "F"})
    git(team, "fetch", str(own), "refs/heads/feature:refs/heads/feature")
    assert run(repo, "--sync")["after"] == new
    local = commit(repo, {"second": "L"})
    commit(own, {"third": "R"})
    git(team, "fetch", str(own), "refs/heads/feature:refs/heads/feature")
    info = run(repo, "--integrate-main", expected=1)
    assert info["state"] == "BLOCKED" and info["upstream_divergence"] == {"ahead": 1, "behind": 1}
    assert git(repo, "rev-parse", "HEAD") == local


def test_conflicts_pause_no_mutation(repos):
    seed, repo = repos
    local = commit(repo, {"a file.txt": "left", "b.txt": "left"})
    publish(seed, {"a file.txt": "right", "b.txt": "right"})
    info = run(repo, "--integrate-main", expected=1)
    assert info["state"] == "BLOCKED" and sorted(info["conflicts"]) == ["a file.txt", "b.txt"]
    assert run(repo, "--check")["state"] == "PAUSED"
    assert run(repo, "--status")["conflicts"] == info["conflicts"]
    assert not git(repo, "status", "--porcelain")
    assert git(repo, "rev-parse", "HEAD") == local
    assert "a file.txt" in (repo / ".run/git-sync.log").read_text()


def test_dirty_and_operation_blocks(repos):
    seed, repo = repos
    before = git(repo, "rev-parse", "HEAD")
    publish(seed, {"file": "new"})
    edit = repo / "local file"
    edit.write_text("unsaved")
    info = run(repo, "--integrate-main", expected=1)
    assert info["dirty_count"] == 1 and info["state"] == "BLOCKED" and edit.read_text() == "unsaved"
    commit(repo, {"local file": "unsaved"})
    clean = git(repo, "rev-parse", "HEAD")
    marker = repo / ".git/MERGE_HEAD"
    marker.write_text(before + "\n", encoding="ascii")
    info = run(repo, "--integrate-main", expected=1)
    assert "MERGE_HEAD" in info["detail"] and marker.exists()
    assert not git(repo, "status", "--porcelain") and git(repo, "rev-parse", "HEAD") == clean


def test_offline_stale_locks_and_rotation(repos):
    seed, repo = repos
    runtime = repo / ".run"
    (runtime / "git-sync.pid").write_text("2147483646")
    (runtime / "git-sync.lock").write_text("2147483646")
    (runtime / "git-sync.log").write_bytes(b"x" * (1024 * 1024))
    assert run(repo, "--check", "--offline")["state"] == "OFFLINE"
    assert (runtime / "git-sync.log.1").exists()
    assert not (runtime / "git-sync.pid").exists()
    lock = runtime / "git-sync.lock.d"
    lock.mkdir()
    (lock / "pid").write_text(str(os.getpid()))
    assert run(repo, "--check", expected=2)["state"] == "BUSY"
    (lock / "pid").write_text("2147483646")
    git(repo, "remote", "set-url", "origin", str(seed.parent / "absent.git"))
    assert run(repo, "--check", "--bash")["state"] == "OFFLINE"
    assert not lock.exists()
    git(repo, "remote", "set-url", "origin", str(seed.parent / "team.git"))
    assert run(repo, "--check")["state"] == "CURRENT"


def test_change_guidance(repos):
    seed, repo = repos
    names = ["apps/web/page.tsx", "apps/api/dynamism/services/job.py", "apps/api/requirements-windows.lock",
             "apps/web/package-lock.json", "database/migrations/versions/one.py", ".env.example",
             "models/install.json", "services/model_gateway/app.py"]
    publish(seed, dict.fromkeys(names, "test"))
    info = run(repo, "--integrate-main")
    assert sorted(info["changed_files"]) == sorted(names)
    for word in ("Fast Refresh", "API", "worker", "pip install", "npm", "database", ".env", "cache", "gateway"):
        assert word in str(info["reload_actions"])


def test_watcher_fetch_pause_resume_stop(repos):
    seed, repo = repos
    before = git(repo, "rev-parse", "HEAD")
    start = run(repo, "--watch", "--interval", "5")
    assert start["state"] == "STARTING"
    wait_for(repo, lambda s: s["state"] == "CURRENT")
    assert run(repo, "--watch", expected=1)["state"] == "BLOCKED"
    run(repo, "--pause")
    publish(seed, {"file": "change"})
    wait_for(repo, lambda s: s["state"] == "PAUSED")
    assert git(repo, "rev-parse", "origin/main") == before
    run(repo, "--resume")
    wait_for(repo, lambda s: s["state"] == "UPDATE")
    assert git(repo, "rev-parse", "HEAD") == before
    assert run(repo, "--stop")["state"] == "STOPPED"
    assert not (repo / ".run/git-sync.pid").exists()


def test_auto_watch_merges_clean_feature_and_recovers_network(repos):
    seed, repo = repos
    local = commit(repo, {"feature": "mine"})
    main = publish(seed, {"apps/web/layout.tsx": "theirs"})
    git(repo, "remote", "set-url", "origin", str(seed.parent / "unavailable.git"))
    run(repo, "--watch", "--auto-integrate", "--interval", "5")
    wait_for(repo, lambda s: s["state"] == "OFFLINE")
    git(repo, "remote", "set-url", "origin", str(seed.parent / "team.git"))
    info = wait_for(repo, lambda s: s["state"] == "APPLIED")
    assert info["before"] == local and git(repo, "rev-parse", "HEAD^2") == main
    assert git(repo, "rev-parse", "HEAD^1") == local
    assert git(repo, "rev-parse", "origin/feature") != info["after"]
    assert run(repo, "--stop")["state"] == "STOPPED"


@pytest.mark.parametrize("wrapper", ["bash", "ps"] if os.name == "nt" else ["bash"])
def test_editor_independent_wrappers(repos, wrapper):
    _, repo = repos
    flags = ["-Check", "-BaseRef", "origin/main"] if wrapper == "ps" else ["--check", "--base-ref", "origin/main"]
    assert run(repo, *flags, wrapper=wrapper)["state"] == "CURRENT"
    flags = ["-Watch", "-IntervalSeconds", "5"] if wrapper == "ps" else ["--watch", "--interval", "5"]
    assert run(repo, *flags, wrapper=wrapper)["watcher_pid"]
    wait_for(repo, lambda s: s.get("watcher_pid") and s["state"] == "CURRENT")
    assert run(repo, "-Stop" if wrapper == "ps" else "--stop", wrapper=wrapper)["state"] == "STOPPED"



def test_paused_status_and_minimum_interval(repos):
    _, repo = repos
    cmd = command(repo, sys.executable, "-I", "scripts/git_sync.py", "--watch", "--interval", "4", success=False)
    assert cmd.returncode == 2 and not (repo / ".run/git-sync.pid").exists()
    assert run(repo, "--pause")["state"] == "PAUSED"
    assert json.loads((repo / ".run/git-sync.status.json").read_text())["state"] == "PAUSED"
    assert run(repo, "--resume")["state"] == "RESUMED"
    assert not (repo / ".run/git-sync.pause").exists()


def test_conflicting_base_does_not_apply_pending_upstream(repos):
    seed, repo = repos
    team = seed.parent / "team.git"
    other = seed.parent / "teammate"
    before = git(repo, "rev-parse", "HEAD")
    git(seed.parent, "clone", "-q", "-b", "feature", str(team), str(other))
    commit(other, {"b.txt": "peer"})
    git(team, "fetch", str(other), "refs/heads/feature:refs/heads/feature")
    publish(seed, {"b.txt": "owner"})
    info = run(repo, "--integrate-main", expected=1)
    assert info["conflicts"] == ["b.txt"] and git(repo, "rev-parse", "HEAD") == before
    assert not git(repo, "status", "--porcelain")


def test_never_replace_ignored_environment(repos):
    seed, repo = repos
    (seed / ".env").write_text("synthetic fixture", encoding="ascii")
    git(seed, "add", "-f", ".env")
    publish(seed, {"file": "test"})
    before = git(repo, "rev-parse", "HEAD")
    assert run(repo, "--integrate-main", expected=1)["state"] == "BLOCKED"
    assert git(repo, "rev-parse", "HEAD") == before


def test_no_upstream_tracking_created(repos):
    seed, repo = repos
    git(repo, "branch", "--unset-upstream")
    latest = publish(seed, {"docs/readme": "v2"})
    assert run(repo, "--integrate-main")["after"] == latest
    assert not git(repo, "for-each-ref", "--format=%(upstream)", "refs/heads/feature")


def test_nonstandard_primary_and_refspec_guard(repos):
    seed, repo = repos
    git(seed.parent / "team.git", "branch", "trunk")
    git(repo, "fetch", "-q", "origin")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    assert run(repo, "--check")["base_ref"] == "origin/trunk"
    git(repo, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")
    assert run(repo, "--check", expected=1)["state"] == "BLOCKED"



def test_fetch_only_default_interval_and_live_lock(repos):
    _, repo = repos
    marker = repo / ".run/git-sync.lock"
    marker.write_text(str(os.getpid()))
    assert run(repo, "--check", "--bash", expected=2)["state"] == "BUSY"
    marker.unlink()
    started = run(repo, "--watch")
    assert started["interval_seconds"] == 60 and not started["auto_integrate"]
    assert run(repo, "--stop")["state"] == "STOPPED"


def test_manual_verification_is_offline_and_read_only(repos):
    _, repo = repos
    before = git(repo, "rev-parse", "HEAD")
    state = run(repo, "--check", "--verify")
    assert set(state["checks"]) == {"pip", "web", "migration_heads"}
    assert git(repo, "rev-parse", "HEAD") == before and not git(repo, "status", "--porcelain")
