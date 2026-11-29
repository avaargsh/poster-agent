FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.12-slim-bookworm AS base
COPY --from=uv /uv /uvx /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 poster
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev
COPY app ./app
COPY scripts ./scripts
COPY evals ./evals
RUN mkdir -p /app/data && chown -R poster:poster /app/data
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 POSTER_FONT_PATH=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc
USER poster
CMD ["python", "-m", "app.run_local", "--port", "8000"]


# Optional OCR runtime. Keep default build on the lightweight app stage.
FROM base AS ocr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
RUN uv sync --locked --no-dev --extra ocr && uv pip install --python .venv/bin/python paddlepaddle==3.2.0 --index-url https://www.paddlepaddle.org.cn/packages/stable/cpu/
RUN mkdir -p /home/poster/.paddlex && chown -R poster:poster /home/poster/.paddlex
ENV HOME=/home/poster OMP_NUM_THREADS=2
USER poster
RUN python -c "import paddle, paddleocr; assert paddle.__version__ == '3.2.0'; assert paddleocr.__version__ == '3.3.0'"
FROM base AS default
