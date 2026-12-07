FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base
COPY --from=uv /uv /uvx /usr/local/bin/
RUN apt-get update \
    && apt-get install -y --only-upgrade --no-install-recommends libpam-modules libpam-modules-bin libpam-runtime libpam0g libzstd1 zlib1g \
    && apt-get install -y --only-upgrade --no-install-recommends \
        libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
    && for package in libssl3t64 openssl openssl-provider-legacy; do \
        test "$(dpkg-query -W -f='${Version}' "$package")" = '3.5.10-1~deb13u1' || exit 1; \
    done \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fontconfig libcairo2 && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 poster
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv --no-cache sync --locked --no-dev --extra raster
RUN .venv/bin/python -c "import cairosvg; assert cairosvg.__version__ == '2.9.1'"
COPY app ./app
COPY scripts ./scripts
COPY evals ./evals
RUN mkdir -p /app/data /home/poster/.paddlex && chown -R poster:poster /app/data /home/poster/.paddlex
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 POSTER_FONT_PATH=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc
USER poster
CMD ["python", "-m", "app.run_local", "--port", "8000"]


# The Linux x86_64 OCR container has platform-specific supplements to uv.lock.
# Keep the two indexes isolated and verify the exact wheel hashes on download.
FROM base AS ocr-wheelhouse
USER root
ARG TARGETOS
ARG TARGETARCH
RUN if [ "$TARGETOS/$TARGETARCH" != "linux/amd64" ]; then \
        echo "OCR wheel lock supports only linux/amd64 (CPython 3.12)" >&2; exit 1; \
    fi \
    && /usr/local/bin/python -c "import platform, sys; assert sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 12) and platform.machine() == 'x86_64'"
COPY deploy/ocr-vendor-linux-amd64-cp312.txt /wheelhouse/vendor.txt
COPY deploy/ocr-pypi-linux-amd64-cp312.txt /wheelhouse/pypi.txt
RUN PIP_CONFIG_FILE=/dev/null /usr/local/bin/python -m pip --isolated --disable-pip-version-check download \
    --no-cache-dir --only-binary=:all: --no-deps --require-hashes --dest /wheelhouse/vendor \
    --index-url https://www.paddlepaddle.org.cn/packages/stable/cpu/ -r /wheelhouse/vendor.txt \
    && PIP_CONFIG_FILE=/dev/null /usr/local/bin/python -m pip --isolated --disable-pip-version-check download \
    --no-cache-dir --only-binary=:all: --no-deps --require-hashes --dest /wheelhouse/pypi \
    --index-url https://pypi.org/simple -r /wheelhouse/pypi.txt

# Optional OCR runtime. The disposable wheelhouse is not copied into it.
FROM base AS ocr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
RUN uv --no-cache sync --locked --no-dev --extra ocr --extra raster
RUN --network=none --mount=type=bind,from=ocr-wheelhouse,source=/wheelhouse,target=/wheelhouse,ro \
    uv --offline --no-cache pip install --python .venv/bin/python --no-index \
    --find-links /wheelhouse/vendor --find-links /wheelhouse/pypi --no-deps --require-hashes \
    -r /wheelhouse/vendor.txt -r /wheelhouse/pypi.txt \
    && uv --offline --no-cache pip check --python .venv/bin/python \
    && uv --offline --no-cache sync --locked --no-dev --extra ocr --extra raster --inexact --check
ENV HOME=/home/poster OMP_NUM_THREADS=2
USER poster
RUN --network=none DISABLE_MODEL_SOURCE_CHECK=True python -c "import cairosvg, paddle, paddleocr; assert cairosvg.__version__ == '2.9.1'; assert paddle.__version__ == '3.2.0'; assert paddleocr.__version__ == '3.3.0'"
FROM base AS default
