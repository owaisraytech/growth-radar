# Growth Radar container (Azure Container Apps or any Docker host).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY app ./app
COPY config ./config
COPY .streamlit ./.streamlit
COPY data/raw ./data/raw
COPY docker/entrypoint.sh ./docker/entrypoint.sh
RUN uv sync --frozen --no-dev && chmod +x docker/entrypoint.sh

# Run as a non-root user.
RUN useradd --create-home radar && chown -R radar /app
USER radar

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"

# Generates the data if none was copied in, loads it, then serves the app.
CMD ["/app/docker/entrypoint.sh"]
