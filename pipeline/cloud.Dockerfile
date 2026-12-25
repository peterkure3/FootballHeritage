FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app
WORKDIR /app/pipeline
COPY pipeline/requirements-automation-lock.txt ./
RUN pip install --no-cache-dir -r requirements-automation-lock.txt
# api.main imports uvicorn even when the gateway dispatches in-process via ASGI.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uvicorn==0.24.0
# Browser automation keeps its own dependencies, as it does on Windows.
COPY pipeline/requirements-scraping.txt ./
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN python -m venv /opt/scraping \
    && /opt/scraping/bin/pip install --no-cache-dir -r requirements-scraping.txt \
    && /opt/scraping/bin/scrapling install \
    && chmod -R a+rX /opt/browsers
# StealthyFetcher uses Patchright, whose browser revision can differ from
# Playwright's. Scrapling's installer only installs the Playwright revision.
RUN /opt/scraping/bin/python -m patchright install chromium \
    && chmod -R a+rX /opt/browsers
# scripts.cloud_supervisor runs the producer database in the same container.
RUN apt-get update && apt-get install -y --no-install-recommends curl tini \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSo /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && mkdir -p /etc/postgresql-common && echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-17 \
    && rm -rf /var/lib/apt/lists/*
COPY --chown=10001:10001 pipeline/ ./
COPY _config/bookmakers.json /app/_config/bookmakers.json
RUN mkdir -p logs data models/model_store \
    && chown 10001:10001 . \
    && chown -R 10001:10001 logs data models/model_store
USER 10001
ENV APP_ENV=production PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 \
    FH_SCRAPING_PYTHON=/opt/scraping/bin/python \
    OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "scripts.cloud_worker"]
