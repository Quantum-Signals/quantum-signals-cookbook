FROM python:3.12-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# Copy the workspace (root + src/symbols + src/brokers/*) and install.
# The workspace members must be present before `uv sync` so it can resolve and
# build them, so we copy source before syncing (single layer).
COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
COPY main.py ./

RUN uv sync --frozen --no-dev

# Create logs directory
RUN mkdir -p logs

ENV PYTHONUNBUFFERED=1

# --no-sync: run what was installed above; a plain `uv run` would install the
# dev tools (pytest, ipykernel) from the network on every start.
ENTRYPOINT ["uv", "run", "--no-sync", "live-trader"]
