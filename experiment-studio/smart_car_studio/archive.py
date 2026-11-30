"""实验归档读取与历史 run 索引。

这个模块只负责离线文件读取和轻量摘要，不连接车辆，也不修改固件。
所有路径都由用户显式提供；API 层通过 run_id 选择 root 下的实验目录。
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

from .report import build_report


class ArchiveError(ValueError):
    """实验归档不存在、格式不支持或无法安全访问。"""


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def resolve_root(root: str | Path) -> Path:
    path = Path(root).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"实验根目录不存在：{path}")
    if not path.is_dir():
        raise ArchiveError(f"实验根路径不是目录：{path}")
    return path.resolve()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(
                ValueError(f"JSON 不允许非有限数值：{value}")
            ),
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ArchiveError(f"无法读取 JSON：{path}: {exc}") from exc


def _read_csv(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeError) as exc:
        raise ArchiveError(f"无法读取 CSV：{path}: {exc}") from exc


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _trajectory_payload(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [dict(row) for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for key in ("trajectory", "points", "frames", "samples"):
            rows = value.get(key)
            if isinstance(rows, list):
                return [dict(row) for row in rows if isinstance(row, dict)]
    raise ArchiveError("轨迹 JSON 顶层必须是数组，或包含 trajectory/points/frames/samples 数组")


def _trajectory_candidates(run_dir: Path) -> list[Path]:
    return [
        run_dir / "overhead" / "trajectory.json",
        run_dir / "overhead" / "trajectory.csv",
        run_dir / "trajectory.json",
        run_dir / "trajectory.csv",
    ]


def _assert_safe_path(path: Path, root: Path, *, expected: str | None = None) -> Path:
    """Reject symlink components before a file is opened or written."""

    base = root.resolve()
    candidate = Path(path)
    try:
        relative = candidate.relative_to(base)
    except ValueError as exc:
        raise ArchiveError(f"归档路径超出实验目录：{candidate}") from exc
    current = base
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ArchiveError(f"归档路径不接受符号链接：{current}")
    if expected == "file" and current.exists() and not current.is_file():
        raise ArchiveError(f"归档路径不是文件：{current}")
    if expected == "directory" and current.exists() and not current.is_dir():
        raise ArchiveError(f"归档路径不是目录：{current}")
    return current


def safe_run_path(run_dir: str | Path, relative: str | Path, *, expected: str | None = None) -> Path:
    """Return a run-local path after checking containment and symlink components."""

    directory = Path(run_dir)
    if directory.is_symlink() or not directory.exists() or not directory.is_dir():
        raise ArchiveError(f"实验目录不可安全访问：{directory}")
    directory = directory.resolve()
    return _assert_safe_path(directory / relative, directory, expected=expected)


def ensure_safe_run_contents(run_dir: str | Path) -> Path:
    """Validate all known archive inputs before report/replay code follows them."""

    directory = Path(run_dir)
    if directory.is_symlink() or not directory.exists() or not directory.is_dir():
        raise ArchiveError(f"实验目录不可安全访问：{directory}")
    directory = directory.resolve()
    known_files = (
        "manifest.json",
        "analysis-report.json",
        "telemetry.csv",
        "vision.csv",
        "imu.csv",
        "overhead/trajectory.json",
        "overhead/trajectory.csv",
        "trajectory.json",
        "trajectory.csv",
    )
    for relative in known_files:
        safe_run_path(directory, relative, expected="file")
    safe_run_path(directory, "overhead", expected="directory")
    return directory


def locate_trajectory(run_dir: str | Path) -> Path | None:
    root = ensure_safe_run_contents(run_dir)
    for path in _trajectory_candidates(root):
        _assert_safe_path(path, root, expected="file")
        if path.exists():
            return path
    return None


def read_trajectory(run_dir: str | Path) -> tuple[list[dict[str, Any]], Path | None]:
    """读取 T014 轨迹 JSON/CSV，返回标准库对象和实际来源文件。"""

    root = ensure_safe_run_contents(run_dir)
    source = locate_trajectory(root)
    if source is None:
        return [], None
    if source.suffix.lower() == ".json":
        rows = _trajectory_payload(_read_json(source))
    else:
        rows = _read_csv(source)
    return rows, source


def summarize_trajectory(rows: list[dict[str, Any]], source: Path | None = None) -> dict[str, Any]:
    times = [_number(row.get("time")) for row in rows]
    times = [value for value in times if value is not None]
    confidences = [_number(row.get("confidence")) for row in rows]
    confidences = [value for value in confidences if value is not None]
    statuses = [str(row.get("detection_status", "")).lower() for row in rows]
    valid_statuses = {"detected", "tracked", "manual"}

    x_values = [_number(row.get("world_x")) for row in rows]
    y_values = [_number(row.get("world_y")) for row in rows]
    if not any(value is not None for value in x_values):
        x_values = [_number(row.get("image_x")) for row in rows]
    if not any(value is not None for value in y_values):
        y_values = [_number(row.get("image_y")) for row in rows]
    x_values = [value for value in x_values if value is not None]
    y_values = [value for value in y_values if value is not None]

    anomaly_count = sum(
        1
        for row in rows
        if str(row.get("detection_status", "")).lower()
        not in {"", "detected", "tracked", "manual"}
        or (
            _number(row.get("confidence")) is not None
            and float(row.get("confidence")) < 0.35
        )
    )
    return {
        "available": bool(rows),
        "source": str(source) if source else None,
        "samples": len(rows),
        "valid_samples": sum(status in valid_statuses for status in statuses),
        "detected_ratio": (
            sum(status in valid_statuses for status in statuses) / len(rows)
            if rows and statuses
            else 0.0
        ),
        "time_start": min(times) if times else None,
        "time_end": max(times) if times else None,
        "duration_s": max(times) - min(times) if times else 0.0,
        "confidence_mean": sum(confidences) / len(confidences) if confidences else None,
        "bounds": {
            "x_min": min(x_values) if x_values else None,
            "x_max": max(x_values) if x_values else None,
            "y_min": min(y_values) if y_values else None,
            "y_max": max(y_values) if y_values else None,
        },
        "anomaly_count": anomaly_count,
    }


def _manifest(run_dir: Path) -> dict[str, Any]:
    path = safe_run_path(run_dir, "manifest.json", expected="file")
    if not path.exists():
        return {}
    value = _read_json(path)
    if not isinstance(value, dict):
        raise ArchiveError(f"manifest.json 顶层必须是对象：{path}")
    return value


def _report(run_dir: Path) -> tuple[dict[str, Any], str]:
    directory = ensure_safe_run_contents(run_dir)
    path = safe_run_path(directory, "analysis-report.json", expected="file")
    if path.exists():
        value = _read_json(path)
        if not isinstance(value, dict):
            raise ArchiveError(f"analysis-report.json 顶层必须是对象：{path}")
        return value, "saved"
    return build_report(directory), "computed"


def resolve_run_path(root: str | Path, run_dir: str | Path) -> Path:
    """Resolve a run path while keeping it inside the selected archive root."""

    experiments_root = resolve_root(root)
    candidate = Path(run_dir).expanduser()
    if not candidate.is_absolute():
        candidate = experiments_root / candidate
    if candidate.is_symlink():
        raise ArchiveError("实验目录不接受符号链接")
    directory = candidate.resolve()
    if (
        directory == experiments_root
        or not _is_within(directory, experiments_root)
        or directory.parent != experiments_root
    ):
        raise ArchiveError("实验目录必须位于 experiments 根目录内")
    if not directory.exists() or not directory.is_dir():
        raise FileNotFoundError(f"实验目录不存在：{directory}")
    manifest_path = safe_run_path(directory, "manifest.json", expected="file")
    if not manifest_path.exists():
        raise ArchiveError(f"实验目录缺少 manifest.json：{directory}")
    return directory


def _run_directory(root: Path, run_id: str) -> Path:
    if not run_id or run_id in {".", ".."} or "/" in run_id or "\\" in run_id:
        raise ArchiveError("run_id 只能是单个实验目录标识")
    matches: list[Path] = []
    for child in root.iterdir():
        if child.is_symlink():
            continue
        if not child.is_dir():
            continue
        manifest_path = child / "manifest.json"
        if not manifest_path.exists():
            continue
        child = child.resolve()
        if not _is_within(child, root) or child == root:
            continue
        if child.name == run_id:
            matches.append(child)
            continue
        try:
            manifest = _manifest(child)
        except ArchiveError:
            continue
        if str(manifest.get("run_id", "")) == run_id:
            matches.append(child)
    if len(matches) > 1:
        raise ArchiveError(f"run_id 不唯一：{run_id}")
    if matches:
        ensure_safe_run_contents(matches[0])
        return matches[0]
    raise FileNotFoundError(f"在实验根目录中找不到 run：{run_id}")


def summarize_run(run_dir: str | Path, *, root: Path | None = None) -> dict[str, Any]:
    directory = ensure_safe_run_contents(run_dir)
    if root is not None:
        root = resolve_root(root)
        if directory == root or not _is_within(directory, root):
            raise ArchiveError("实验目录必须位于 experiments 根目录内")
    manifest = _manifest(directory)
    report, report_source = _report(directory)
    trajectory, trajectory_source = read_trajectory(directory)
    metrics = report.get("metrics", {}) if isinstance(report.get("metrics"), dict) else {}
    diagnosis = report.get("diagnosis")
    if not isinstance(diagnosis, dict):
        diagnosis = report if report.get("record_type") == "DiagnosisReport" else report.get("decision", {})
    if not isinstance(diagnosis, dict):
        diagnosis = {}
    return {
        "run_id": manifest.get("run_id", directory.name),
        "directory": directory.name,
        "path": str(directory),
        "timestamp": manifest.get("timestamp"),
        "status": manifest.get("status", metrics.get("status", "unknown")),
        "stop_reason": manifest.get("stop_reason", metrics.get("stop_reason")),
        "track_id": manifest.get("track_id"),
        "scenario_id": manifest.get("scenario_id"),
        "parameter_version": manifest.get("parameter_version"),
        "vehicle_profile_version": manifest.get("vehicle_profile_version"),
        "data_quality": manifest.get("data_quality", {}),
        "metrics": metrics,
        "diagnosis": diagnosis,
        "trajectory": summarize_trajectory(trajectory, trajectory_source),
        "report_source": report_source,
        "has_report": safe_run_path(directory, "analysis-report.json", expected="file").exists(),
        "root": str(root) if root else str(directory.parent),
    }


def scan_runs(root: str | Path) -> dict[str, Any]:
    experiments_root = resolve_root(root)
    runs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    children = sorted(experiments_root.iterdir(), key=lambda path: path.name)
    for child in children:
        if child.is_symlink():
            errors.append({"directory": child.name, "error": "run 目录不接受符号链接"})
            continue
        if not child.is_dir() or not (child / "manifest.json").exists():
            continue
        try:
            runs.append(summarize_run(child, root=experiments_root))
        except (ArchiveError, OSError, ValueError) as exc:
            errors.append({"directory": child.name, "error": str(exc)})
    return {
        "version": 1,
        "root": str(experiments_root),
        "run_count": len(runs),
        "empty": not runs and not errors,
        "message": (
            "实验根目录为空，未找到包含 manifest.json 的 run 目录"
            if not runs and not errors
            else ("未找到可读取的 run 目录" if not runs else None)
        ),
        "runs": runs,
        "errors": errors,
    }


def load_run(root: str | Path, run_id: str) -> tuple[Path, dict[str, Any], list[dict[str, Any]]]:
    experiments_root = resolve_root(root)
    directory = _run_directory(experiments_root, run_id)
    ensure_safe_run_contents(directory)
    report, _ = _report(directory)
    trajectory, _ = read_trajectory(directory)
    return directory, report, trajectory
