FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.12.16-slim-trixie AS base
COPY --from=uv /uv /uvx /usr/local/bin/
RUN apt-get update \
    && apt-get install -y --only-upgrade --no-install-recommends libpam-modules libpam-modules-bin libpam-runtime libpam0g libzstd1 zlib1g \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fontconfig libcairo2 && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 poster
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --extra raster
RUN .venv/bin/python -c "import cairosvg; assert cairosvg.__version__ == '2.9.1'"
COPY app ./app
COPY scripts ./scripts
COPY evals ./evals
RUN mkdir -p /app/data /home/poster/.paddlex && chown -R poster:poster /app/data /home/poster/.paddlex
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 POSTER_FONT_PATH=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc
USER poster
CMD ["python", "-m", "app.run_local", "--port", "8000"]


# Optional OCR runtime. Keep default build on the lightweight app stage.
FROM base AS ocr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
RUN uv sync --locked --no-dev --extra ocr --extra raster \
    && uv pip install --python .venv/bin/python paddlepaddle==3.2.0 --index-url https://www.paddlepaddle.org.cn/packages/stable/cpu/ \
    && uv --offline --no-cache sync --locked --no-dev --extra ocr --extra raster --inexact --check
RUN uv pip install --python .venv/bin/python --index-url https://pypi.org/simple protobuf==6.33.6 \
    && uv --offline --no-cache pip check --python .venv/bin/python \
    && uv --offline --no-cache sync --locked --no-dev --extra ocr --extra raster --inexact --check
ENV HOME=/home/poster OMP_NUM_THREADS=2
USER poster
RUN python -c "import cairosvg, paddle, paddleocr; assert cairosvg.__version__ == '2.9.1'; assert paddle.__version__ == '3.2.0'; assert paddleocr.__version__ == '3.3.0'"
FROM base AS default
