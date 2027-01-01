# DYNAMISM Workspace

DYNAMISM turns local documents, text, URLs, images and recordings into evidence-linked deliverables. A reviewer can examine the claims behind a report, request changes and approve a specific version for export. Example uses include summarizing cybersecurity incident reports, comparing fintech operating metrics and preparing enterprise review decks. People remain responsible for verifying generated material.

Teams often have to recheck claims across scans, recordings and draft reports before sharing them. DYNAMISM keeps the sources, extracted evidence, model output, review decisions and export history in one local workspace.

[Installation and prerequisites](docs/DEVELOPMENT_SETUP.md) · [Model manifest](models/install.json) · [Configuration](.env.example) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Validation](docs/VALIDATION.md) · [Branch sync](docs/BRANCH_COLLABORATION.md)

## Choose a platform

| Target | Readiness | Installer |
|---|---|---|
| Windows 11 x64 | Native reference platform with local inference | [PowerShell](scripts/setup.ps1) |
| Ubuntu LTS x64 | Software checks passed on 24.04. 22.04 and 26.04 targeted. See native acceptance below | [Bash](scripts/setup.sh) |
| macOS 15+ Apple Silicon | ARM64 software checks passed on macOS 15. See native acceptance below | [Bash](scripts/setup.sh) |
| macOS Intel | Full stack blocked by missing pinned wheels for Torch, PaddlePaddle, ONNX Runtime and cryptography | Web and portable tooling checks only |

