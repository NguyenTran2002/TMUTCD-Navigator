# TMUTCD Navigator

Ask a question about the **Texas Manual on Uniform Traffic Control Devices (TMUTCD)** and get an
answer in which every claim is cited to the manual: the section, the paragraph and the page, so you
can check it yourself.

The answers are grounded in one pinned edition: **TMUTCD Revision 1 (2026-10-12)**, published by
the Texas Department of Transportation (TxDOT).

> **Status:** early development. The containers, the API and the web UI run end to end; question
> answering is being designed. See [ARCHITECTURE.md](ARCHITECTURE.md) for decisions so far.
>
> TMUTCD Navigator is an independent project, not affiliated with or endorsed by TxDOT. It is a
> research aid, not legal or engineering advice: the manual itself is the authority.

## Run it

You need [Docker](https://docs.docker.com/get-docker/) (Compose v2).

```bash
docker compose up --build
```

Then open http://localhost:8088. `Ctrl-C` stops it.

## Develop

You also need [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, and `make`.

```bash
make venv          # Python environment from uv.lock
make fetch-manual  # the pinned manual PDF to data/manual/, hash checked
make check         # lint and every test (what CI runs)
make help          # every command
```

[docs/development.md](docs/development.md) has the details: running the API and the UI with live
reload, tests, and how the pieces fit together.

## Repository layout

| Path | What it holds |
| --- | --- |
| `src/tmutcd_navigator/` | The Python package: the API (`api/`) |
| `web/` | The web UI (React, TypeScript, Vite) |
| `tools/` | Command-line tools, e.g. `fetch_manual.py` |
| `tests/` | Python tests (offline) |
| `docker/`, `docker-compose.yml` | The two container images and how they run together |
| `docs/` | Documentation |
| `data/` | Local data such as the manual PDF (git-ignored) |

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): how it works and every design decision
- [docs/development.md](docs/development.md): setting up, running and testing
- [docs/manual.md](docs/manual.md): the source manual, its edition, and how it is fetched and
  verified

## License

Copyright (c) 2026 Nguyen Tran. All rights reserved. The source is public to read; no license is
granted to use it. See [LICENSE](LICENSE).
