# Branch collaboration

Use one checkout per developer. The watcher polls Git directly. It stays in that folder on its current branch when the editor and app close. Start it once per checkout after sign-in or reboot. It never pushes commits, switches branches, installs software, runs migrations or restarts services. Polling is local and opt-in. A merge on GitHub cannot start a process on a teammate's laptop.

## Join the project

Use Git with `git merge-tree --write-tree --name-only -z` support (Git 2.38+), Python 3.12 and the [setup prerequisites](DEVELOPMENT_SETUP.md). Use a trusted remote and verify noninteractive Git access first. The team primary branch is `origin/main`.

For a **new checkout only**, choose your own feature name. The final command is an intentional first publication that sets the feature's own upstream.

```sh
git clone https://github.com/Balaji210907/DYNAMISM-Workspace.git
cd DYNAMISM-Workspace
git switch --no-track -c feature/my-change origin/main
git push -u origin HEAD
```

If you already have a checkout, stay on your current branch. Inspect `git status -sb`, `git remote -v` and `git branch -vv`. Use your assigned branch from [CONTRIBUTING](../CONTRIBUTING.md) or an existing topic branch. A local-only feature can integrate the base without an upstream. Set tracking yourself only if you want to publish it. A feature tracking main as its own upstream can diverge and block fast-forward updates.

**First rollout to older clones.** Once the owner merges the sync scripts into main, fetch once in your existing clean checkout. With the team remote, run each line separately. Stop on any error, conflict or unexpected path. Skip the upstream step if there is no upstream. Check the reviewed changes before executing newly received code.

```sh
git status --porcelain
git fetch --prune origin
git merge --ff-only '@{u}'
git merge-tree --write-tree --name-only HEAD origin/main
git merge --no-edit origin/main
```

Only run the last line if the preflight exits zero. If any work is in progress, finish it first. No new clone is required.

### Windows PowerShell

Run setup only on a new installation. The Windows setup already launches the managed gateway, API, worker and built web server. For everyday managed use, keep that stack and omit the last two lines. On later days start it with `.\scripts\start.ps1`.

```powershell
.\scripts\setup.ps1
.\scripts\update.ps1 -Watch -AutoIntegrate
.\scripts\update.ps1 -Status
.\scripts\stop.ps1
.\scripts\dev.ps1
```

The development launcher starts API, worker and Next dev on default ports. For real AI during development, run the gateway in a separate terminal with `$env:PYTHONPATH='apps\api'` and `.\.venv\Scripts\python.exe -m services.model_gateway.app`. Keep Ollama on loopback. Do not run managed and dev servers on the same ports.

### Bash

```bash
bash scripts/setup.sh
bash scripts/update.sh --watch --auto-integrate
bash scripts/update.sh --status
bash scripts/stop.sh
bash scripts/dev.sh
```

Setup starts the managed stack. Before switching to the development launcher run `bash scripts/stop.sh`. To use real local inference during development start the gateway in a separate terminal with `PYTHONPATH=apps/api .venv/bin/python -m services.model_gateway.app`. On Git Bash use `.venv/Scripts/python.exe`. See the [native setup guide](DEVELOPMENT_SETUP.md) for the current platform limits.

## Commands

Append these arguments to `.\scripts\update.ps1` or `bash scripts/update.sh`. You can also call either script by its absolute path from another working directory.

| Purpose | PowerShell | Bash |
|---|---|---|
| Fetch, compare both refs, leave HEAD and files alone | `-Check` | `--check` |
| Fetch and fast-forward only the current upstream (default) | `-Sync` | `--sync` |
| Include local dependency and migration diagnostics | `-Sync -Verify` | `--sync --verify` |
| Fast-forward the upstream and integrate the primary branch once | `-IntegrateMain` | `--integrate-main` |
| Watch in notification mode | `-Watch` | `--watch` |
| Opt in to automatic integration | `-Watch -AutoIntegrate` | `--watch --auto-integrate` |
| Override target and interval | `-Watch -AutoIntegrate -BaseRef upstream/trunk -IntervalSeconds 90` | `--watch --auto-integrate --base-ref upstream/trunk --interval 90` |
| Pause, resume, inspect or stop | `-Pause`, `-Resume`, `-Status`, `-Stop` | `--pause`, `--resume`, `--status`, `--stop` |
| Explicitly skip networking | `-Offline` | `--offline` |

The interval defaults to 60 seconds with a minimum of 5. Stop before starting with another mode or interval. Stop is cooperative. A running Git command can finish first. If the result is STOPPING, check status again. Pause before bulk edits, AI-assisted changes, branch maintenance, setup and test runs. Wait for the current operation to finish. Resume takes effect on the next poll. A pause persists across restarts.

