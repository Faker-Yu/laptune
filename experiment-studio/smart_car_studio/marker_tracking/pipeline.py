"""10x10 cm 标志码虚拟观测、检测和轨迹提取。"""

from __future__ import annotations

import math
import random
import json
from pathlib import Path
from dataclasses import asdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

Point = tuple[float, float]
Corners = tuple[Point, Point, Point, Point]
DEFAULT_MARKER_ID = 23


@dataclass(frozen=True)
class MarkerGroundTruth:
    time: float
    center_x: float
    center_y: float
    heading: float
    marker_id: int = DEFAULT_MARKER_ID
    frame_index: int = 0
    segment: str = "unknown"
    side_m: float = 0.10

    def corners(self) -> Corners:
        half = self.side_m / 2
        local = ((-half, -half), (half, -half), (half, half), (-half, half))
        c, s = math.cos(self.heading), math.sin(self.heading)
        return tuple(
            (self.center_x + c * x - s * y, self.center_y + s * x + c * y)
            for x, y in local
        )  # type: ignore[return-value]


@dataclass(frozen=True)
class ObservationConfig:
    expected_marker_id: int = DEFAULT_MARKER_ID
    noise_px: float = 0.0
    occlusion_probability: float = 0.0
    blur_probability: float = 0.0
    reflection_probability: float = 0.0
    miss_probability: float = 0.0
    wrong_id_probability: float = 0.0
    max_occluded_corners: int = 2
    seed: int = 0


def _project(matrix: Sequence[Sequence[float]], point: Point) -> Point:
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
        raise ValueError("homography 必须是 3x3 矩阵")
    if not all(math.isfinite(float(v)) for row in matrix for v in row):
        raise ValueError("homography 必须有限")
    x, y = point
    d = float(matrix[2][0]) * x + float(matrix[2][1]) * y + float(matrix[2][2])
    if abs(d) < 1e-12:
        raise ValueError("点投影到无穷远")
    return (
        (float(matrix[0][0]) * x + float(matrix[0][1]) * y + float(matrix[0][2])) / d,
        (float(matrix[1][0]) * x + float(matrix[1][1]) * y + float(matrix[1][2])) / d,
    )


def generate_marker_ground_truth(
    samples: Iterable[Mapping[str, Any]],
    *,
    marker_id: int = DEFAULT_MARKER_ID,
    side_m: float = 0.10,
) -> list[MarkerGroundTruth]:
    if side_m <= 0:
        raise ValueError("标志码边长必须为正")
    result = []
    for index, sample in enumerate(samples):
        result.append(
            MarkerGroundTruth(
                time=float(sample.get("time", sample.get("timestamp"))),
                center_x=float(sample.get("center_x", sample.get("world_x"))),
                center_y=float(sample.get("center_y", sample.get("world_y"))),
                heading=float(sample.get("heading", 0.0)),
                marker_id=int(sample.get("marker_id", marker_id)),
                frame_index=int(sample.get("frame_index", index)),
                segment=str(sample.get("segment", "unknown")),
                side_m=side_m,
            )
        )
    return result


