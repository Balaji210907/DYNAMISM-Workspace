# DYNAMISM Workspace

DYNAMISM turns local documents, text, URLs, images and recordings into evidence-linked deliverables. A reviewer can examine the claims behind a report, request changes and approve a specific version for export. Example uses include summarizing cybersecurity incident reports, comparing fintech operating metrics and preparing enterprise review decks. People remain responsible for verifying generated material.

**Open SaaS Innovation** — This project demonstrates how an organization can run a shared document workflow on its own hardware and review AI-generated claims before release. The current distribution runs locally. Hosted infrastructure, billing and blockchain are outside this release.

[Installation](docs/DEVELOPMENT_SETUP.md) · [Setup script](scripts/setup.ps1) · [Start](scripts/start.ps1) · [Configuration](.env.example) · [Model setup](docs/DEVELOPMENT_SETUP.md#model-restoration-and-offline-use) · [Model manifest](models/install.json) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Contributing](CONTRIBUTING.md) · [Branch sync](docs/BRANCH_COLLABORATION.md)

## Start on Windows 11

Use a native x64 environment with Git, Python 3.12, Node.js and npm, Windows PowerShell and a running local Ollama server. Initial setup requires network access or a prepared cache. Opening a script on GitHub only displays the file. Run it locally in a cloned checkout.

```powershell
git clone https://github.com/Balaji210907/DYNAMISM-Workspace.git
cd DYNAMISM-Workspace
powershell -NoProfile -File .\scripts\setup.ps1
```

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

The archive contains 171 catalogue definitions. Its registry marks 163 selectable and eight defined only. Registry labels describe capabilities, not individual quality certifications. Formats include PDF, DOCX, PPTX, spreadsheets, graphics, audio and video. Format conversion can run without text generation. There is no blockchain dependency. The [router configuration](models/registry.yaml), [catalogue](catalog/outputs), [tests](tests) and [migration results](docs/VALIDATION.md) describe the current scope. Earlier phase reports in this tree are historical records.

## Hardware and storage

The reference laptop runs Windows 11 build 26300, Python 3.12.10, Node 24.20.0, npm 11.19.0 and an RTX 5060 Laptop GPU with 8,151 MiB of VRAM and about 24 GB of RAM. Use at least comparable resources for the full workflow and allow additional RAM for CPU vision inference. A lower reliable hardware minimum has not been established. The default Python build runs on CPU. Ollama manages its own acceleration. See [GPU setup and resource limits](docs/DEVELOPMENT_SETUP.md).

The full model set occupies about 11.38 GB, including 2.77 GB in Ollama. Environments, tool binaries, frontend build, pip cache, temporary download space, uploads and outputs require additional disk space. Check [measured installation sizes](docs/VALIDATION.md) before starting. Large media and concurrent model jobs increase memory pressure.

## Daily operation

Run commands from the checkout root. Setup starts the application, so use start on subsequent sessions.

| Task | Windows PowerShell |
|---|---|
| Start | `powershell -NoProfile -File .\scripts\start.ps1` |
| Inspect managed services | `powershell -NoProfile -File .\scripts\status.ps1` |
| Check dependencies, hashes and SQLite | `powershell -NoProfile -File .\scripts\doctor.ps1` |
| Stop after active jobs finish | `powershell -NoProfile -File .\scripts\stop.ps1` |
| Run checks with services stopped | `powershell -NoProfile -File .\scripts\test.ps1` |
| Apply pending migrations after backup | `powershell -NoProfile -File .\scripts\migrate.ps1` |

For team development, see [branch collaboration](docs/BRANCH_COLLABORATION.md). Run `.\scripts\update.ps1 -Check` or `bash scripts/update.sh --check` for a safe preview. Opt in to a local watcher with `-Watch -AutoIntegrate` or `--watch --auto-integrate`. Pause it before intensive edits or maintenance.

For a managed release update, stop the checkout, back up the configured data root, review changes, run `git pull --ff-only` on main and rerun setup. Keep the prior Git revision with its matching backup. Setup checks existing weights and restores missing entries. See [troubleshooting](docs/TROUBLESHOOTING.md) before replacing any damaged file.

## Development and limitations

Use your assigned `contrib/` branch and submit a pull request with tests and review evidence. [The team guide](CONTRIBUTING.md) lists all four assignments. [Windows checks](.github/workflows/verify.yml) exercise a subset without model downloads. Run the local acceptance procedure for model and export changes.

Keep this deployment on loopback. URL ingestion needs network access. Offline operation requires installed packages, models and local services. OCR, vision estimates, translations, audio timing and generated layouts need human inspection. A successful API response alone does not establish output quality. See [validation](docs/VALIDATION.md) for recorded results, open issues and independent-machine testing.
