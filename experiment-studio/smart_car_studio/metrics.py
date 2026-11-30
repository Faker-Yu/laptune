from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .schemas import read_csv


def _numbers(rows: list[dict[str, str]], field: str) -> list[tuple[float, float]]:
    result = []
    for row in rows:
        try:
            result.append((float(row["time"]), float(row[field])))
        except (KeyError, TypeError, ValueError):
            continue
    return result


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _rms(values: list[float]) -> float | None:
    if not values:
        return None
    mean = _mean([item * item for item in values])
    return math.sqrt(mean) if mean is not None else None


def _interpolate(samples: list[tuple[float, float]], time: float) -> float | None:
    """Return a linearly interpolated value, or None outside the sample range."""
    if not samples or time < samples[0][0] or time > samples[-1][0]:
        return None
    for (left_time, left_value), (right_time, right_value) in zip(samples, samples[1:]):
        if left_time <= time <= right_time:
            if right_time == left_time:
                return right_value
            ratio = (time - left_time) / (right_time - left_time)
            return left_value + ratio * (right_value - left_value)
    return samples[-1][1]


def compute_metrics(run_dir: str | Path) -> dict[str, Any]:
    root = Path(run_dir)
    manifest_path = root / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        import json
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    telemetry = read_csv(root / "telemetry.csv") if (root / "telemetry.csv").exists() else []
    vision = read_csv(root / "vision.csv") if (root / "vision.csv").exists() else []
    overhead_path = root / "overhead/trajectory.csv"
    overhead = read_csv(overhead_path) if overhead_path.exists() else []

    speed = _numbers(telemetry, "speed")
    target = _numbers(telemetry, "target_speed")
    speed_errors = []
    speed_target_matches = 0
    if speed and target:
        for time, value in speed:
            target_value = _interpolate(target, time)
            if target_value is not None:
                speed_errors.append(value - target_value)
                speed_target_matches += 1
    lateral = _numbers(overhead, "lateral_error")
    visual = _numbers(vision, "visual_error")
    saturated = [
        str(row.get("saturated", "")).lower() in {"1", "true", "yes"}
        for row in telemetry
    ]
    valid = [
        str(row.get("line_valid", "")).lower() in {"1", "true", "yes"}
        for row in vision
    ]
    elapsed = 0.0
    all_times = [time for rows in (telemetry, vision, overhead) for time, _ in _numbers(rows, "time")]
    if all_times:
        elapsed = max(all_times) - min(all_times)
    return {
        "version": 1,
        "run_id": manifest.get("run_id"),
        "elapsed_s": elapsed,
        "speed_error_rms": _rms(speed_errors),
        "speed_error_mean": _mean(speed_errors),
        "speed_error_samples": len(speed_errors),
        "speed_target_match_ratio": speed_target_matches / len(speed) if speed else None,
        "lateral_error_rms": _rms([value for _, value in lateral]),
        "visual_error_rms": _rms([value for _, value in visual]),
        "lateral_error_samples": len(lateral),
        "visual_error_samples": len(visual),
        "visual_valid_ratio": (
            _mean([1.0 if item else 0.0 for item in valid]) if valid else None
        ),
        "saturation_ratio": (
            _mean([1.0 if item else 0.0 for item in saturated])
            if saturated else None
        ),
        "overhead_samples": len(overhead),
        "telemetry_samples": len(telemetry),
        "vision_samples": len(vision),
        "stop_reason": manifest.get("stop_reason"),
        "status": manifest.get("status", "unknown"),
    }
