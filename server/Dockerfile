FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models \
    DATA_DIR=/data \
    INDEX_DIR=/index \
    PERSONA_DIR=/personas

WORKDIR /app

# CPU-only torch keeps the image small (no CUDA libraries).
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY eo_search ./eo_search
COPY ingest.py personas_build.py viz_build.py insights_build.py ./

# uvicorn's own access log is off: the app writes one structured line per request
# (request id, route template, status, latency; never client IPs or query text).

# Overridden by compose `user:` so that mounted host folders stay readable.
RUN useradd --system --uid 10001 --no-create-home app
USER 10001

EXPOSE 8000
CMD ["uvicorn", "eo_search.api:main_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--no-server-header", "--no-access-log", "--timeout-graceful-shutdown", "15"]
