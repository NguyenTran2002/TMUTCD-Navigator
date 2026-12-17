# Architecture

TMUTCD Navigator answers questions about the Texas Manual on Uniform Traffic Control Devices with
citations a reader can check. This document is the single source of truth for how it works and why;
every decision is logged in [Section 4](#4-decision-log).

## 1. Goals

- **Every claim is cited** to the pinned edition of the manual: section, paragraph and page.
- **No citation without support:** an answer the manual does not support says so instead of
  guessing.
- **One edition at a time:** the manual is pinned by its SHA-256, so a citation always refers to
  the same text.
- **Runs anywhere Docker runs:** `docker compose up --build` is the whole local setup.

## 2. System overview

```
 browser ──▶ web (nginx) ──/api──▶ api (FastAPI)
             serves the UI          answers questions
             :8088 locally          internal only
```

| Container | Image | What it does |
| --- | --- | --- |
| `web` | `docker/web.Dockerfile` | Serves the built React UI and proxies `/api/*` to the API, so the page and the API share one origin (no CORS) |
| `api` | `docker/api.Dockerfile` | The FastAPI app (`tmutcd_navigator.api.app:create_app`), run by uvicorn as a non-root user |

Both images are built from the repo root, copy only named paths, and pin their base images by tag
and digest. Each listens on `$PORT` (8080 by default), so the same images run on a container
platform such as Cloud Run.

### API

| Route | Answer |
| --- | --- |
| `GET /api/health` | `{"status": "ok", "version": "<package version>"}` |
| `GET /api/docs` | Interactive API documentation |

### The manual

The PDF is not stored in the repository. `tools/fetch_manual.py` downloads it from TxDOT, or copies
a local copy, and accepts it only if its SHA-256 matches the pin. See [docs/manual.md](docs/manual.md).

## 3. Question answering

To be designed: how the manual is parsed into sections and paragraphs, how passages are retrieved,
how answers are written, and how every citation is checked against the text before it is shown.

## 4. Decision log

Each decision has an ID. A changed decision gets a new entry that names the one it replaces.

| ID | Date | Decision | Why |
| --- | --- | --- | --- |
| D1 | 2026-12-16 | Pin one edition: TMUTCD Revision 1 (2026-10-12), SHA-256 `c76da49c…07c2fd6` | A citation must always point at the same text |
| D2 | 2026-12-16 | Don't commit the manual; fetch it and verify its hash (`make fetch-manual`) | The PDF is 49.8 MB; TxDOT is the authoritative source; the hash proves the edition |
| D3 | 2026-12-16 | Two containers: `web` (nginx + React build) and `api` (FastAPI) | The UI and the API build, scale and deploy independently; nginx gives them one origin |
| D4 | 2026-12-16 | Python 3.13 with uv; FastAPI on uvicorn; ruff; pytest | Exact, locked environments; a small, typed web framework |
| D5 | 2026-12-16 | Web UI in React with TypeScript, built by Vite, tested with Vitest | A typed UI with fast builds and tests in the same toolchain |
| D6 | 2026-12-16 | Tests never touch the network or paid services | CI and every machine run the whole suite offline, for free |
| D7 | 2026-12-16 | Base images pinned by exact tag and multi-platform digest | Every build, on amd64 or arm64, gets the same bytes |
| D8 | 2026-12-16 | All rights reserved | The source is public to read, not licensed for reuse |
