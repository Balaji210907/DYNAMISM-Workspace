# Windows troubleshooting

Use `powershell -NoProfile -File .\scripts\doctor.ps1` from the checkout root after setup. Check the first failing command and the relevant .run log. Redact personal paths, tokens and source material before sharing diagnostic output. Never commit .env or logs.

| Symptom | Recovery |
|---|---|
| Missing python, node, npm, git or ollama | Use `Get-Command python,node,npm.cmd,git,ollama`. Confirm 64-bit Python 3.12, a current supported Node release and the same PATH in a fresh terminal. |
| PowerShell refuses to run a script | Check `Get-ExecutionPolicy -List`. Review the downloaded script. If local policy permits, unblock just the reviewed file or obtain an approved signed copy. Follow managed policy. |
| Dependency installation failed | Verify disk space, HTTPS access and the certificate chain. Check `.venv\Scripts\python.exe -m pip check` and the equivalent command in .venv-paddle. Keep the two environments separate. Stop services and rerun setup after resolving the first error. |
| Missing compiler or long-path error | Confirm the pinned x64 wheels are available for CPython 3.12. Use a shorter checkout path. Retain the lockfiles. |
| Address in use | Inspect `Get-NetTCPConnection -State Listen -LocalPort 3000,8000,8100,11434`. Use [alternate ports](DEVELOPMENT_SETUP.md) if another instance owns a port. Never kill all Node or Python processes. |
| Duplicate or stale service state | Run status then stop from the same checkout. If identity verification fails, inspect .run/services.json and the listener owners. Preserve the state file until you confirm the previous instance has exited. |
| Web opens but API calls fail | Verify the Web origin matches the exact loopback address, API port and browser URL. Rebuild after changing the API address. Inspect .run/api.log and .run/web.log. |
| 401, 403 or stale cookies | Sign in with the matching account and the actual database password. First-use values in .env do not reset existing accounts. For concurrent checkouts use distinct browser profiles because localhost cookies can span ports. |
| Ollama is unreachable | Start the local Ollama app and run `ollama list`. The router uses a single server at 127.0.0.1 port 11434. Compare exact tags and digests with [the manifest](../models/install.json). |
| Weight download fails or hash differs | Verify space on both the checkout and Ollama volumes. Check the publisher revision. Preserve any mismatched file separately after review. Import an approved snapshot or retry setup. Do not bypass the digest check. |
| OCR, speech or video unavailable | Check `.venv-paddle\Scripts\python.exe scripts\paddle_ocr_worker.py --health`, the models/paddleocr/official_models directory, the TTS entries and ffmpeg plus ffprobe. Use a legible synthetic scan for the functional test. |
| GPU not usable or allocation fails | Confirm the driver with `nvidia-smi`. Stop this checkout before switching Torch builds. Use `setup.ps1 -CpuOnly` when CUDA is unavailable. Run one heavy job at a time. CPU vision processing may exceed the configured budget. Inspect actual observations for omissions. |
| Database busy or migration error | Stop the matching checkout, back up all data and check directory permissions, space and SQLite integrity. Do not reset an existing database. Test migrations on a backup first. |
| Strict review blocks downloads | Inspect evidence, findings, actor privileges and the exact version approved. Address warnings and request review again. Do not bypass the release policy. |
| Large tests are slow or skipped | Check installed model files and system speech voices, run tests with the app stopped and inspect the reported skip reasons. CI and unit fixtures do not measure local model quality. |

### Windows OCR and Unicode folders

If the gateway returns 502 during the synthetic OCR check, run the isolated worker
with `./.venv-paddle/Scripts/python.exe scripts/paddle_ocr_worker.py --health`.
The Windows native reader uses a verified short alias for Unicode model paths.
If the volume has no usable alias, use an ASCII path for the checkout and model
cache. Reuse verified weights with `DYNAMISM_MODEL_IMPORT`. Leave Windows
filesystem settings unchanged.

### Kokoro v1_0 speech snapshots

The upstream v1_0 archive changed its English speech model file and Chinese lexicon under the same filename. The installer checks the current archive digest and every extracted file. An already installed or imported previous set is accepted only when the paired files belong to the same verified snapshot. Do not mix files. If setup reports a mismatch, preserve the entire existing Kokoro directory separately and retry with an empty destination or a complete verified import.
