# Agentics OS — application image (web + optional worker).
#
# One image runs either the FastAPI web process or a background worker; the
# command decides which. Workers are always separate processes so the web
# process is never blocked by queue work. See docs/DEPLOYMENT.md.
#
# The image includes the optional PostgreSQL driver and the pg_dump client so a
# single image supports both SQLite (local/dev) and PostgreSQL (production).

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENTICS_HOST=0.0.0.0 \
    AGENTICS_PORT=8000 \
    AGENTICS_DATA_DIR=/data

WORKDIR /app

# curl is used by the container health check; postgresql-client provides pg_dump
# for backups. Keep the runtime image small but operational.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-postgres.txt ./
RUN pip install --no-cache-dir -r requirements-postgres.txt

COPY backend ./backend
COPY frontend ./frontend

# Run as an unprivileged user. /data is the only writable location the app needs
# (SQLite database, backups, worker metadata).
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin agentics \
    && mkdir -p /data \
    && chown -R agentics:agentics /app /data

USER agentics

VOLUME ["/data"]

EXPOSE 8000

# /api/ready performs a real database query and reports queue/worker state.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/ready || exit 1

# Default command is the web server. Override it to run a worker:
#   docker run ... agentics-os python -m backend.worker --name worker-1
# Add `--proxy-headers --forwarded-allow-ips <proxy-ip>` only when the container
# is reachable exclusively through a trusted reverse proxy.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
