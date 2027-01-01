"""Local branch sync. No third-party packages, editor, server or credentials in state."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".run"
PID = RUN / "git-sync.pid"
LOCK = RUN / "git-sync.lock"
LOCK_DIR = RUN / "git-sync.lock.d"
STATUS = RUN / "git-sync.status.json"
LOG = RUN / "git-sync.log"
PAUSE = RUN / "git-sync.pause"
STOP = RUN / "git-sync.stop"
WINDOWS = os.name == "nt"
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_MERGE_AUTOEDIT="no",
               GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"):
    GIT_ENV.pop(key, None)
GIT_ENV.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=10")


class Blocked(Exception):
    pass


class Busy(Exception):
    pass


def stamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def write(path, text):
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(text + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def live(path):
    raw = read(path)
    if not raw.isdecimal() or not 0 < int(raw) < 2**31:
        return None
    pid = int(raw)
    if WINDOWS:
        # os.kill(pid, 0) can terminate a process on Windows.
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenProcess.restype = wintypes.HANDLE
        handle = api.OpenProcess(0x100000, False, pid)
        if not handle:
            return pid if ctypes.get_last_error() == 5 else None
        try:
            return pid if api.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 258 else None
        finally:
            api.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    return pid


@contextlib.contextmanager
def mutex(bash):
    # Kernel guard serializes stale-owner cleanup, even across different shells.
    # The guard file persists, but its kernel lock dies with its owner.
    with (RUN / "git-sync.guard").open("a+b") as guard:
        try:
            if WINDOWS:
                import msvcrt

                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy from exc
        owner = LOCK_DIR / "pid"
        if live(LOCK) or live(owner):
            raise Busy
        LOCK.unlink(missing_ok=True)
        if LOCK_DIR.exists():
            owner.unlink(missing_ok=True)
            LOCK_DIR.rmdir()
        if bash:
            LOCK_DIR.mkdir()
        marker = owner if bash else LOCK
        try:
            with marker.open("x", encoding="ascii") as stream:
                stream.write(str(os.getpid()))
            if PID.exists() and not live(PID):
                PID.unlink(missing_ok=True)
            yield
        finally:
            marker.unlink(missing_ok=True)
            if bash:
                LOCK_DIR.rmdir()


def invoke(*args, timeout=45):
    return subprocess.run(["git", "-c", "merge.autoStash=false", *args], cwd=ROOT, env=GIT_ENV,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


def decode(data):
    return data.decode("utf-8", errors="surrogateescape")


def git(*args, optional=False):
    result = invoke(*args)
    if result.returncode:
        if optional:
            return ""
        raise Blocked(f"git {args[0]} failed. Check this checkout manually.")
    return decode(result.stdout).rstrip("\n")


def branch():
    return git("symbolic-ref", "--quiet", "--short", "HEAD", optional=True)


def upstream(name):
    if not name:
        return "", ""
    row = git("for-each-ref", "--format=%(upstream)%00%(upstream:remotename)", "refs/heads/" + name)
    ref, _, remote = row.partition("\0")
    return ref, remote


def primary(override, remotes):
    if override:
        value = override.removeprefix("refs/remotes/")
        choices = [r for r in remotes if value.startswith(r + "/")]
        if not choices or invoke("check-ref-format", "refs/remotes/" + value).returncode:
            raise Blocked("Specify a remote-tracking base such as origin/main.")
        return value, max(choices, key=len)
    remote = "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else ""
    if not remote:
        raise Blocked("Set --base-ref REMOTE/BRANCH for this checkout.")
    prefix = "refs/remotes/" + remote + "/"
    target = git("symbolic-ref", "-q", prefix + "HEAD", optional=True)
    if target.startswith(prefix):
        return target.removeprefix("refs/remotes/"), remote
    candidates = [b for b in ("main", "master") if not invoke("show-ref", "--verify", "--quiet", prefix + b).returncode]
    if len(candidates) != 1:
        raise Blocked("Primary branch is ambiguous. Set --base-ref REMOTE/BRANCH.")
    return remote + "/" + candidates[0], remote


def count(ref, head):
    if not ref:
        return None
    left, right = git("rev-list", "--left-right", "--count", head + "..." + ref).split()
    return {"ahead": int(left), "behind": int(right)}


def dirty():
    # With -z a rename has two paths but represents only one reported change.
    fields = iter(git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none").split("\0"))
    total = 0
    for field in fields:
        if field:
            total += 1
            if "R" in field[:2] or "C" in field[:2]:
                next(fields, None)
    return total


def operation():
    directory = Path(git("rev-parse", "--absolute-git-dir"))
    return next((op for op in ("MERGE_HEAD", "REBASE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD",
                               "REVERT_HEAD", "BISECT_LOG", "sequencer", "index.lock") if (directory / op).exists()), "")


def classify(paths):
    actions = set()
    py = r".\.venv\Scripts\python.exe" if WINDOWS else ".venv/bin/python"
    for path in paths:
        name = Path(path).name
        if path == ".env.example" or name == ".env.example":
            actions.add("Compare .env.example with .env manually. Keep local credentials.")
        elif path.startswith(("database/migrations/", "database/alembic.ini", "apps/api/dynamism/db/migrate")):
            command = r".\scripts\migrate.ps1" if WINDOWS else f"{py} -m alembic -c database/alembic.ini upgrade head"
            actions.add("Stop services, back up the configured database, review revisions and run " + command)
        elif name in ("package.json", "package-lock.json") and path.startswith("apps/web/"):
            actions.add("Web dependencies only. Run npm --prefix apps/web ci --no-audit --no-fund after reviewing the lock.")
        elif path.startswith("apps/api/requirements") or path == "pyproject.toml":
            req = path if name.startswith("requirements") else (
                "apps/api/requirements-windows.lock" if WINDOWS else "apps/api/requirements-dev.txt"
            )
            python = py.replace(".venv", ".venv-paddle") if "paddle" in name else py
            actions.add(f"Check Python dependencies and GPU variant. If applicable run {python} -m pip install -r {req}")
        elif path.startswith(("models/", "scripts/fetch_", "scripts/restore_models", "scripts/check_media", "tools/")):
            actions.add("Verify the model or media manifest against the existing cache before restoring missing assets.")
        elif path.startswith("apps/web/"):
            actions.add("Web dev uses Fast Refresh. For the managed production server rebuild and restart the web app.")
        elif path.startswith("services/model_gateway/"):
            actions.add("Restart the local model gateway when idle.")
        elif path.startswith(("apps/api/", "services/", "pipelines/", "agents/", "skills/", "catalog/", "scripts/paddle_")):
            if path.startswith("apps/api/"):
                actions.add("API reloads with uvicorn --reload. Otherwise restart the API after active requests finish.")
            if any(key in path for key in ("worker", "pipeline", "services/", "agents/", "skills/", "catalog/", "paddle_")):
                actions.add("Drain jobs and restart the affected worker or OCR pipeline.")
        elif path in ("scripts/git_sync.py", "scripts/update.sh", "scripts/update.ps1"):
            actions.add("Review the updated sync scripts and restart this watcher.")
    return sorted(actions)


def preflight(candidate, base, state):
    result = invoke("merge-tree", "--write-tree", "--name-only", "-z", candidate, base)
    if not result.returncode:
        return
    if result.returncode == 1:
        # Tree object, NUL-delimited conflicted paths, empty field, then diagnostics.
        files = decode(result.stdout).split("\0\0", 1)[0].split("\0")[1:]
        state["conflicts"] = [name for name in files if name]
        write(PAUSE, "conflict")
        raise Blocked("Conflict preflight stopped integration. Resolve manually and resume.")
    write(PAUSE, "preflight failed")
    raise Blocked("Conflict preflight unavailable. Verify Git and shared branch history.")


def require_clean(state, expected):
    if PAUSE.exists() or (STOP.exists() and live(PID)):
        raise Blocked("Sync paused or stopping.")
    if not state["branch"] or branch() != state["branch"] or git("rev-parse", "HEAD") != expected:
        raise Blocked("Detached or changed HEAD.")
    if op := operation():
        raise Blocked(f"Git operation in progress ({op}).")
    state["dirty_count"] = dirty()
    if state["dirty_count"]:
        raise Blocked("Commit your edits or leave the watcher paused.")


def protect_local(before, target):
    if before == target:
        return
    changed = git("diff", "--name-only", "--no-renames", "-z", before + ".." + target).split("\0")
    for item in changed:
        path = item.casefold()
        if path == ".env" or path.startswith((".run/", ".venv/", ".venv-paddle/", "data/", "apps/api/data/")) or (
            path.startswith(".env.") and path != ".env.example"
        ):
            raise Blocked("Incoming changes touch local settings or runtime files. Review the branch manually.")


def merge(ref, target, state, before, mode):
    require_clean(state, before)
    if git("rev-parse", "--verify", ref) != target:
        raise Blocked("Remote reference moved during preflight. Retry.")
    # Pin the tested object and disallow overwriting ignored local files.
    git("merge", mode, "--no-overwrite-ignore", "--no-autostash", target)
    return git("rev-parse", "HEAD")


def checks():
    """Manual, local diagnostics. No installs, DB writes or package downloads."""
    py = ROOT / (".venv/Scripts/python.exe" if WINDOWS else ".venv/bin/python")
    results = {}
    for label, command in {
        "pip": [py, "-m", "pip", "check"],
        "web": ["npm.cmd" if WINDOWS else "npm", "--offline", "--prefix", "apps/web", "ls", "--depth=0"],
        "migration_heads": [py, "-m", "alembic", "-c", "database/alembic.ini", "heads"],
    }.items():
        try:
            p = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
            results[label] = "ok" if not p.returncode else "review required"
            if label == "migration_heads" and not p.returncode:
                results[label] = decode(p.stdout).strip()
        except (OSError, subprocess.TimeoutExpired):
            results[label] = "unavailable"
    return results


def cycle(args, state):
    if PAUSE.exists():
        state.update(state="PAUSED", conflicts=previous().get("conflicts", []))
        return
    if args.offline or os.getenv("DYNAMISM_OFFLINE", "").lower() in ("1", "yes", "true", "on"):
        state.update(state="OFFLINE", detail="Offline mode enabled.")
        return
    name = state["branch"] = branch()
    own, remote = upstream(name)
    state["upstream"] = own.removeprefix("refs/remotes/") or None
    state["dirty_count"] = dirty()
    remotes = git("remote").splitlines()
    base, primary_remote = primary(args.base_ref, remotes)
    state["base_ref"] = base
    for item in sorted({primary_remote, remote} - {"", "."}):
        if item not in remotes or item.startswith("-"):
            raise Blocked("Unknown remote. Check upstream tracking.")
        specs = git("config", "--get-all", f"remote.{item}.fetch", optional=True).splitlines()
        if not specs or any(
            not spec.startswith("^") and not spec.partition(":")[2].startswith("refs/remotes/" + item + "/")
            for spec in specs
        ):
            raise Blocked("Fetch would write outside this remote's tracking refs. Review its refspec.")
        if PAUSE.exists():
            state["state"] = "PAUSED"
            return
        try:
            result = invoke("fetch", "--prune", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance",
                            "--no-write-fetch-head", "--", item)
            if result.returncode:
                state.update(state="OFFLINE", detail=f"Fetch failed for {item}. Check connectivity or credentials.")
                return
        except subprocess.TimeoutExpired:
            state.update(state="OFFLINE", detail=f"Fetch timed out for {item}.")
            return
    base = "refs/remotes/" + base
    head = git("rev-parse", "--verify", "HEAD")
    state["before"] = head
    state["after"] = head
    state["base_divergence"] = count(base, head)
    state["upstream_divergence"] = count(own, head)
    state["dirty_count"] = dirty()
    if args.check or (args.watch and not args.auto_integrate):
        state["state"] = "UPDATE" if any(d and d["behind"] for d in (
            state["base_divergence"], state["upstream_divergence"])) else "CURRENT"
        return
    require_clean(state, head)
    div = state["upstream_divergence"]
    if div and div["ahead"] and div["behind"]:
        raise Blocked("Own upstream diverged. Reconcile manually.")
    if not own and not (args.integrate_main or args.auto_integrate):
        raise Blocked("No upstream configured. Use --integrate-main or configure tracking manually.")
    candidate = git("rev-parse", "--verify", own) if div and div["behind"] else head
    target = git("rev-parse", "--verify", base)
    if candidate != head and invoke("merge-base", "--is-ancestor", head, candidate).returncode:
        raise Blocked("Upstream is no longer a fast-forward.")
    integrate = (args.integrate_main or args.auto_integrate) and count(target, candidate)["behind"]
    protect_local(head, candidate)
    if integrate:
        protect_local(candidate, target)
        # Test the proposed fast-forward tip first, before changing HEAD at all.
        preflight(candidate, target, state)
    after = head
    try:
        if candidate != head:
            after = merge(own, candidate, state, head, "--ff-only")
        if integrate:
            if after != candidate:
                raise Blocked("Upstream changed unexpectedly.")
            if candidate != head:
                preflight(after, target, state)
            after = merge(base, target, state, after, "--no-edit")
        if head != after:
            state["state"] = "APPLIED"
        elif state["base_divergence"]["behind"]:
            state["state"] = "UPDATE"
        else:
            state["state"] = "CURRENT"
    finally:
        if after != head:
            state["after"] = after
            files = git("diff", "--name-only", "--no-renames", "-z", head + ".." + after).split("\0")
            state["changed_files"] = [f for f in files if f]
            state["reload_actions"] = classify(state["changed_files"])
            state["dirty_count"] = dirty()
            state["base_divergence"] = count(base, after)
            state["upstream_divergence"] = count(own, after)


def previous():
    try:
        return json.loads(read(STATUS) or "{}")
    except ValueError:
        return {}


def save(state):
    old = previous()
    state["timestamp"] = stamp()
    if state.get("changed_files"):
        state["last_update"] = {k: state[k] for k in ("after", "timestamp", "reload_actions")}
    elif old.get("last_update"):
        state["last_update"] = old["last_update"]
    write(STATUS, json.dumps(state, indent=2))
    record = {k: state[k] for k in ("timestamp", "state", "branch", "base_ref", "detail", "conflicts", "reload_actions") if k in state}
    entry = json.dumps(record)
    if len(entry) > 1024 * 1024:
        entry = json.dumps({"state": state["state"], "timestamp": stamp(), "detail": "See full status JSON."})
    if LOG.exists() and LOG.stat().st_size + len(entry) + 2 > 1024 * 1024:
        LOG.replace(LOG.with_suffix(".log.1"))
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(entry + "\n")
    return state


def run(args):
    state = dict(branch=None, upstream=None, base_ref=args.base_ref, dirty_count=None, conflicts=[], reload_actions=[],
                 upstream_divergence=None, base_divergence=None, mode="fetch" if args.check or (
                     args.watch and not args.auto_integrate) else "integrate" if args.auto_integrate or args.integrate_main else "sync")
    try:
        cycle(args, state)
        if args.verify and state["state"] in ("CURRENT", "APPLIED", "UPDATE"):
            state["checks"] = checks()
    except Blocked as exc:
        state.update(state="BLOCKED", detail=str(exc))
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        state.update(state="BLOCKED", detail=type(exc).__name__)
    if state["state"] in ("OFFLINE", "PAUSED"):
        old = previous()
        for key in ("branch", "upstream", "base_ref", "dirty_count", "base_divergence", "upstream_divergence"):
            if state.get(key) is None:
                state[key] = old.get(key)
    if args.watch:
        state.update(watcher_pid=os.getpid(), interval_seconds=args.interval, running=True, paused=PAUSE.exists())
    return save(state)


def watcher(args):
    me = str(os.getpid())
    # The parent reserves the PID while it still owns the mutex.
    for _ in range(100):
        if read(PID) == me:
            break
        time.sleep(0.05)
    else:
        return 1
    try:
        while read(PID) == me and read(STOP) != me:
            try:
                with mutex(args.bash):
                    if read(STOP) != me and read(PID) == me:
                        run(args)
            except Busy:
                pass
            deadline = time.monotonic() + args.interval
            while time.monotonic() < deadline and read(STOP) != me:
                time.sleep(0.3)
    finally:
        if read(PID) == me:
            PID.unlink(missing_ok=True)
        if read(STOP) == me:
            STOP.unlink(missing_ok=True)
    return 0


def start(args):
    if live(PID):
        raise Blocked("A watcher is already running in this checkout.")
    STOP.unlink(missing_ok=True)
    opts = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {
        "start_new_session": True}
    # Avoid a Windows venv redirector PID. This script only uses the standard library.
    proc = subprocess.Popen([sys._base_executable, "-I", str(Path(__file__).resolve()), *sys.argv[1:], "--child"],
                            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **opts)
    write(PID, str(proc.pid))
    return {"state": "STARTING", "watcher_pid": proc.pid, "interval_seconds": args.interval,
            "auto_integrate": args.auto_integrate, "paused": PAUSE.exists()}


def control(args):
    if args.pause:
        write(PAUSE, "manual")
    if args.resume:
        PAUSE.unlink(missing_ok=True)
    if args.stop and (pid := live(PID)):
        write(STOP, str(pid))
        for _ in range(100):
            if live(PID) != pid:
                break
            time.sleep(0.1)
    pid = live(PID)
    state = previous()
    state.update(watcher_pid=pid, paused=PAUSE.exists(), running=bool(pid))
    if args.stop:
        state["state"] = "STOPPING" if pid else "STOPPED"
    elif args.pause or PAUSE.exists():
        state["state"] = "PAUSED"
    elif args.resume:
        state["state"] = "RESUMED"
    else:
        state.setdefault("state", "IDLE")
    if not pid or args.pause or args.resume or args.stop:
        with contextlib.suppress(Busy), mutex(args.bash):
            # Do not overwrite a completed update with an old status snapshot.
            if args.pause or args.resume or args.stop:
                state = save(dict(previous(), state=state["state"], paused=PAUSE.exists(),
                                  watcher_pid=live(PID), running=bool(live(PID))))
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for name in ("sync", "check", "integrate-main", "watch", "pause", "resume", "status", "stop"):
        modes.add_argument("--" + name, action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--base-ref")
    for name in ("auto-integrate", "verify", "offline", "child", "bash"):
        parser.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    if args.interval < 5 or args.interval > 2147483647:
        parser.error("Use an interval of at least 5 seconds.")
    if (args.auto_integrate or args.child) and not args.watch:
        parser.error("--auto-integrate requires --watch")
    if args.verify and args.watch:
        parser.error("--verify is manual only")
    if Path(git("rev-parse", "--show-toplevel")).resolve() != ROOT:
        raise Blocked("Sync must run from its own checkout.")
    if RUN.is_symlink() or RUN.resolve() != ROOT / ".run":
        raise Blocked("Use a checkout-local .run directory.")
    RUN.mkdir(exist_ok=True)
    if args.child:
        return watcher(args)
    if args.pause or args.resume or args.status or args.stop:
        state = control(args)
    else:
        with mutex(args.bash):
            state = start(args) if args.watch else run(args)
    print(json.dumps(state, indent=2))
    return int(state.get("state") == "BLOCKED" and not args.status)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Busy:
        print('{"state":"BUSY"}')
        sys.exit(2)
    except (Blocked, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"state": "BLOCKED", "detail": str(error) if isinstance(error, Blocked) else type(error).__name__}))
        sys.exit(1)
