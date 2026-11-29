# Optional CPU-only public model preparation image; no inference runtime.
FROM python:3.12-slim-bookworm
RUN python -m pip install --no-cache-dir huggingface-hub==1.24.0
WORKDIR /opt/poster
COPY scripts/model_prepare.py scripts/model_snapshot.py ./scripts/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/cache HF_HUB_CACHE=/cache/hub HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_PROGRESS_BARS=1 HF_HUB_DISABLE_XET=1
ENTRYPOINT ["python", "-m", "scripts.model_prepare", "/cache"]
