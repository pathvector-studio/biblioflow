# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
ARG INSTALL_DEV=false
COPY pyproject.toml uv.lock ./
RUN if [ "$INSTALL_DEV" = "true" ]; then \
      uv sync --frozen; \
    else \
      uv sync --frozen --no-dev; \
    fi

FROM python:3.12-slim AS runtime
ARG UID=1000
ARG GID=1000
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"
# Security updates of the base packages, so a fix does not wait for the next python image (image scan in CI).
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*
# Nothing at runtime installs packages (dependencies come from the uv .venv built above, which has no pip),
# so drop the base image's pip: it only adds attack surface and its own CVEs to the image scan.
RUN python -m pip uninstall -y pip \
 && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12 \
 && ! python -c "import pip" 2>/dev/null
RUN groupadd --gid "${GID}" app \
 && useradd --uid "${UID}" --gid "${GID}" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app \
 && mkdir -p /data/library /data/watch /data/exports /data/import /models \
 && chown -R app:app /data /models
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
# --chmod: COPY keeps the build context's file modes, so a checkout made under umask 077 (files 600, dirs 700)
# would leave the code unreadable for the non-root user (PermissionError on `alembic upgrade` / import).
# Root-owned and read-only for everyone else; X keeps directories traversable. tests/test_dockerfile.py checks this.
COPY --chmod=u=rwX,go=rX pyproject.toml alembic.ini ./
COPY --chmod=u=rwX,go=rX alembic ./alembic
COPY --chmod=u=rwX,go=rX app ./app
# Pre-compiled: the root filesystem is read-only, and the PDF parser child process imports app on every upload.
RUN python -m compileall -q app
COPY --chmod=u=rwX,go=rX tests ./tests
USER app
EXPOSE 8000
# --forwarded-allow-ips=* is safe only because this container is never published:
# the API is reachable solely through biblioflow-gateway (Caddy), which overwrites
# X-Forwarded-For / X-Forwarded-Proto on every request. Do not add `ports:` to the API.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*"]
