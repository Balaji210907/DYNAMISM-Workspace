# Native Windows installation

Use Windows 11 x64 and a writable local checkout. Spaces are supported. Use a short parent path to keep Python packages under Windows path limits. Check Git, 64-bit Python 3.12, Node 20 or newer (24 tested), npm and [Ollama](https://ollama.com/download/windows) with the commands below. Install missing prerequisites from their publishers. Start Ollama before setup.

```powershell
git --version
python --version
node --version
npm.cmd --version
ollama list
powershell -NoProfile -File .\scripts\setup.ps1
```

The Windows installer creates two isolated environments. [Application pins](../apps/api/requirements-windows.lock) cover the API, worker, test suite and multimedia packages. [Paddle pins](../apps/api/requirements-paddle.lock) keep the incompatible tokenizer version out of the API interpreter. The default Torch build is 2.16.0 CPU. On a compatible NVIDIA host, `powershell -NoProfile -File .\scripts\setup.ps1 -Cuda128` requests the original Torch 2.11.0+cu128 wheel from PyTorch and checks CUDA. This preference persists under .run. Use `-CpuOnly` to switch back. Ollama selects its own device. Do not load several large vision and language jobs concurrently.

The legacy rebuild switches `-SkipModels` and `-SkipOllama` prevent downloads for the corresponding runtimes. Their required weights must already be present and pass validation.

Setup restores the npm lock, builds Next.js, verifies the model files, starts the gateway, starts the API and waits for SQLite migrations, then starts the worker and web server. FFmpeg and ffprobe on PATH are reused. If missing, a SHA-256 checked [Windows essentials build](https://www.gyan.dev/ffmpeg/builds/) is extracted under .run/tools. This is a local dependency, excluded from the source tree. Ollama is externally managed and is never stopped by these scripts.

## Configuration

The installer reads [the template](../.env.example) only when .env is absent. Existing configuration is preserved. Exported variables take priority. The normal data location is the checkout's ignored data directory. It holds the SQLite database, local blob store, backups and staging files. No personal workspace or prior database is shipped. Logs and managed process records are under .run. Use a distinct data directory for each active instance. Avoid sharing an account or .env file.

Default loopback ports are 3000 for Next.js, 8000 for FastAPI, 8100 for the gateway and 11434 for the single Ollama server. For a second checkout, set the following before its first setup, or edit the matching values in its existing .env and rebuild. Use a fresh PowerShell window for other checkouts.

```powershell
$env:DYNAMISM_WEB_ORIGIN = 'http://127.0.0.1:13000'
$env:DYNAMISM_API_PORT = '18000'
$env:DYNAMISM_GATEWAY_PORT = '18100'
$env:DYNAMISM_GATEWAY_URL = 'http://127.0.0.1:18100'
powershell -NoProfile -File .\scripts\setup.ps1
```

The web API address is embedded during the build. API documentation is available at /api/docs on the API port. Session authentication is required. For an older .env with a new database, set unique DYNAMISM_ADMIN_DEFAULT_PASSWORD, DYNAMISM_AUTHOR_DEFAULT_PASSWORD and DYNAMISM_REVIEWER_DEFAULT_PASSWORD first.

## Model restoration and offline use

[install.json](../models/install.json) lists the full feature set, exact revisions, publisher, licensing, expected SHA-256 values, bytes and readiness checks. [registry.yaml](../models/registry.yaml) and [routing.yaml](../models/routing.yaml) retain the runtime identities, routing rules and resource estimates. The two Ollama entries serve chat and embeddings. Other entries run as local libraries or in the separate Paddle worker. The legacy Paddle router identifier contains v5. The OCR runtime uses v6 medium for ordinary text and the structure pipeline uses additional layout, table, formula and OCR weights.

* Online setup fetches missing files only. Hugging Face snapshots use pinned revisions. Moondream's empty package initializer is created locally. Sherpa release files are checked against the archived content before use. The two Ollama tags must resolve to the reviewed digests.
* To import previously approved weights, set `$env:DYNAMISM_MODEL_IMPORT` to an existing models directory containing the same subdirectories and filenames. Setup copies missing files after checking SHA-256. It never imports a virtual environment, database, .env or Git objects. Ollama still needs both exact tags locally or access to pull them. The optional `DYNAMISM_FFMPEG_ARCHIVE` points to the approved 9.1 essentials ZIP.
* Original model code and weights remain subject to their publishers' terms. Retain attribution for Indic Tiny TTS Hindi and Tamil weights under CC BY 4.0. Check publisher terms before sharing models or generated media. No model weights are distributed by this repository.
* Initial network use includes npm, pip, PyTorch when selected, the model publishers and FFmpeg if required. After installation disconnect external networking while retaining localhost, start the app and repeat the [acceptance procedure](VALIDATION.md). URL ingestion and updates still need their source networks. The scripts set Hugging Face offline mode on service startup.

## Maintenance

Wait for jobs to finish and stop the checkout before updating, rebuilding or running the tests. Copy the whole stopped data directory to protected storage, preserving SQLite sidecars and blobs together. Record the current commit. Apply pending migrations with [migrate.ps1](../scripts/migrate.ps1) or allow startup to apply them. Do not point a test checkout at a production database. On failure, retain the failed state and verify the backup in a separate directory before switching back to the prior commit.

For a dependency-only verification environment, use the exact package and test commands in the [CI workflow](../.github/workflows/verify.yml) inside a Python 3.12 virtual environment. This omits model installation and cannot certify full setup. Full local testing requires both environments, models, ffmpeg and ffprobe.

## Browser-free PDF export

For an installed stack with local weights, set the environment variable DYNAMISM_LOCAL_PDF_ONLY to 1 **in the shell before starting the API and worker**. Use `$env:DYNAMISM_LOCAL_PDF_ONLY='1'` in PowerShell or `export DYNAMISM_LOCAL_PDF_ONLY=1` in Bash. Restart existing services to apply a change.

This optional mode uses the built-in text PDF renderer without starting Edge or Chromium. It trades designed summary layouts for a simple local layout. If the text cannot be encoded in Latin-1, the renderer reports an error to protect the content. Use DOCX or HTML where available for multilingual work. Unset the variable and restart for the normal designed and Indic PDF layouts. Headless browsers may initiate background network traffic independently of the application.

This setting covers PDF rendering only. Pause Git synchronization or start the watcher with its own offline flag, avoid URL sources and prepare model weights before disconnecting external networking. Keep loopback available.
