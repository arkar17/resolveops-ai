FROM ghcr.io/astral-sh/uv:0.13.6 AS uv

FROM python:3.14.11-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Downloads the pinned embedding model and checks its hashes. Containers never download it.
FROM python:3.14.11-slim-trixie AS model
WORKDIR /fetch
COPY src/resolveops_api/fetch_model.py src/resolveops_api/embedding_model.json ./
RUN python fetch_model.py /model

FROM python:3.14.11-slim-trixie
RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY --from=model /model /model
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 RESOLVEOPS_MODEL_DIR=/model HF_HUB_OFFLINE=1 ORT_DISABLE_TELEMETRY=1
USER app
EXPOSE 8000
# The web server reuses idle connections without a time limit, while Uvicorn closes them after
# 5 seconds. A request sent at that moment was lost, so no connection is reused.
CMD ["uvicorn", "resolveops_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--header", "Connection:close"]
