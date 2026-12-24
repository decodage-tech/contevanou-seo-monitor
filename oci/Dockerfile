FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY oci/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 monitor \
    && useradd --uid 10001 --gid monitor --no-create-home monitor
COPY oci/engine ./engine
COPY ai_sync ./ai_sync
USER 10001:10001
ENTRYPOINT ["python", "-m", "engine"]

FROM runtime AS extractor
USER root
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN pip install --no-cache-dir 'crawl4ai>=0.8,<1' \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
USER 10001:10001

FROM runtime AS default
