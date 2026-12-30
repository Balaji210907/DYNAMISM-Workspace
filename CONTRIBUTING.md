# Contributing to DYNAMISM

Accept the invitation while signed in to your own GitHub account. Use the same account for Git Credential Manager. Never use another contributor’s password or token. Changes enter main through a reviewed pull request, including changes by the owner.

```powershell
git clone https://github.com/Balaji210907/DYNAMISM-Workspace.git
cd DYNAMISM-Workspace
git config --local user.name "Your name"
git config --local user.email "Your verified GitHub or GitHub no-reply address"
git fetch origin
```

Choose only your own row. The owner maintains main and uses a short-lived topic branch for new work.

| Contributor | GitHub | Switch after cloning | Publish genuine changes |
|---|---|---|---|
| Balaji N | Balaji210907 | `git switch -c fix/describe-change origin/main` | `git push -u origin HEAD` |
| Bhuvanesh S | Bhuvanesh-2007 | `git switch contrib/bhuvanesh-s` | `git push origin contrib/bhuvanesh-s` |
| Buvanesh R | Buvan-43 | `git switch contrib/buvanesh-r` | `git push origin contrib/buvanesh-r` |
| Aditya S | adityaselvaraj2-ui | `git switch contrib/aditya-s` | `git push origin contrib/aditya-s` |
| Aswin Venkat R | aswi439 | `git switch contrib/aswin-venkat-r` | `git push origin contrib/aswin-venkat-r` |

1. Start with a clean working tree. Follow the [safe sync workflow](docs/BRANCH_COLLABORATION.md) for conflict preflight and an optional watcher. For a manual merge with the watcher paused, run `git fetch origin` then `git merge origin/main`. Resolve conflicts with the affected author. Keep all existing attribution.
2. Follow [Windows setup](docs/DEVELOPMENT_SETUP.md). Implement a focused change and add a regression test. Use synthetic sources. Keep credentials, raw uploads, databases, archives, logs, environments, weights and generated artifacts out of Git.
3. Run `powershell -NoProfile -File .\scripts\test.ps1` with services stopped. Verify affected workflows against real models and reopen exports. Record skips, failures, hardware and reproduction steps. CI covers a smaller set.
4. Inspect `git status --short` and `git diff`. Stage individual files with `git add -- path/to/changed-file`. Review `git diff --cached --stat`, `git diff --cached --check` and `git diff --cached` for sensitive material. Commit only work you performed with `git commit -m "Describe the implemented contribution"`. Use the push command above.
5. Open a [pull request](https://github.com/Balaji210907/DYNAMISM-Workspace/compare) into main. Explain the change, risks, test evidence and any data migration or rollback. Address feedback in new commits, push again, resolve conversations and request another review.
6. The maintainer verifies one independent approval, green **Windows checks**, applicable real-device checks and resolved conversations before merging. Retain assigned branches. Never force-push or delete main. Apply these rules manually if GitHub cannot enforce protection. Do not fabricate commits or contribution statistics.

## Suggested review areas

These are open tasks. Each contributor chooses and authors their own work.

| Branch | Reproducible task |
|---|---|
| contrib/bhuvanesh-s | Verify Ubuntu setup, worker recovery and database migrations on disposable data |
| contrib/buvanesh-r | Recheck scan retrieval, citations, unsupported figures and evidence permissions |
| contrib/aditya-s | Inspect responsive layouts, multilingual fonts and PDF or slide overflow |
| contrib/aswin-venkat-r | Verify Apple Silicon startup, installed weights, speech and offline operation |
