"""Bounded metrics for actual poster generation attempts, not request counts."""

from __future__ import annotations

import threading
from collections import Counter

MODES = ("local", "ai", "other")
OUTCOMES = ("completed", "provider_error", "internal_error", "cancelled", "other")
BUCKETS = (0.1, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600)


class GenerationMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: Counter[tuple[str, str]] = Counter()
        self._replays: Counter[str] = Counter()
        self._counts: Counter[str] = Counter()
        self._sums: Counter[str] = Counter()
        self._buckets = {mode: [0] * len(BUCKETS) for mode in MODES}

    def observe(self, mode: str, outcome: str, elapsed: float) -> None:
        mode = mode if mode in MODES else "other"
        outcome = outcome if outcome in OUTCOMES else "other"
        with self._lock:
            self._attempts[mode, outcome] += 1
            self._counts[mode] += 1
            self._sums[mode] += elapsed
            for index, upper in enumerate(BUCKETS):
                if elapsed <= upper:
                    self._buckets[mode][index] += 1

    def replay(self, mode: str) -> None:
        mode = mode if mode in MODES else "other"
        with self._lock:
            self._replays[mode] += 1

    def render(self) -> str:
        with self._lock:
            lines = [
                "# HELP poster_generation_attempts_total Finished local generation attempts.",
                "# TYPE poster_generation_attempts_total counter",
            ]
            for mode in MODES:
                for outcome in OUTCOMES:
                    count = self._attempts[mode, outcome]
                    lines.append(
                        f'poster_generation_attempts_total{{mode="{mode}",outcome="{outcome}"}} {count}'
                    )
            lines.extend(
                [
                    "# HELP poster_generation_replays_total Idempotent completed result replays.",
                    "# TYPE poster_generation_replays_total counter",
                ]
            )
            for mode in MODES:
                lines.append(
                    f'poster_generation_replays_total{{mode="{mode}"}} {self._replays[mode]}'
                )
            lines.extend(
                [
                    "# HELP poster_generation_duration_seconds Admitted attempt wall time.",
                    "# TYPE poster_generation_duration_seconds histogram",
                ]
            )
            for mode in MODES:
                for upper, count in zip(BUCKETS, self._buckets[mode], strict=True):
                    lines.append(
                        f'poster_generation_duration_seconds_bucket{{mode="{mode}",le="{upper:g}"}} {count}'
                    )
                lines.append(
                    f'poster_generation_duration_seconds_bucket{{mode="{mode}",le="+Inf"}} '
                    f"{self._counts[mode]}"
                )
                lines.append(
                    f'poster_generation_duration_seconds_sum{{mode="{mode}"}} {self._sums[mode]:.17g}'
                )
                lines.append(
                    f'poster_generation_duration_seconds_count{{mode="{mode}"}} {self._counts[mode]}'
                )
            return "\n".join(lines) + "\n"
