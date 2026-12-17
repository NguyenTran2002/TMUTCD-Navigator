# The API: FastAPI on uvicorn, one process, as a non-root user. Listens on $PORT (8080 by default,
# as Cloud Run expects; docker-compose.yml sets 8000).
#
# The build context is the repo root; only named paths are copied. Base images are pinned by exact
# tag and multi-platform digest, so amd64 and arm64 builds agree. To bump one:
#   docker buildx imagetools inspect <image>:<new tag>    (copy its Digest)

ARG PYTHON_IMAGE=python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

FROM ghcr.io/astral-sh/uv:0.11.29@sha256:eb2843a1e56fd9e30c7276ce1a52cba86e64c7b385f5e3279a0e08e02dd058fc AS uv

# Stage 1: the virtual environment, exactly as uv.lock pins it, without the dev and tools groups.
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
# Dependencies first, so a code change doesn't reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-default-groups --no-install-project
COPY src ./src
RUN uv sync --locked --no-default-groups --no-editable

# Stage 2: the runtime, on the same Python image (the venv points at its interpreter), without uv.
FROM ${PYTHON_IMAGE}
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent \
       --shell /usr/sbin/nologin app
WORKDIR /app
# Owned by root, so the API can read its code but never change it.
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PORT=8080
USER app
EXPOSE 8080
# exec: uvicorn is PID 1 and receives SIGTERM directly.
CMD ["sh", "-c", "exec uvicorn --factory tmutcd_navigator.api.app:create_app --host 0.0.0.0 --port \"$PORT\""]
