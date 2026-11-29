FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM python:3.12-slim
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
