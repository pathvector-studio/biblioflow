# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG UID=1000
ARG GID=1000

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12

# compose.example.yml mounts a named volume on /state (STATE_DB_PATH). An empty named volume takes the
# owner of the image's directory; without it the volume is root-owned and the app cannot create its SQLite file.
RUN groupadd --gid "${GID}" app \
 && useradd --uid "${UID}" --gid "${GID}" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app \
 && install -d -o app -g app -m 0700 /state

WORKDIR /app
COPY plugin.py enrichment-map.example.json ./
RUN python -m compileall -q /app

USER app
EXPOSE 8080

CMD ["python", "/app/plugin.py"]
