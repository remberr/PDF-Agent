# syntax=docker/dockerfile:1@sha256:5ced2b5924f16646d161345ccad27201d92ad077c3037ad9eff7b630528fbf12

FROM node:22-bookworm-slim@sha256:d20a7b8b4184bf74fe77499b5460a3d69e582bc733d50287e40c3fe791764851 AS frontend-builder

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build


FROM python:3.11-slim-trixie@sha256:807598ca5fc229ee3c3df79960185d05138befcd43ebc337d0a0ac3d19612285 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/home/appuser/.cache/huggingface \
    PDF_AGENT_DATA_DIR=/data \
    PORT=8000

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1=14.2.0-19 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.api.txt requirements.api.lock.txt ./
RUN pip install --no-cache-dir \
        torch==2.7.0 \
        --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.api.txt -c requirements.api.lock.txt \
    && pip check

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data "${HF_HOME}" \
    && chown -R appuser:appuser /data /home/appuser

USER appuser

# Cache the production model independently of changes to the rest of the source.
COPY --chown=appuser:appuser utils/embeddings.py ./utils/embeddings.py
RUN python -c "from utils.embeddings import create_bge_embeddings; create_bge_embeddings(local_files_only=False)"
USER root

# Give the persistent cluster a stable owner and keep package installation from
# creating an unused cluster in the image.
RUN groupadd --gid 10002 postgres \
    && useradd --uid 10002 --gid postgres --home-dir /var/lib/postgresql --no-create-home postgres \
    && sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends postgresql-common=278+deb13u1 \
    && printf 'create_main_cluster = false\n' > /etc/postgresql-common/createcluster.conf \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
        postgresql-17=17.12-0+deb13u1 postgresql-17-pgvector=0.8.0-1 tini=0.19.0-3+b8 \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=appuser:appuser . ./
COPY --from=frontend-builder --chown=appuser:appuser \
    /frontend/dist ./frontend/dist
COPY scripts/container_start.py scripts/postgres_hba.conf /opt/pdf-agent/

RUN python scripts/check_runtime_versions.py

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -m scripts.container_health

ENTRYPOINT ["/usr/bin/tini", "--", "python", "/opt/pdf-agent/container_start.py"]