def observe_marker(
    truth: MarkerGroundTruth,
    image_homography: Sequence[Sequence[float]],
    config: ObservationConfig | None = None,
    *,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """只输出观测数据；真值必须由调用者独立保存和评分。"""
    config = config or ObservationConfig()
    rng = rng or random.Random(config.seed + truth.frame_index)
    corners: list[Point | None] = [
        _project(image_homography, point) for point in truth.corners()
    ]
    status = "detected"
    anomalies: list[str] = []
    if rng.random() < config.miss_probability:
        corners = [None] * 4
        status = "not_detected"
        anomalies.append("miss")
    else:
        if config.noise_px < 0:
            raise ValueError("noise_px 不能为负")
        corners = [
            None if point is None else (
                point[0] + rng.gauss(0, config.noise_px),
                point[1] + rng.gauss(0, config.noise_px),
            )
            for point in corners
        ]
        if rng.random() < config.occlusion_probability:
            for index in rng.sample(range(4), min(max(1, config.max_occluded_corners), 4)):
                corners[index] = None
            status = "occluded"
            anomalies.append("occlusion")
        if rng.random() < config.blur_probability:
            status = "blurred"
            anomalies.append("blur")
        if rng.random() < config.reflection_probability:
            status = "reflection"
            anomalies.append("reflection")
    marker_id = truth.marker_id
    if rng.random() < config.wrong_id_probability:
        marker_id += 1
        status = "wrong_id"
        anomalies.append("wrong_id")
    return {
        "frame_id": truth.frame_index,
        "frame_index": truth.frame_index,
        "time": truth.time,
        "marker_id": marker_id,
        "expected_marker_id": config.expected_marker_id,
        "corners": corners,
        **{f"corner_{i + 1}": point for i, point in enumerate(corners)},
        "occluded": "occlusion" in anomalies,
        "segment": "unknown",
        "status": status,
        "detection_status": status,
        "anomalies": sorted(set(anomalies)),
        "confidence": 0.0 if status == "not_detected" else max(0.0, 1 - 0.2 * len(anomalies)),
    }


def _parse_corners(value: Any) -> tuple[Point | None, ...]:
    if not isinstance(value, Sequence) or len(value) != 4:
        raise ValueError("marker corners 必须包含四个点")
    result = []
    for index, point in enumerate(value):
        if point is None:
            result.append(None)
            continue
        if not isinstance(point, Sequence) or len(point) != 2:
            raise ValueError(f"corners[{index}] 必须是二维点")
        parsed = (float(point[0]), float(point[1]))
        if not all(math.isfinite(v) for v in parsed):
            raise ValueError("角点必须是有限数字")
        result.append(parsed)
    return tuple(result)


def detect_marker_corners(
    observation: Mapping[str, Any],
    *,
    expected_marker_id: int = DEFAULT_MARKER_ID,
    config: ObservationConfig | None = None,
) -> dict[str, Any]:
    if config is not None:
        expected_marker_id = config.expected_marker_id
    # Whitelist observation fields: hidden truth and injected derived values never pass.
    result = {key: observation[key] for key in (
        "frame_id", "frame_index", "time", "marker_id", "confidence"
    ) if key in observation}
    if "frame_id" not in result and "frame_index" in result:
        result["frame_id"] = result["frame_index"]
    if "frame_index" not in result and "frame_id" in result:
        result["frame_index"] = result["frame_id"]
    anomalies = set(observation.get("anomalies", []))
    result["status"] = observation.get("status", observation.get("detection_status", "detected"))
    result["source_status"] = result["status"]
    if result["status"] != "detected":
        anomalies.add(str(result["status"]))
    if observation.get("marker_id") != expected_marker_id:
        anomalies.add("wrong_id")
        if result["status"] == "detected":
            result["status"] = "wrong_id"
    for flag, anomaly in (("occluded", "occlusion"), ("blurred", "blur"), ("reflection", "reflection")):
        if observation.get(flag):
            anomalies.add(anomaly)
    raw_corners = observation.get("corners")
    if raw_corners is None and all(f"corner_{index}" in observation for index in range(1, 5)):
        raw_corners = [observation[f"corner_{index}"] for index in range(1, 5)]
    try:
        corners = _parse_corners(raw_corners)
    except (TypeError, ValueError) as exc:
        result.update({"corners": None, "center_x": None, "center_y": None, "heading": None})
        result["status"] = "invalid_corners"
        result["error"] = str(exc)
        result["anomalies"] = sorted(anomalies | {"invalid_corners"})
        return result
    result["corners"] = corners
    if any(point is None for point in corners):
        anomalies.add("missing_corner")
        result.update({"center_x": None, "center_y": None, "heading": None})
    else:
        result["center_x"] = sum(point[0] for point in corners) / 4
        result["center_y"] = sum(point[1] for point in corners) / 4
        result["heading"] = math.atan2(
            corners[1][1] - corners[0][1], corners[1][0] - corners[0][0]
        )
    result["anomalies"] = sorted(anomalies)
    result["occluded"] = bool(
        result.get("status") in {"occluded", "not_detected"}
        or "missing_corner" in anomalies
    )
    return result


def _apply_reference_path(
    rows: list[dict[str, Any]],
    reference_path: Sequence[Mapping[str, Any]],
) -> None:
    path = [
        (float(item["x"]), float(item["y"]), str(item.get("segment", "unknown")))
        for item in reference_path
    ]
    if len(path) < 2 or any(a[:2] == b[:2] for a, b in zip(path, path[1:])):
        raise ValueError("reference_path 至少需要两个不同点，不能有零长度边")
    for row in rows:
        row["segment"], row["lateral_error"] = "unknown", None
        if row.get("world_x") is None or not path:
            continue
        candidates = []
        for a, b in zip(path, path[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            px, py = row["world_x"] - a[0], row["world_y"] - a[1]
            t = max(0.0, min(1.0, (px * dx + py * dy) / (dx * dx + dy * dy)))
            distance = math.hypot(px - t * dx, py - t * dy)
            candidates.append((distance, math.copysign(distance, dx * py - dy * px), a[2]))
        _, row["lateral_error"], row["segment"] = min(candidates, key=lambda v: v[0])


def segment_trajectory(rows: list[Mapping[str, Any]], *, max_gap_s: float = 0.2) -> list[dict[str, Any]]:
    if max_gap_s <= 0:
        raise ValueError("max_gap_s 必须为正")
    output = []
    segment = 0
    previous_time: float | None = None
    for raw in rows:
        row = dict(raw)
        anomalies = set(row.get("anomalies", []))
        time = float(row["time"])
        if previous_time is not None and (time <= previous_time or time - previous_time > max_gap_s):
            anomalies.add("interval_anomaly")
            segment += 1
        if row.get("world_x") is None or (output and output[-1].get("world_x") is None):
            segment += 1
        row["trajectory_segment"] = segment
        row["anomalies"] = sorted(anomalies)
        output.append(row)
        previous_time = time
    return output


def process_marker_observations(
    observations: Iterable[Mapping[str, Any]],
    *,
    calibration: Mapping[str, Any] | None = None,
    max_gap_s: float = 0.2,
    expected_marker_id: int = DEFAULT_MARKER_ID,
    roof_offset_m: tuple[float, float] | None = None,
    reference_path: Sequence[Mapping[str, Any]] | None = None,
    config: ObservationConfig | None = None,
) -> dict[str, Any]:
    if config is not None:
        expected_marker_id = config.expected_marker_id
    detected = [detect_marker_corners(item, expected_marker_id=expected_marker_id) for item in observations]
    rows: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for item in detected:
        row = dict(item)
        corners = row.get("corners")
        row["frame_id"] = row.get("frame_id", row.get("frame_index"))
        row["occluded"] = bool(row.get("occluded", False))
        row["segment"] = "unknown"
        row["image_x"], row["image_y"] = row.get("center_x"), row.get("center_y")
        row["image_heading"] = row.get("heading")
        row.pop("heading", None)
        for index in range(4):
            row[f"corner_{index + 1}"] = corners[index] if corners else None
        row.update({"world_x": None, "world_y": None, "world_heading": None, "velocity_estimate": None})
        valid = (
            corners and all(point is not None for point in corners)
            and row.get("status") == "detected"
            and row.get("marker_id") == expected_marker_id
            and not row.get("anomalies")
        )
        if valid and calibration and calibration.get("homography"):
            world_corners = tuple(_project(calibration["homography"], point) for point in corners)
            center = (
                sum(point[0] for point in world_corners) / 4,
                sum(point[1] for point in world_corners) / 4,
            )
            heading = math.atan2(
                world_corners[1][1] - world_corners[0][1],
                world_corners[1][0] - world_corners[0][0],
            )
            if roof_offset_m is not None:
                dx, dy = roof_offset_m
                c, s = math.cos(heading), math.sin(heading)
                center = (center[0] + c * dx - s * dy, center[1] + s * dx + c * dy)
            row.update({"world_x": center[0], "world_y": center[1], "world_heading": heading})
        elif valid:
            row.setdefault("anomalies", []).append("calibration_missing")
        if not calibration or calibration.get("homography") is None:
            row.setdefault("anomalies", []).append("calibration_missing")
        if rows and not 0 < float(row["time"]) - float(rows[-1]["time"]) <= max_gap_s:
            row.setdefault("anomalies", []).append("interval_anomaly")
        if row["world_x"] is not None and previous is not None:
            dt = float(row["time"]) - float(previous["time"])
            if 0 < dt <= max_gap_s:
                row["velocity_estimate"] = math.hypot(
                    row["world_x"] - previous["world_x"],
                    row["world_y"] - previous["world_y"],
                ) / dt
            else:
                row.setdefault("anomalies", []).append("interval_anomaly")
        if row["world_x"] is not None and previous is not None and row.get("anomalies"):
            row["velocity_estimate"] = None
        previous = row if row["world_x"] is not None and not row.get("anomalies") else None
        for anomaly in sorted(set(row.get("anomalies", []))):
            anomalies.append({"frame_id": row["frame_id"], "time": row["time"], "type": anomaly})
        rows.append(row)
    rows = segment_trajectory(rows, max_gap_s=max_gap_s)
    anomalies = [
        {"frame_id": row["frame_id"], "time": row["time"], "type": issue}
        for row in rows for issue in row["anomalies"]
    ]
    for row in rows:
        row["detection_status"] = row["status"]
        row["heading"] = row["world_heading"]
        row["valid_world"] = row["world_x"] is not None and not row["anomalies"]
        if "interval_anomaly" in row["anomalies"]:
            row["velocity_estimate"] = None
    if reference_path:
        _apply_reference_path(rows, reference_path)
    return {"trajectory": rows, "anomalies": anomalies, "samples": len(rows)}


def build_metrics_input(
    result: Mapping[str, Any],
    *,
    reference_path: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in result.get("trajectory", [])]
    for row in rows:
        row["segment"], row["lateral_error"] = "unknown", None
    if reference_path:
        _apply_reference_path(rows, reference_path)
    return [
        {
            "time": row.get("time"),
            "world_x": row.get("world_x"),
            "world_y": row.get("world_y"),
            "image_x": row.get("image_x"),
            "image_y": row.get("image_y"),
            "heading": row.get("world_heading"),
            "velocity_estimate": row.get("velocity_estimate"),
            "confidence": row.get("confidence", 0.0),
            "segment": row.get("segment", "unknown"),
            "detection_status": row.get("status", "not_detected"),
            "lateral_error": row.get("lateral_error"),
            "frame_id": row.get("frame_id"),
            "occluded": row.get("occluded", False),
            "anomalies": list(row.get("anomalies", [])),
            "corner_1": row.get("corner_1"),
            "corner_2": row.get("corner_2"),
            "corner_3": row.get("corner_3"),
            "corner_4": row.get("corner_4"),
        }
        for row in rows
    ]


def write_ground_truth_scores(path: str | Path, truth: Iterable[MarkerGroundTruth]) -> None:
    """独立评分文件；不应交给观测或控制链。拒绝覆盖已有评分文件。"""
    with Path(path).open("x", encoding="utf-8") as handle:
        json.dump([asdict(item) for item in truth], handle, allow_nan=False, indent=2)
