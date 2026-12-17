# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5000 \
    DATA_DIR=/data

# apply Debian security updates on top of the base image (Trivy gates HIGH/CRITICAL in CI).
# CI passes today's date so this layer is rebuilt daily instead of being reused from the build cache.
ARG SECURITY_REFRESH=manual
RUN echo "security updates: ${SECURITY_REFRESH}" \
 && apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# run as an unprivileged user; SQLite lives in /data (mount a volume there to keep it)
RUN useradd --create-home --uid 10001 api && mkdir -p /data && chown api /data
COPY --chown=api app/ .
USER api

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)"

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 2 --access-logfile - 'app:create_app()'"]
