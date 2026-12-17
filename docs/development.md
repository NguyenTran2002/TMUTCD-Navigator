# Development

## Prerequisites

| Tool | Used for |
| --- | --- |
| [Docker](https://docs.docker.com/get-docker/) with Compose v2 | Running the whole app (`make up`) |
| [uv](https://docs.astral.sh/uv/) | The Python environment; it installs Python 3.13 itself if needed |
| Node.js 22 or newer, with npm | The web UI (the container builds with Node 26) |
| `make` | Every command below (`make help` lists them) |

## First run

```bash
make venv          # .venv with the exact packages in uv.lock
make fetch-manual  # the manual PDF to data/manual/ (see docs/manual.md)
make check         # lint, Python tests, web tests, web build
make up            # both containers: http://localhost:8088
```

## Running with live reload

In two terminals:

```bash
make api       # the API on http://127.0.0.1:8000, reloading on code changes
make web-dev   # the UI on http://localhost:5173, proxying /api to the API
```

`API_PORT=8010 make api` and `API_PORT=8010 make web-dev` move the API to another port. The API's
interactive docs are at `/api/docs`.

## Tests and lint

| Command | Runs |
| --- | --- |
| `make test` | Python tests (`tests/`), offline |
| `make web-test` | Web UI tests (`web/src/**/*.test.tsx`, Vitest with jsdom) |
| `make lint` | Ruff lint and format check |
| `make fmt` | Ruff autofix and format |
| `make check` | Everything CI runs |

Tests never make network or paid calls: HTTP is replaced with `httpx.MockTransport` in Python and a
stubbed `fetch` in the UI.

## Containers

`docker-compose.yml` runs two services:

- **`api`**: built from `docker/api.Dockerfile`. Reads `.env` if present (copy `.env.example`).
  Not published to the host; reachable only through `web`.
- **`web`**: built from `docker/web.Dockerfile`. Published on `127.0.0.1:8088`. nginx serves the
  UI and proxies `/api/` to `API_URL` (`http://api:8000`). It starts once the API's healthcheck
  passes.

| Command | Does |
| --- | --- |
| `make up` | `docker compose up --build` in the foreground |
| `make up-d` | The same, in the background, waiting until both are healthy |
| `make logs` | Follows both containers' logs |
| `make down` | Stops and removes the containers |

## Configuration

Settings come from environment variables. `.env.example` lists every one; copy it to `.env`
(git-ignored) and fill in what you need. Never commit `.env`.

## Dependencies

- Python: `uv add <package>` (or `uv add --dev <package>`) updates `pyproject.toml` and `uv.lock`.
- Web UI: `cd web && npm install <package>` updates `package.json` and `package-lock.json`.
- Base images: pinned by tag and digest in `docker/*.Dockerfile`; each file says how to bump them.
