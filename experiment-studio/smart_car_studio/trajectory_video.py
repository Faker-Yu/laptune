"""离线俯拍视频和人工点击轨迹处理。

本模块有意保留标准库基线：

* JSON/JSONL/CSV 点轨迹、坐标投影、航向、速度和异常记录不需要第三方包；
* OpenCV 仅用于视频元信息和逐帧解码；
* 内置一个纯 Python 的颜色连通域检测器，便于在没有 OpenCV 的 Mac 上测试
  传统视觉链路。

这里不使用大型视觉模型。检测失败会保留为异常帧，而不是静默删除。
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence


TRAJECTORY_FIELDS = (
    "frame_index",
    "time",
    "image_x",
    "image_y",
    "world_x",
    "world_y",
    "heading",
    "velocity_estimate",
    "confidence",
    "segment",
    "detection_status",
)


class OptionalDependencyError(RuntimeError):
    """请求的媒体能力缺少可选依赖。"""


def _optional_module_status(module_name: str, install_name: str) -> dict[str, Any]:
    available = importlib.util.find_spec(module_name) is not None
    return {
        "name": module_name,
        "available": available,
        "install_hint": install_name,
        "message": (
            f"{module_name} 可用"
            if available
            else f"缺少可选依赖 {module_name}；需要该能力时请安装 {install_name}"
        ),
    }


def dependency_diagnostics() -> dict[str, dict[str, Any]]:
    """返回 OpenCV/PIL/NumPy 的明确可用性诊断。"""

    return {
        "opencv": _optional_module_status("cv2", "opencv-python"),
        "numpy": _optional_module_status("numpy", "numpy"),
        "pil": _optional_module_status("PIL", "Pillow"),
    }


def _missing_dependency_message(names: Iterable[str]) -> str:
    diagnostics = dependency_diagnostics()
    return "；".join(
        diagnostics[name]["message"]
        for name in names
        if name in diagnostics and not diagnostics[name]["available"]
    )


def _load_cv2() -> Any:
    try:
        import cv2  # type: ignore
    except ImportError as exc:
        raise OptionalDependencyError(_missing_dependency_message(("opencv",))) from exc
    return cv2


def _load_numpy() -> Any:
    try:
        import numpy as np  # type: ignore
    except ImportError as exc:
        raise OptionalDependencyError(_missing_dependency_message(("numpy",))) from exc
    return np


def _load_pil_image() -> Any:
    try:
        from PIL import Image  # type: ignore
    except ImportError as exc:
        raise OptionalDependencyError(_missing_dependency_message(("pil",))) from exc
    return Image


def _finite(value: Any, field_name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 不是数字") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field_name} 不是有限数字")
    return result


def _optional_finite(value: Any, field_name: str) -> float | None:
    if value in (None, ""):
        return None
    return _finite(value, field_name)


def _value(point: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in point:
            return point[name]
    return None


def _point_payload(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("points", "trajectory", "frames", "samples"):
            if isinstance(value.get(key), list):
                return value[key]
    raise ValueError("点轨迹 JSON 顶层必须是数组，或包含 points/trajectory/frames/samples 数组")


def load_manual_points(path: str | Path) -> list[dict[str, Any]]:
    """读取人工点击的 JSON、JSONL 或 CSV 点轨迹。"""

    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"找不到点轨迹文件：{source}")
    suffix = source.suffix.lower()
    if suffix in {".json", ".jsonl"}:
        text = source.read_text(encoding="utf-8")
        values = (
            [json.loads(line) for line in text.splitlines() if line.strip()]
            if suffix == ".jsonl"
            else _point_payload(json.loads(text))
        )
    elif suffix == ".csv":
        with source.open("r", encoding="utf-8", newline="") as handle:
            values = list(csv.DictReader(handle))
    else:
        raise ValueError("点轨迹只支持 .json、.jsonl 或 .csv")
    return [dict(value) for value in values]


def _normalise_point(point: Mapping[str, Any], index: int) -> dict[str, Any]:
    raw_time = _value(point, "time", "timestamp")
    if raw_time in (None, ""):
        raw_time_ms = _value(point, "time_ms", "timestamp_ms")
        if raw_time_ms in (None, ""):
            raise ValueError(f"第 {index} 个点缺少 time/timestamp")
        time = _finite(raw_time_ms, f"points[{index}].time_ms") / 1000.0
    else:
        time = _finite(raw_time, f"points[{index}].time")

    image_x = _optional_finite(
        _value(point, "image_x", "x", "pixel_x"),
        f"points[{index}].image_x",
    )
    image_y = _optional_finite(
        _value(point, "image_y", "y", "pixel_y"),
        f"points[{index}].image_y",
    )
    confidence = _optional_finite(point.get("confidence"), f"points[{index}].confidence")
    if confidence is None:
        confidence = 1.0 if image_x is not None and image_y is not None else 0.0
    confidence = max(0.0, min(1.0, confidence))
    status = str(point.get("detection_status") or point.get("status") or "")
    if not status:
        status = "detected" if image_x is not None and image_y is not None else "not_detected"
    raw_frame = point.get("frame_index")
    frame_index = int(float(raw_frame)) if raw_frame not in (None, "") else index
    return {
        "frame_index": frame_index,
        "time": time,
        "image_x": image_x,
        "image_y": image_y,
        "heading": _optional_finite(point.get("heading"), f"points[{index}].heading"),
        "confidence": confidence,
        "segment": str(point.get("segment") or "unknown"),
        "detection_status": status,
    }


def _project_point(
    matrix: Sequence[Sequence[float]],
    point: tuple[float, float],
) -> tuple[float, float]:
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
        raise ValueError("homography 必须是 3x3 矩阵")
    x, y = point
    denominator = float(matrix[2][0]) * x + float(matrix[2][1]) * y + float(matrix[2][2])
    if abs(denominator) < 1e-12:
        raise ValueError("点投影到无穷远")
    return (
        (float(matrix[0][0]) * x + float(matrix[0][1]) * y + float(matrix[0][2])) / denominator,
        (float(matrix[1][0]) * x + float(matrix[1][1]) * y + float(matrix[1][2])) / denominator,
    )


def _valid_world(row: Mapping[str, Any]) -> bool:
    return row["world_x"] is not None and row["world_y"] is not None


def _add_anomaly(
    anomalies: list[dict[str, Any]],
    row: Mapping[str, Any],
    anomaly_type: str,
    message: str,
    severity: str = "warning",
    **details: Any,
) -> None:
    anomalies.append(
        {
            "frame_index": row.get("frame_index"),
            "time": row.get("time"),
            "type": anomaly_type,
            "severity": severity,
            "message": message,
            "details": details,
        }
    )


@dataclass
class TrajectoryResult:
    rows: list[dict[str, Any]]
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "trajectory": self.rows,
            "anomalies": self.anomalies,
            "diagnostics": self.diagnostics,
            "samples": len(self.rows),
            "anomaly_count": len(self.anomalies),
        }


def process_points(
    points: Iterable[Mapping[str, Any]],
    calibration: Mapping[str, Any] | None = None,
    *,
    min_confidence: float = 0.35,
    max_speed: float | None = None,
    max_time_gap: float | None = None,
    segment_classifier: Callable[[Mapping[str, Any]], str] | None = None,
) -> TrajectoryResult:
    """把原始点击/检测点转换成标准俯拍轨迹记录。"""

    matrix = calibration.get("homography") if calibration else None
    normalised = [_normalise_point(point, index) for index, point in enumerate(points)]
    rows: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    previous_raw: dict[str, Any] | None = None
    previous_valid: dict[str, Any] | None = None

    for raw in normalised:
        image_x = raw["image_x"]
        image_y = raw["image_y"]
        world_x: float | None = None
        world_y: float | None = None
        if image_x is not None and image_y is not None:
            try:
                world_x, world_y = (
                    _project_point(matrix, (image_x, image_y))
                    if matrix is not None
                    else (image_x, image_y)
                )
            except ValueError as exc:
                _add_anomaly(anomalies, raw, "projection_error", str(exc), severity="error")

        row: dict[str, Any] = {
            "frame_index": raw["frame_index"],
            "time": raw["time"],
            "image_x": image_x,
            "image_y": image_y,
            "world_x": world_x,
            "world_y": world_y,
            "heading": raw["heading"],
            "velocity_estimate": None,
            "confidence": raw["confidence"],
            "segment": raw["segment"],
            "detection_status": raw["detection_status"],
        }
        if segment_classifier is not None:
            try:
                row["segment"] = str(segment_classifier(row))
            except Exception as exc:  # 用户分类器不能隐藏原始数据
                row["segment"] = "unknown"
                _add_anomaly(
                    anomalies,
                    row,
                    "segment_classifier_error",
                    f"赛段分类器失败：{exc}",
                )

        if previous_raw is not None:
            dt = row["time"] - previous_raw["time"]
            if dt <= 0:
                _add_anomaly(
                    anomalies,
                    row,
                    "non_monotonic_time",
                    "时间戳没有严格递增，当前点无法可靠计算速度",
                    severity="error",
                    previous_time=previous_raw["time"],
                )
            elif max_time_gap is not None and dt > max_time_gap:
                _add_anomaly(
                    anomalies,
                    row,
                    "time_gap",
                    f"相邻点时间间隔 {dt:.6g}s 超过阈值 {max_time_gap:.6g}s",
                    previous_time=previous_raw["time"],
                    gap=dt,
                )

        if not _valid_world(row):
            _add_anomaly(anomalies, row, "missing_coordinates", "当前帧没有可用的车辆中心坐标")
        elif row["confidence"] < min_confidence:
            _add_anomaly(
                anomalies,
                row,
                "low_confidence",
                f"检测置信度 {row['confidence']:.3f} 低于阈值 {min_confidence:.3f}",
            )
        if row["detection_status"] not in {"detected", "tracked", "manual"}:
            _add_anomaly(
                anomalies,
                row,
                "detection_failure",
                f"检测状态为 {row['detection_status']}",
            )

        if previous_valid is not None and _valid_world(row):
            dt = row["time"] - previous_valid["time"]
            if dt > 0:
                dx = row["world_x"] - previous_valid["world_x"]
                dy = row["world_y"] - previous_valid["world_y"]
                speed = math.hypot(dx, dy) / dt
                row["velocity_estimate"] = speed
                if row["heading"] is None and (dx != 0 or dy != 0):
                    row["heading"] = math.atan2(dy, dx)
                if max_speed is not None and speed > max_speed:
                    _add_anomaly(
                        anomalies,
                        row,
                        "large_jump",
                        f"估计速度 {speed:.6g} 超过阈值 {max_speed:.6g}",
                        speed=speed,
                    )

        rows.append(row)
        previous_raw = row
        if _valid_world(row) and row["confidence"] >= min_confidence:
            previous_valid = row

    for index, row in enumerate(rows):
        if row["heading"] is not None or not _valid_world(row):
            continue
        next_row = next(
            (
                candidate
                for candidate in rows[index + 1 :]
                if _valid_world(candidate)
                and candidate["confidence"] >= min_confidence
                and candidate["time"] > row["time"]
            ),
            None,
        )
        if next_row is not None:
            dx = next_row["world_x"] - row["world_x"]
            dy = next_row["world_y"] - row["world_y"]
            if dx != 0 or dy != 0:
                row["heading"] = math.atan2(dy, dx)
    return TrajectoryResult(rows=rows, anomalies=anomalies)


def _pixel_rgb(pixel: Any) -> tuple[int, int, int] | None:
    if isinstance(pixel, Mapping):
        values = (pixel.get("r"), pixel.get("g"), pixel.get("b"))
    elif isinstance(pixel, Sequence) and not isinstance(pixel, (str, bytes)):
        if len(pixel) < 3:
            return None
        values = (pixel[0], pixel[1], pixel[2])
    else:
        return None
    try:
        rgb = tuple(int(value) for value in values)
    except (TypeError, ValueError):
        return None
    if any(value < 0 or value > 255 for value in rgb):
        return None
    return rgb  # type: ignore[return-value]


def detect_color_shape(
    frame: Sequence[Sequence[Any]],
    *,
    color_min: tuple[int, int, int] = (150, 0, 0),
    color_max: tuple[int, int, int] = (255, 140, 140),
    min_area: int = 3,
) -> dict[str, Any]:
    """用标准库检测最大的 RGB 颜色连通域。"""

    if len(color_min) != 3 or len(color_max) != 3:
        raise ValueError("color_min/color_max 必须是 RGB 三元组")
    height = len(frame)
    width = max((len(row) for row in frame), default=0)
    mask: set[tuple[int, int]] = set()
    for y, row in enumerate(frame):
        for x, pixel in enumerate(row):
            rgb = _pixel_rgb(pixel)
            if rgb is not None and all(
                color_min[channel] <= rgb[channel] <= color_max[channel]
                for channel in range(3)
            ):
                mask.add((x, y))

    visited: set[tuple[int, int]] = set()
    components: list[list[tuple[int, int]]] = []
    for origin in sorted(mask, key=lambda item: (item[1], item[0])):
        if origin in visited:
            continue
        stack = [origin]
        visited.add(origin)
        component: list[tuple[int, int]] = []
        while stack:
            x, y = stack.pop()
            component.append((x, y))
            for neighbour in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if neighbour in mask and neighbour not in visited:
                    visited.add(neighbour)
                    stack.append(neighbour)
        components.append(component)

    if not components:
        return {
            "image_x": None,
            "image_y": None,
            "confidence": 0.0,
            "status": "not_detected",
            "area": 0,
            "bbox": None,
            "shape_score": 0.0,
            "detector": "stdlib-color-connected-component",
            "frame_width": width,
            "frame_height": height,
        }

    component = max(components, key=len)
    area = len(component)
    xs = [point[0] for point in component]
    ys = [point[1] for point in component]
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    bbox_area = (right - left + 1) * (bottom - top + 1)
    fill_score = area / bbox_area if bbox_area else 0.0
    confidence = min(1.0, 0.5 * fill_score + 0.5 * min(1.0, area / max(min_area, 1)))
    status = "detected" if area >= min_area else "low_area"
    if status == "low_area":
        confidence *= area / max(min_area, 1)
    return {
        "image_x": sum(xs) / area,
        "image_y": sum(ys) / area,
        "confidence": confidence,
        "status": status,
        "area": area,
        "bbox": [left, top, right - left + 1, bottom - top + 1],
        "shape_score": fill_score,
        "detector": "stdlib-color-connected-component",
        "frame_width": width,
        "frame_height": height,
    }


class ColorShapeDetector:
    """传统颜色/形状检测器；无 OpenCV 时使用纯 Python 路径。"""

    def __init__(
        self,
        *,
        color_min: tuple[int, int, int] = (150, 0, 0),
        color_max: tuple[int, int, int] = (255, 140, 140),
        min_area: int = 20,
        color_space: str = "rgb",
    ) -> None:
        self.color_min = color_min
        self.color_max = color_max
        self.min_area = min_area
        self.color_space = color_space

    def detect(self, frame: Any) -> dict[str, Any]:
        if _looks_like_cv2_frame(frame):
            return self.detect_cv2(frame)
        return detect_color_shape(
            frame,
            color_min=self.color_min,
            color_max=self.color_max,
            min_area=self.min_area,
        )

    def detect_cv2(self, frame: Any) -> dict[str, Any]:
        cv2 = _load_cv2()
        np = _load_numpy()
        if self.color_space.lower() != "bgr":
            lower = tuple(reversed(self.color_min))
            upper = tuple(reversed(self.color_max))
        else:
            lower = self.color_min
            upper = self.color_max
        array = frame
        if self.color_space.lower() == "hsv":
            array = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(
            array,
            np.array(lower, dtype=np.uint8),
            np.array(upper, dtype=np.uint8),
        )
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return {
                "image_x": None,
                "image_y": None,
                "confidence": 0.0,
                "status": "not_detected",
                "area": 0.0,
                "bbox": None,
                "shape_score": 0.0,
                "detector": "opencv-color-contour",
            }
        contour = max(contours, key=cv2.contourArea)
        area = float(cv2.contourArea(contour))
        moments = cv2.moments(contour)
        if moments["m00"] == 0:
            return {
                "image_x": None,
                "image_y": None,
                "confidence": 0.0,
                "status": "invalid_contour",
                "area": area,
                "bbox": None,
                "shape_score": 0.0,
                "detector": "opencv-color-contour",
            }
        x = moments["m10"] / moments["m00"]
        y = moments["m01"] / moments["m00"]
        perimeter = float(cv2.arcLength(contour, True))
        circularity = 4.0 * math.pi * area / (perimeter * perimeter) if perimeter else 0.0
        confidence = min(
            1.0,
            0.5 * min(1.0, area / max(self.min_area, 1)) + 0.5 * circularity,
        )
        return {
            "image_x": x,
            "image_y": y,
            "confidence": confidence,
            "status": "detected" if area >= self.min_area else "low_area",
            "area": area,
            "bbox": list(cv2.boundingRect(contour)),
            "shape_score": circularity,
            "detector": "opencv-color-contour",
        }


def _looks_like_cv2_frame(frame: Any) -> bool:
    return hasattr(frame, "shape") and hasattr(frame, "dtype")


def probe_video(path: str | Path) -> dict[str, Any]:
    """探测视频元信息；依赖缺失和打开失败都以结构化诊断返回。"""

    source = Path(path)
    diagnostics = dependency_diagnostics()
    result: dict[str, Any] = {
        "path": str(source),
        "available": False,
        "backend": None,
        "width": None,
        "height": None,
        "fps": None,
        "frame_count": None,
        "duration": None,
        "codec": None,
        "diagnostics": diagnostics,
    }
    if not source.exists():
        result["error"] = f"找不到视频文件：{source}"
        return result
    if not diagnostics["opencv"]["available"]:
        result["error"] = diagnostics["opencv"]["message"]
        return result
    cv2 = _load_cv2()
    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        result["error"] = f"OpenCV 无法打开视频：{source}"
        capture.release()
        return result
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    fourcc = int(capture.get(cv2.CAP_PROP_FOURCC) or 0)
    codec = "".join(chr((fourcc >> (8 * index)) & 0xFF) for index in range(4)) if fourcc else None
    try:
        backend = capture.getBackendName()
    except Exception:
        backend = None
    capture.release()
    result.update(
        {
            "available": True,
            "backend": backend,
            "width": width or None,
            "height": height or None,
            "fps": fps or None,
            "frame_count": frame_count or None,
            "duration": frame_count / fps if fps > 0 and frame_count > 0 else None,
            "codec": codec,
        }
    )
    return result


def load_image_rgb(path: str | Path) -> list[list[tuple[int, int, int]]]:
    """通过可选 Pillow 读取小型 RGB 图片，供检测器和测试工具使用。"""

    Image = _load_pil_image()
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        return [
            [tuple(pixel) for pixel in row]
            for row in _iter_pil_rows(rgb)
        ]


def _iter_pil_rows(image: Any) -> Iterable[list[Any]]:
    width, height = image.size
    pixels = image.load()
    for y in range(height):
        yield [pixels[x, y] for x in range(width)]


def process_video(
    path: str | Path,
    detector: ColorShapeDetector | Callable[[Any], Mapping[str, Any]] | None = None,
    calibration: Mapping[str, Any] | None = None,
    *,
    start_frame: int = 0,
    max_frames: int | None = None,
    fps_override: float | None = None,
    min_confidence: float = 0.35,
    max_speed: float | None = None,
    max_time_gap: float | None = None,
    segment_classifier: Callable[[Mapping[str, Any]], str] | None = None,
) -> TrajectoryResult:
    """用 OpenCV 解码视频，并逐帧交给传统检测器。"""

    cv2 = _load_cv2()
    source = Path(path)
    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        capture.release()
        raise ValueError(f"OpenCV 无法打开视频：{source}")
    fps = fps_override or float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    detector_instance = detector or ColorShapeDetector()
    points: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    frame_index = 0
    decoded = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame_index < start_frame:
                frame_index += 1
                continue
            if max_frames is not None and decoded >= max_frames:
                break
            timestamp_ms = float(capture.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
            time = timestamp_ms / 1000.0 if timestamp_ms > 0 else (
                frame_index / fps if fps > 0 else float(frame_index)
            )
            try:
                detection = (
                    detector_instance(frame)
                    if callable(detector_instance) and not hasattr(detector_instance, "detect")
                    else detector_instance.detect(frame)  # type: ignore[union-attr]
                )
            except Exception as exc:
                diagnostics.append(f"第 {frame_index} 帧检测器异常：{exc}")
                detection = {
                    "image_x": None,
                    "image_y": None,
                    "confidence": 0.0,
                    "status": "detector_error",
                }
            points.append(
                {
                    "frame_index": frame_index,
                    "time": time,
                    "image_x": detection.get("image_x"),
                    "image_y": detection.get("image_y"),
                    "confidence": detection.get("confidence", 0.0),
                    "detection_status": detection.get("status", "not_detected"),
                    "segment": detection.get("segment", "unknown"),
                }
            )
            frame_index += 1
            decoded += 1
    finally:
        capture.release()
    result = process_points(
        points,
        calibration,
        min_confidence=min_confidence,
        max_speed=max_speed,
        max_time_gap=max_time_gap,
        segment_classifier=segment_classifier,
    )
    result.diagnostics.extend(diagnostics)
    if not result.rows:
        result.diagnostics.append("视频没有解码出任何帧")
    return result


def write_trajectory_csv(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(TRAJECTORY_FIELDS))
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in TRAJECTORY_FIELDS})


def write_trajectory_json(
    path: str | Path,
    result: TrajectoryResult | Iterable[Mapping[str, Any]],
) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    value: Any = (
        result.as_dict()
        if isinstance(result, TrajectoryResult)
        else {"trajectory": list(result), "anomalies": [], "diagnostics": []}
    )
    destination.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_result(path: str | Path, result: TrajectoryResult) -> dict[str, str]:
    """写出 JSON，或写出 CSV 加同名异常报告。"""

    destination = Path(path)
    if destination.suffix.lower() == ".csv":
        write_trajectory_csv(destination, result.rows)
        anomaly_path = destination.with_suffix(".anomalies.json")
        anomaly_path.write_text(
            json.dumps(
                {
                    "anomalies": result.anomalies,
                    "diagnostics": result.diagnostics,
                    "samples": len(result.rows),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return {"trajectory": str(destination), "anomalies": str(anomaly_path)}
    write_trajectory_json(destination, result)
    return {"result": str(destination)}


def _load_calibration(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("标定 JSON 顶层必须是对象")
    return value


def _parse_rgb(value: str) -> tuple[int, int, int]:
    try:
        values = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("颜色必须写成 r,g,b") from exc
    if len(values) != 3 or any(item < 0 or item > 255 for item in values):
        raise argparse.ArgumentTypeError("颜色必须是 0 到 255 的三个整数")
    return values  # type: ignore[return-value]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="俯拍轨迹离线处理工具（不连接车辆）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("diagnostics", help="检查 OpenCV/PIL/NumPy 可选依赖")

    probe = sub.add_parser("probe-video", help="探测视频元信息")
    probe.add_argument("input")

    points = sub.add_parser("points", help="处理人工点击的 JSON/JSONL/CSV 点轨迹")
    points.add_argument("input")
    points.add_argument("output", help=".json 输出完整结果；.csv 输出轨迹并生成 .anomalies.json")
    points.add_argument("--calibration")
    points.add_argument("--min-confidence", type=float, default=0.35)
    points.add_argument("--max-speed", type=float)
    points.add_argument("--max-time-gap", type=float)

    video = sub.add_parser("detect-video", help="用传统颜色检测逐帧处理视频")
    video.add_argument("input")
    video.add_argument("output")
    video.add_argument("--color-min", type=_parse_rgb, default=(150, 0, 0))
    video.add_argument("--color-max", type=_parse_rgb, default=(255, 140, 140))
    video.add_argument("--min-area", type=int, default=20)
    video.add_argument("--start-frame", type=int, default=0)
    video.add_argument("--max-frames", type=int)
    video.add_argument("--fps", type=float)
    video.add_argument("--calibration")
    video.add_argument("--min-confidence", type=float, default=0.35)
    video.add_argument("--max-speed", type=float)
    video.add_argument("--max-time-gap", type=float)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "diagnostics":
            value: Any = dependency_diagnostics()
        elif args.command == "probe-video":
            value = probe_video(args.input)
        elif args.command == "points":
            result = process_points(
                load_manual_points(args.input),
                _load_calibration(args.calibration),
                min_confidence=args.min_confidence,
                max_speed=args.max_speed,
                max_time_gap=args.max_time_gap,
            )
            value = {**result.as_dict(), **write_result(args.output, result)}
        else:
            detector = ColorShapeDetector(
                color_min=args.color_min,
                color_max=args.color_max,
                min_area=args.min_area,
                color_space="rgb",
            )
            result = process_video(
                args.input,
                detector,
                _load_calibration(args.calibration),
                start_frame=args.start_frame,
                max_frames=args.max_frames,
                fps_override=args.fps,
                min_confidence=args.min_confidence,
                max_speed=args.max_speed,
                max_time_gap=args.max_time_gap,
            )
            value = {**result.as_dict(), **write_result(args.output, result)}
    except (OSError, ValueError, OptionalDependencyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