The [native acceptance procedure](docs/VALIDATION.md#native-model-acceptance) covers separate real-model runs and how to check their results. CPU analysis of still images allows up to 600 seconds between the start of captioning and follow-up questions. See [vision settings](docs/ENVIRONMENT_VARIABLES.md) for overrides.

Use 64-bit Python 3.12 with pip and venv, Node.js 24 LTS with npm, and [Ollama](https://ollama.com/download). Install Git for cloning and branch sync. Start Ollama on loopback and check that `ollama list` works. If necessary run `ollama serve` in another terminal. For an archive download, unpack the repository into a writable folder and open a terminal there. Script links display source code. Run the commands locally.

### Get the code

```sh
git clone https://github.com/Balaji210907/DYNAMISM-Workspace.git
cd DYNAMISM-Workspace
```

### Windows 11

[Setup](scripts/setup.ps1) · [Start](scripts/start.ps1) · [Doctor](scripts/doctor.ps1) · [Stop](scripts/stop.ps1)

Install the [Windows prerequisites](docs/DEVELOPMENT_SETUP.md). Setup also starts the app. The separate start command can check a running installation or launch it on a later day.

```powershell
powershell -NoProfile -File .\scripts\setup.ps1
powershell -NoProfile -File .\scripts\start.ps1
```

### Ubuntu and macOS

Read the [native package checklist](docs/DEVELOPMENT_SETUP.md#ubuntu-and-macos) first. Ubuntu needs the OpenGL, OpenMP and GLib runtime libraries. Both platforms need FFmpeg with ffprobe. On Apple Silicon use a native ARM64 terminal and interpreter.

```bash
bash scripts/setup.sh
bash scripts/start.sh
```

Run `bash scripts/setup.sh --preflight` or `powershell -NoProfile -File .\scripts\setup.ps1 -Preflight` before provisioning. Setup verifies installed files, reuses matching weights and restores missing ones from their listed sources. The first run requires internet access unless dependencies and weights have been prepared locally.

Wait for the inference and access checks. Open [the local app](http://127.0.0.1:3000/login) or the URL printed for your configuration. The first installation generates separate passwords in the private root `.env` for `admin`, `author` and `reviewer`. Keep that file local. The initial passwords only seed new accounts. Existing accounts keep their current passwords.

Use **Projects** to create a project. In **Create**, add a non-sensitive source and request a technical report. Inspect the evidence, open the review queue and approve only a version you have checked. Verify the downloaded file against the source. Ask DYNAMISM is available through the assistant interface.

## How a request moves through the system

```mermaid
flowchart TD
  UI[Next.js 15 and React 19] --> API[FastAPI and session policy]
  API --> Store[SQLite via SQLAlchemy and Alembic + local blobs]
  API --> Jobs[Worker and orchestration]
  Jobs --> Input[Extraction, OCR, speech and vision]
  Input --> Evidence[Canonical Evidence State]
  Evidence --> Search[Hybrid retrieval and citations]
  Search --> Agents[Agents, skills and transformation plans]
  Agents --> Router[Model Gateway]
  Router --> Ollama[Qwen3 and Nomic on one Ollama server]
  Router --> Local[Local Transformers and isolated PaddleOCR]
  Agents --> Output[Renderers, validation and security inspection]
  Output --> Review[Version review, approval and audited export]
```

Retrieval combines lexical matching with available embeddings and reranking. The Canonical Evidence State records observations and claims with links to their sources. Validation checks structure, evidence references and numbers. Faithfulness evaluation and review flags help identify unsupported claims. These checks cannot guarantee that a generated statement is true.

The repository contains 172 catalogue definitions. Its registry marks 164 selectable and eight defined only. Registry labels describe capabilities, not individual quality certifications. Formats include PDF, DOCX, PPTX, spreadsheets, graphics, audio and video. Format conversion can run without text generation. There is no blockchain dependency. The [router configuration](models/registry.yaml), [catalogue](catalog/outputs), [tests](tests) and [migration results](docs/VALIDATION.md) describe the current scope. Earlier phase reports in this tree are historical records.

## Hardware and storage

The reference laptop runs Windows 11 build 26300, Python 3.12.10, Node 24.20.0, npm 11.19.0 and an RTX 5060 Laptop GPU with 8,151 MiB of VRAM and about 24 GB of RAM. Use at least comparable resources for the full workflow and allow additional RAM for CPU vision inference. A lower reliable hardware minimum has not been established. The default Python build runs on CPU. Ollama manages its own acceleration. See [GPU setup and resource limits](docs/DEVELOPMENT_SETUP.md).

The full model set occupies about 11.38 GB, including 2.77 GB in Ollama. Environments, tool binaries, frontend build, pip cache, temporary download space, uploads and outputs require additional disk space. Check [measured installation sizes](docs/VALIDATION.md) before starting. Large media and concurrent model jobs increase memory pressure.

## Daily operation

Run commands from the checkout root. Setup starts the application, so use start on subsequent sessions.

| Operation | Windows PowerShell | Ubuntu and macOS Bash |
|---|---|---|
| [Start](scripts/start.sh) | `.\scripts\start.ps1` | `bash scripts/start.sh` |
| Inspect | `.\scripts\status.ps1` | `bash scripts/status.sh` |
| [Check dependencies, hashes and SQLite](scripts/doctor.sh) | `.\scripts\doctor.ps1` | `bash scripts/doctor.sh` |
| [Stop after jobs finish](scripts/stop.sh) | `.\scripts\stop.ps1` | `bash scripts/stop.sh` |
| Run checks after stopping | `.\scripts\test.ps1` | `bash scripts/test.sh` |
| Apply migrations after backup | `.\scripts\migrate.ps1` | `bash scripts/migrate.sh` |

Default ports are 3000 for Next.js, 8000 for the API, 8100 for the model gateway and 11434 for Ollama. Keep each bound to 127.0.0.1. Do not share .env, data, uploads, logs or credentials. The generated credentials seed new databases only. Review changes before reusing data with a new revision.

For [browser-free PDF export](docs/DEVELOPMENT_SETUP.md#browser-free-pdf-export) use `DYNAMISM_LOCAL_PDF_ONLY=1`. It has a simpler Latin-1 layout. Designed and Indic PDFs use local Chromium or Edge, which may initiate background connections. Local inference uses installed weights. URL ingestion, upgrades and Git fetch need network access. The Git watcher has a separate offline option.

For team development, see [branch collaboration](docs/BRANCH_COLLABORATION.md). Run `.\scripts\update.ps1 -Check` or `bash scripts/update.sh --check` for a safe preview. Opt in to a local watcher with `-Watch -AutoIntegrate` or `--watch --auto-integrate`. Pause it before intensive edits or maintenance.

For a managed release update, stop the checkout, back up the configured data root, review changes, run `git pull --ff-only` on main and rerun setup. Keep the prior Git revision with its matching backup. Setup checks existing weights and restores missing entries. See [troubleshooting](docs/TROUBLESHOOTING.md) before replacing any damaged file.

## Development and limitations

Use your assigned `contrib/` branch and submit a pull request with tests and review evidence. [The team guide](CONTRIBUTING.md) lists all four assignments. [Platform checks](.github/workflows/verify.yml) exercise a subset without model downloads. Run the local acceptance procedure for model and export changes.

Keep this deployment on loopback. URL ingestion needs network access. Offline operation requires installed packages, models and local services. OCR, vision estimates, translations, audio timing and generated layouts need human inspection. A successful API response alone does not establish output quality. See [validation](docs/VALIDATION.md) for recorded results, open issues and independent-machine testing.
