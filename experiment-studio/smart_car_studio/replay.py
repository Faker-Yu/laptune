"""离线实验回放数据组装。

回放不驱动车辆，只把已经导出的 CSV/轨迹数据按序列返回给 UI。
为了避免大日志一次性阻塞浏览器，接口默认对每条序列做确定性抽样。
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from .archive import (
    ArchiveError,
    ensure_safe_run_contents,
    read_trajectory,
    safe_run_path,
    summarize_trajectory,
)


SERIES_FILES = {
    "telemetry": Path("telemetry.csv"),
    "vision": Path("vision.csv"),
    "imu": Path("imu.csv"),
    "overhead": Path("overhead/trajectory.csv"),
}


def _read_csv(path: Path) -> list[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    except (OSError, UnicodeError) as exc:
        raise ArchiveError(f"无法读取回放 CSV：{path}: {exc}") from exc


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def downsample(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if limit < 1:
        raise ValueError("回放 limit 必须大于 0")
    if len(rows) <= limit:
        return rows
    if limit == 1:
        return [rows[0]]
    indexes = [
        round(index * (len(rows) - 1) / (limit - 1))
        for index in range(limit)
    ]
    return [rows[index] for index in indexes]


def build_replay(run_dir: str | Path, *, limit: int = 600) -> dict[str, Any]:
    if limit < 1:
        raise ValueError("回放 limit 必须大于 0")
    root = ensure_safe_run_contents(run_dir)
    series: dict[str, list[dict[str, Any]]] = {}
    source_files: dict[str, str] = {}
    for name, relative in SERIES_FILES.items():
        path = safe_run_path(root, relative, expected="file")
        if path.exists():
            series[name] = downsample(_read_csv(path), limit)
            source_files[name] = str(path)

    trajectory, trajectory_source = read_trajectory(root)
    if trajectory and "overhead" not in series:
        series["overhead"] = downsample(trajectory, limit)
        if trajectory_source:
            source_files["overhead"] = str(trajectory_source)

    event_times = []
    for rows in series.values():
        for row in rows:
            time = _number(row.get("time"))
            if time is not None:
                event_times.append(time)
    return {
        "version": 1,
        "run_id": root.name,
        "sample_limit": limit,
        "series": series,
        "source_files": source_files,
        "trajectory": summarize_trajectory(trajectory, trajectory_source),
        "time_range": {
            "start": min(event_times) if event_times else None,
            "end": max(event_times) if event_times else None,
        },
    }
