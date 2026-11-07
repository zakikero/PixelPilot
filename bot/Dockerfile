# syntax=docker/dockerfile:1
# Override with a tested image digest when producing a release.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.10 /uv /bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev

FROM ${PYTHON_IMAGE} AS runtime
RUN apt-get update \
    && apt-get install --no-install-recommends -y ca-certificates libgomp1 libsndfile1 libespeak-ng1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home appuser \
    && install -d -o appuser -g appuser /home/appuser/.cache
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY *.py config.seawolf.yaml ./
# Ship the paired SeaWolf defaults, with one stable path for runtime bind mounts.
COPY config.seawolf.yaml ./config.yaml
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER appuser

# Catch missing runtime libraries/configuration without downloading inference models.
RUN python -c "from settings import load_config; load_config(); import voice_pipeline"

# Signaling/UI/health use TCP; WebRTC media uses negotiated UDP ports.
# Use host networking on Linux, or configure STUN/TURN. See docs/DOCKER.md.
EXPOSE 7860/tcp
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/status', timeout=4)"
# Explicit --config is required: bot.py otherwise selects config.seawolf.yaml.
ENTRYPOINT ["python", "bot.py", "--config", "/app/config.yaml"]
CMD ["--host", "0.0.0.0", "--port", "7860"]
