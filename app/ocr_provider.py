"""Optional PaddleOCR 3.x adapter. Never claim OCR was performed when unavailable.

Install separately: see docs/uv-workflow.md. CI injects a fake adapter, so it
does not download large OCR weights.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from platform import machine, python_version
from time import perf_counter_ns


class OCRLines(list):
    """Compatibility-preserving list of observations with adapter telemetry.

    This is diagnostic metadata, NOT cryptographic model-execution attestation.
    """

    def __init__(self, lines: list[dict], runtime: dict):
        super().__init__(lines)
        self.runtime = runtime


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


class OCRUnavailable(RuntimeError):
    pass


class OCRExecutionError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _engine():
    try:
        from paddleocr import PaddleOCR
    except (ImportError, OSError) as exc:
        raise OCRUnavailable("PaddleOCR 未安装或推理依赖不可用，参见 docs/uv-workflow.md") from exc
    try:
        return PaddleOCR(
            lang="ch",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
    except Exception as exc:
        raise OCRUnavailable("PaddleOCR 模型无法初始化，请检查本机 CPU/模型依赖") from exc


@lru_cache(maxsize=4)
def _local_engine(
    detector_dir: str,
    recognizer_dir: str,
    profile_fingerprint: str,
    model_variant: str = "default",
):
    """No implicit model selection: DesignDocument uses two explicit local roots.

    The profile fingerprint is a cache-key component so different verified
    model bundles do not reuse an older cached engine at the same paths.
    """
    try:
        from paddleocr import PaddleOCR
    except (ImportError, OSError) as exc:
        raise OCRUnavailable("local PaddleOCR package/runtime is unavailable") from exc
    if model_variant == "default":
        names = {}
    elif model_variant == "mobile":
        names = {
            "text_detection_model_name": "PP-OCRv5_mobile_det",
            "text_recognition_model_name": "PP-OCRv5_mobile_rec",
        }
    else:
        raise OCRUnavailable("unsupported local PaddleOCR model variant")
    try:
        return PaddleOCR(
            lang="ch",
            **names,
            text_detection_model_dir=detector_dir,
            text_recognition_model_dir=recognizer_dir,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
    except Exception as exc:
        raise OCRUnavailable("configured local PaddleOCR models could not initialize") from exc


def invalidate_local_engine_cache() -> None:
    """Discard pinned engines after drift; caller holds the design OCR execution lock."""
    _local_engine.cache_clear()


def _json_dict(result):
    data = getattr(result, "json", None)
    if callable(data):
        data = data()
    if not isinstance(data, dict):
        try:
            data = dict(result)
        except (TypeError, ValueError) as exc:
            raise OCRExecutionError("无法解析 PaddleOCR 响应格式") from exc
    if "res" in data and isinstance(data["res"], dict):
        data = data["res"]
    return data


def recognize(
    image_path: Path,
    *,
    model_dirs: tuple[str, str, str] | tuple[str, str, str, str] | None = None,
) -> list[dict]:
    """Return per-line text, score and optional pixel bbox (PaddleOCR 3.x)."""
    try:
        engine = _engine() if model_dirs is None else _local_engine(*model_dirs)
        inference_started_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        inference_started_ns = perf_counter_ns()
        # Materialize the iterator inside the timed region: PaddleOCR may
        # defer inference until its result generator is consumed.
        results = list(engine.predict(str(image_path)))
        inference_elapsed_ns = perf_counter_ns() - inference_started_ns
        inference_finished_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        inference_elapsed_ms = inference_elapsed_ns / 1_000_000
        lines = []
        for result in results:
            data = _json_dict(result)
            texts = data.get("rec_texts", [])
            scores = data.get("rec_scores", [])
            boxes = data.get("rec_boxes", [])
            for i, value in enumerate(texts):
                box = boxes[i] if i < len(boxes) else None
                if box is not None and hasattr(box, "tolist"):
                    box = box.tolist()
                bbox = [int(v) for v in box] if box is not None and len(box) == 4 else None
                lines.append(
                    {
                        "text": str(value),
                        "score": float(scores[i]) if i < len(scores) else None,
                        "bbox": bbox,
                    }
                )
        return OCRLines(
            lines,
            {
                "source": "paddleocr_adapter",
                "paddleocr_package_version": _package_version("paddleocr"),
                "paddlepaddle_package_version": (
                    _package_version("paddlepaddle") or _package_version("paddlepaddle-gpu")
                ),
                "python_version": python_version(),
                "machine": machine(),
                "line_count": len(lines),
                "inference_started_at": inference_started_at,
                "inference_finished_at": inference_finished_at,
                "inference_elapsed_ms": inference_elapsed_ms,
                "attested": False,
            },
        )
    except (OCRUnavailable, OCRExecutionError):
        raise
    except Exception as exc:
        # Avoid exposing model stack traces / file paths to API callers.
        raise OCRExecutionError("PaddleOCR 识别失败；请在服务器日志排查模型运行环境") from exc
