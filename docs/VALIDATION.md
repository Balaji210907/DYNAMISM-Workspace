# Validation and acceptance procedure

This document separates application results from release criteria. A model may refuse a request or fail evidence validation even when the runtime is healthy. Keep both the failure and the retest in a release report.

## Reference environment

Windows 11 Home build 26300, 25,459,679,232 bytes of physical memory, NVIDIA RTX 5060 Laptop GPU (8,151 MiB reported), Python 3.12.10, Node 24.20.0 and npm 11.19.0. The CPU Torch install in a new local clone occupied 12.22 GB after building and running a synthetic workflow. That includes 8.61 GB of non-Ollama models, 1.48 GB of API packages, 1.10 GB of Paddle packages, 478 MB of frontend dependencies, 289 MB of Next build data and 221 MB of media tools. Add 2.77 GB for the two Ollama manifests and layers. The original CUDA Python environment measured 5.31 GB. Allow additional working space for compressed downloads, build caches, SQLite and outputs. The measurements are decimal and are not a minimum specification.

## Original packaging checks

| Area | Original archive | Local packaged clone |
|---|---|---|
| Frontend | Next production build, typecheck, 47 component tests passed | Production build, typecheck and 47 component tests passed |
| Authentication and storage | Isolated SQLite seeded, authenticated synthetic admin | New .env, SQLite and admin session. Anonymous project access denied |
| Scanned upload | PaddleOCR read the year and seven text blocks | Same year, seven blocks, eleven total observations |
| Evidence and report | Eleven evidence items. Technical report generated with duplicate warning | Eleven items. Report passed structural, numeric and linkage checks |
| Review and download | Synthetic approval, ZIP, PDF and DOCX downloaded | Same workflow completed. Reopened PDF and DOCX contained North 120 and South 80 |
| Orchestration | Five of five agent tasks succeeded | Five of five agent tasks succeeded |
| Local AI | Existing Qwen and Nomic tags used | Same digests, real chat, 768-dimensional embedding and BGE reranking |
| Retrieval | Code indexes extracted segments | Text input produced a cited hybrid result with reranking. A scan with OCR observations alone produced zero searchable chunks |
| Media | Source includes English, Hindi and Tamil voices | All three synthesized WAV data. Local diarization and Whisper recovered the English test phrase |
| Rendering | Stale test assumptions about formats and counts | Nine renderer tests passed with FFmpeg and actual weights, including validation across all selectable definitions |
| Five outputs | Template isolation fixtures included | Two runs blocked a report for an invalid reference or schema and completed four siblings. A detailed request produced all five, with a PDF held for security review. Unapproved export returned 409. A six-slide deck retained evidence and regional figures. Shape bounds fit the slide. Faithfulness flags still required review |

Live approval requests above simulate reviewer actions on synthetic data. They do not represent a person's approval of the generated content. Render checks do not substitute for visual review on the target machine. This machine also ran other workloads during timing tests. A CPU vision run was interrupted under memory pressure. No independent Windows host was available.

## Original regression findings

A PDF renderer writes compact creation and modification dates. Some timestamps passed the card checksum. Inspection now recognizes complete, valid PDF dates only in those two fields and preserves the date prefix so adjacent metadata cannot form a phone number. Other fields and malformed dates remain subject to the original checks. Existing blocked versions stay blocked.

Two setup runs kept the same configuration and four downloaded files matched byte for byte. Editing one brief required new approval. Regeneration preserved the sibling summary and version identifier. These checks used an isolated clone on the reference machine with verified imports. A complete cold download and a physically disconnected host remain separate checks.

## Local follow-up on 29 December 2026

The original results above are historical. The subsequent Windows run passed 638 backend tests without a skip, reached 83% coverage and passed all 47 web tests, the typecheck and production build. New tests and targeted follow-ups brought the combined set to 671 distinct passing backend cases. The initial full run and subsequent targeted reports together cover the final test inventory.