`-Verify` / `--verify` runs pip check, offline npm ls and Alembic heads. It reports the available migration heads. Check the configured database revision separately before upgrading. Verification is manual only. The watcher fetches Git objects with pruning, skips tags and submodules and never downloads packages or model weights.

## Safety and recovery

- The base comes from the remote HEAD of origin or a single remote, then an unambiguous main or master. Specify an explicit remote/branch for a fork or unusual remote. The upstream comes from the current local branch. A fork can track `origin/feature` and use `upstream/main` as base. No tracking setting changes.
- Fetch-only leaves HEAD, index content and files unchanged. UPDATE means a remote has commits you lack. Divergence counts use the local branch on the left. Integration stops for a detached HEAD, active Git operation, dirty files including untracked work, an unsafe refspec or a diverged own upstream. Resolve the cause before the next poll.
- Own upstream updates are fast-forwards. Before applying anything the watcher preflights the proposed tip against the base with Git merge-tree. It pins the checked commits, rechecks HEAD and cleanliness, and uses an ordinary local merge if needed. Git can create a local merge commit. Configure your own Git name and email. Check your history before publishing. Local hooks and signing policies still apply.
- For a conflict, inspect `.run/git-sync.status.json` and the exact paths in `conflicts`. The initial preflight leaves the checkout alone and creates a pause flag. Coordinate with the author. While paused, use `git status` and `git log --oneline --left-right HEAD...origin/main`. When ready, integrate manually with `git merge --no-edit origin/main`, resolve affected files, stage only reviewed paths and run `git merge --continue` if Git requests it. Reconcile a diverged own upstream manually with its author. Run tests and resume. If another tool edits the checkout during a merge, inspect Git status before continuing.
- OFFLINE records a failed or timed-out fetch. The watcher retries at the next interval. Check credentials, connectivity or remote access if it persists. Set `DYNAMISM_OFFLINE=1` in the launching environment to skip network access entirely. Restart without the flag to reconnect, or use pause and resume on a running watcher.
- One watcher per working tree uses `.run/git-sync.pid`. An atomic lock file in PowerShell or lock directory in Bash and a cross-shell OS lock exclude concurrent updates. Dead owners are reaped. A BUSY result leaves the other run alone. No PID is force-killed. Status is replaced atomically. The timestamped log rotates at 1 MiB with one previous log. `last_update` retains reload advice through quiet cycles.

## Use the change report

| Changed paths | Action after review |
|---|---|
| apps/web | Next dev uses Fast Refresh. For the packaged build, stop the stack and run `.\scripts\start.ps1 --build`. |
| apps/api | Uvicorn auto-reloads only with `--reload`. The shipped launchers need a controlled API restart. |
| Worker, agents, pipelines, catalogue or model gateway | Let active jobs finish. Restart the affected development process, or use managed stop and start for the bundled stack. |
| Python or npm lockfiles | Use the listed command only for the changed environment. Preserve the selected CUDA or CPU Torch variant. For a web lock change, npm ci refreshes the web dependency tree. |
| database/migrations | Pause sync, stop services, back up the configured data root and review revisions. Run `.\scripts\migrate.ps1` on Windows or `.venv/bin/python -m alembic -c database/alembic.ini upgrade head` with the correct database URL on POSIX. Verify health before accepting traffic. |
| .env.example | Compare keys manually. Keep local secrets out of Git, logs and review comments. |
| models and media manifests | Check hashes and reuse existing assets. Restore only missing, authorized versions. |

Share approved model files outside Git, subject to their licences. Windows setup accepts `$env:DYNAMISM_MODEL_IMPORT='D:\ApprovedModels'` and verifies hashes before copying missing files. Retain the local Ollama cache. For incompatible dependencies use a separate worktree only when needed, for example `git worktree add -b feature/isolated ../dynamism-isolated origin/main`. Give it a separate virtual environment, data root, ports and watcher. Do not share a writable database or .env.

## Owner and reviewers

Keep main protected. Require a reviewed pull request, current Windows checks and resolved discussions. Publish a reviewed topic with `git push -u origin HEAD` and open a PR targeting main. Inspect the changes and run `.\scripts\test.ps1` on a stopped Windows checkout. Test the watcher in disposable repositories with `python -m pytest -q tests/integration/test_git_sync.py` using the project environment. Merge after checks and review. No push is performed by the watcher.

Use the [pull request checklist](../.github/pull_request_template.md). Announce the merged commit, affected environments, migration and backup steps, new configuration keys, model revisions and service restarts. Never include secrets or customer data. Developers can inspect `-Status` or `--status` after the next poll and review local merges before pushing their own branch.
