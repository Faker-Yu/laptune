from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    augmented = [row[:] + [value] for row, value in zip(matrix, vector)]
    size = len(vector)
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            raise ValueError("标定点几何退化，无法求单应性")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        scale = augmented[column][column]
        augmented[column] = [value / scale for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                left - factor * right
                for left, right in zip(augmented[row], augmented[column])
            ]
    return [augmented[index][-1] for index in range(size)]


def homography(image_points: list[tuple[float, float]], world_points: list[tuple[float, float]]) -> list[list[float]]:
    if len(image_points) != 4 or len(world_points) != 4:
        raise ValueError("单应性标定需要四组点")
    matrix: list[list[float]] = []
    vector: list[float] = []
    for (x, y), (u, v) in zip(image_points, world_points):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        vector.append(u)
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        vector.append(v)
    values = _solve(matrix, vector)
    return [[values[0], values[1], values[2]], [values[3], values[4], values[5]], [values[6], values[7], 1.0]]


def project(matrix: list[list[float]], point: tuple[float, float]) -> tuple[float, float]:
    x, y = point
    denominator = matrix[2][0] * x + matrix[2][1] * y + matrix[2][2]
    if abs(denominator) < 1e-12:
        raise ValueError("点投影到无穷远")
    return (
        (matrix[0][0] * x + matrix[0][1] * y + matrix[0][2]) / denominator,
        (matrix[1][0] * x + matrix[1][1] * y + matrix[1][2]) / denominator,
    )


def extract_trajectory(points: list[dict[str, Any]], calibration: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    matrix = None
    if calibration:
        matrix = calibration.get("homography")
    output = []
    previous = None
    for item in points:
        image_point = (float(item["image_x"]), float(item["image_y"]))
        world_x, world_y = project(matrix, image_point) if matrix else image_point
        time = float(item["time"])
        speed = None
        heading = item.get("heading")
        if previous:
            dt = time - previous["time"]
            if dt > 0:
                speed = math.hypot(world_x - previous["world_x"], world_y - previous["world_y"]) / dt
                if heading is None:
                    heading = math.atan2(world_y - previous["world_y"], world_x - previous["world_x"])
        row = {
            "time": time,
            "image_x": image_point[0],
            "image_y": image_point[1],
            "world_x": world_x,
            "world_y": world_y,
            "heading": None if heading is None else float(heading),
            "velocity_estimate": speed,
            "confidence": float(item.get("confidence", 1.0)),
            "segment": item.get("segment", "unknown"),
            "detection_status": item.get("detection_status", "detected"),
        }
        output.append(row)
        previous = row
    return output


def load_points(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    if path.suffix.lower() in {".json", ".jsonl"}:
        if path.suffix.lower() == ".jsonl":
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else value["points"]
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: str | Path, rows: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["time", "image_x", "image_y", "world_x", "world_y", "heading", "velocity_estimate", "confidence", "segment", "detection_status"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