- A previously unsearchable scan returned a page-specific hybrid match with a reranker score of 0.9915. The same test exercised OCR, chat, embeddings, local speech synthesis and transcription, application restart, and approval-gated downloads.
- A short single-page English scan can recover from an invalid technical report, brief, research summary or briefing by having the local model select permitted line references. The application quotes the selected lines verbatim and records EXTRACTIVE_SCAN_RECOVERY. Reviewers must check OCR and gaps against the original. This path excludes mixed-page evidence and sources with injection warnings.
- The report, executive brief, research summary and corrected briefing retained all six test facts with six supported claims apiece. The briefing displayed explicit gaps in three sections. The mind map remained partially supported. Confirm interpretations manually before publishing.
- The designed summary renderer now waits for a complete PDF and includes the complete section body. Six PDF variants and eight infographic examples were inspected. Local browser processes can generate their own HTTPS traffic. The [browser-free PDF option](DEVELOPMENT_SETUP.md#browser-free-pdf-export) retained all six facts in the summary. Connection sampling in the browser-free run observed only loopback. The host network adapter remained enabled.
- The [branch collaboration workflow](BRANCH_COLLABORATION.md) passed 18 cases in disposable Git repositories on PowerShell and Git Bash. Native Linux and macOS runs and an independent Windows machine remain outside the scope of the laptop checks.

## Repeat on an independent Windows machine

1. Use a clean Windows 11 profile or VM with the prerequisites from [installation](DEVELOPMENT_SETUP.md). Record CPU, RAM, GPU, free disk, exact Git commit and runtime versions. Do not copy the source machine’s environments, data, credentials or .env.
2. Clone main into a path containing spaces. Confirm `git status --short` is empty and no models or environments are present except the three tracked model configuration files. Use a clean Ollama store on the new machine. Run the setup command in [README](../README.md). Verify the reported model identities and digest checks. Record download sizes and elapsed time.
3. Run status and doctor. Sign in, create a synthetic project, add text and a scanned report, and open the nine workspace links. Check language switching, the assistant panel and the full assistant. Index text, query a known fact and inspect the source locator. Compare OCR observations with the scan.
4. In this disposable test checkout only, run `.\.venv\Scripts\python.exe scripts\operate.py verify`. This creates a synthetic project, sends a scanned PDF through the API, exercises real models, simulates approval and exports, and records the result under .run. It requires the unchanged initial admin password. Inspect the report for citations and actual evidence. Run `.\.venv\Scripts\python.exe scripts\check_media.py` with PYTHONPATH set to `apps/api;.` for the speech probe.
5. Request a technical report, executive brief, research summary, presentation and mind map together. Record each status. Inspect unsupported claims and resolve flags. Confirm author access cannot approve, the reviewer can approve a valid version and the export gate rejects unapproved or stale versions. Edit and regenerate one output, check its siblings are unchanged and inspect the audit trail. Open downloads in a PDF viewer, Word and PowerPoint. Verify all pages, wrapping, clipping, figures, citations, and each output language.
6. Wait until the queue is idle. Stop, start, confirm the same project and artifact hashes, then stop again. Run setup twice with a stop between runs. Check the .env hash, SQLite project IDs and model timestamps. Test failure recovery on a disposable checkout with an occupied port and a missing dependency. Correct the cause and rerun. The failure exit must be nonzero.
7. Disconnect external networking while leaving loopback available. Start the already installed Ollama service and app. Repeat local chat, scan, speech, embedding and transformation. Record which actions required the network. Reconnect before updating dependencies.
8. Stop the app and run [the full test script](../scripts/test.ps1). Record every failure and skip, including missing speech voices. Compare with [CI](../.github/workflows/verify.yml) and attach only sanitized evidence to the pull request.


## Native model acceptance

The [standard CI matrix](../.github/workflows/verify.yml) installs pinned software and runs isolated tests without downloading production weights. Ubuntu 24.04 x64, macOS 15 ARM64 and Windows Server exercise the API. The Intel Mac job covers portable tooling and web only.

The separate [native acceptance workflow](../.github/workflows/native-acceptance.yml) uses fresh GitHub-hosted Ubuntu and Apple Silicon runners. It is restricted to owner invocation using Run workflow after merge or an explicit `[native-acceptance]` commit marker on the release branch. Reserve it for release gates. On a Mac-specific retry, include `[macos-only]` alongside the marker to avoid reprovisioning a successful Ubuntu runner. Each runner requires a fresh download of the model set, runtime and dependencies. No model cache is published. Check actual disk and memory in the run before retrying a failed provision.

The job verifies Ollama against pinned release hashes, restores manifest assets, stops the online model service and starts a new process tree under OS network isolation. Linux uses a private loopback-only network namespace. macOS uses a process sandbox. A rejected off-host connection is required before running the standard installer from local files. Success requires synthetic Hindi, Tamil and English speech, speaker detection, transcription, chat, embeddings, reranking, OCR, API access checks, migrations, worker and web readiness, restart and database integrity. A partial media-only result remains a failed gate. A model digest alone does not prove inference. Check the actual job logs for the target revision. Full human review and device-specific tests remain separate.

The Windows reference scan now produces a hybrid search result with a source locator. The technical report, research summary and briefing recovered all six tested source facts using the extractive fallback. Three briefing sections explicitly identify gaps. These results supersede the historical scan observations above. Check both shape bounds and rendered text when reviewing PPTX files.
