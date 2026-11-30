from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from enum import Enum
from pathlib import Path, PureWindowsPath
from statistics import mean
from typing import Any, Iterable, Mapping


REQUIRED_MANIFEST = (
    "run_id",
    "timestamp",
    "firmware_version",
    "parameter_version",
    "vehicle_profile_version",
    "track_id",
    "scenario_id",
    "data_quality",
    "stop_reason",
)

RECOMMENDED_MANIFEST = (
    "parent_run_id",
    "operator",
    "track_id",
    "scenario_id",
    "random_seed",
)

SERIES_FILES = {
    "telemetry": "telemetry.csv",
    "vision": "vision.csv",
    "imu": "imu.csv",
    "overhead": "overhead/trajectory.csv",
}

SCHEMA_VERSION = "smart-car-offline/v1"
TELEMETRY_SCHEMA_VERSION = "smart-car-offline/telemetry-v1"
QUALITY_STATUSES = frozenset(
    {"complete", "partial", "low_confidence", "invalid", "blocked"}
)
FAILED_RUN_STATUSES = frozenset(
    {"failed", "cancelled", "canceled", "aborted", "timeout"}
)
SOURCE_TYPES = frozenset(
    {"synthetic", "simulation", "constructed", "public_video", "real_log"}
)
MISSING_SEMANTICS = frozenset(
    {"valid", "invalid", "stale", "missing", "dropped", "not_supported",
     "corrupt", "interpolated"}
)
STRICT_STREAMS = frozenset(SERIES_FILES)
VALID_TIME_AXIS_FIELDS = frozenset({"time", "t_s", "timestamp"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class QualityStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    LOW_CONFIDENCE = "low_confidence"
    INVALID = "invalid"
    BLOCKED = "blocked"


class SchemaError(ValueError):
    """Raised when an experiment artifact is incomplete or malformed."""


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SchemaError(f"无法读取 JSON：{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise SchemaError(f"JSON 顶层必须是对象：{path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_csv(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeError, csv.Error) as exc:
        raise SchemaError(f"无法读取 CSV：{path}: {exc}") from exc


def _finite(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise SchemaError(f"{field} 不是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"{field} 不是数字") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise SchemaError(f"{field} 不是有限数字")
    return number


def _optional_finite(value: Any, field: str) -> float | None:
    if value in (None, ""):
        return None
    return _finite(value, field)


def _artifact_entries(manifest: Mapping[str, Any]) -> dict[str, Any]:
    artifacts = manifest.get("artifacts", {})
    return artifacts if isinstance(artifacts, dict) else {}


def _safe_artifact_path(root: Path, raw_path: Any, name: str) -> Path | None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    candidate = Path(raw_path)
    forbidden_names = {"ground-truth.json", "marker-ground-truth.csv"}
    if candidate.is_absolute() or PureWindowsPath(raw_path).drive or "\\" in raw_path:
        raise SchemaError(f"artifact.{name} 拒绝绝对路径")
    if any(part in {"", ".", ".."} for part in raw_path.split("/")):
        raise SchemaError(f"artifact.{name} 路径包含非法组件")
    if candidate.name in forbidden_names:
        raise SchemaError(f"artifact.{name} 拒绝隐藏真值文件")
    resolved_root = root.resolve()
    if root.is_symlink():
        raise SchemaError("实验目录拒绝符号链接")
    resolved = resolved_root / candidate
    current = resolved_root
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
            raise SchemaError(f"artifact.{name} 路径包含符号链接")
    return resolved


def _public_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """返回供主窗口消费的 manifest 视图，移除隐藏真值声明。"""
    def hidden(value: str) -> bool:
        normalized = value.lower().replace("-", "_")
        return any(token in normalized for token in (
            "ground_truth", "hidden_label", "true_fault", "true_trajectory"
        ))

    def scrub(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: scrub(item)
                for key, item in value.items()
                if not hidden(str(key)) and not (isinstance(item, str) and hidden(item))
            }
        if isinstance(value, list):
            return [scrub(item) for item in value if not (isinstance(item, str) and hidden(item))]
        return value

    return scrub(dict(manifest))


def _strict_protocol_errors(manifest: Mapping[str, Any]) -> list[str]:
    """新协议 manifest 必须声明四条可追溯数据流；旧格式只读兼容。"""
    if manifest.get("schema_version") != SCHEMA_VERSION:
        return []
    artifacts = _artifact_entries(manifest)
    errors: list[str] = []
    if not isinstance(manifest.get("source_type"), str) or manifest["source_type"] not in SOURCE_TYPES:
        errors.append("新协议缺少合法 manifest.source_type")
    if not isinstance(manifest.get("data_quality"), dict) or (
        not isinstance(manifest["data_quality"].get("status"), str)
        or manifest["data_quality"]["status"] not in QUALITY_STATUSES
    ):
        errors.append("新协议缺少合法 manifest.data_quality.status")
    for stream in sorted(STRICT_STREAMS):
        metadata = artifacts.get(stream)
        if not isinstance(metadata, dict):
            errors.append(f"新协议缺少 manifest.artifacts.{stream} 元数据")
            continue
        if metadata.get("path") in (None, ""):
            errors.append(f"新协议缺少 manifest.artifacts.{stream}.path")
        if metadata.get("path") != SERIES_FILES[stream]:
            errors.append(f"artifact.{stream}.path 必须指向标准数据流路径")
        axis = metadata.get("time_axis")
        if not isinstance(axis, dict):
            errors.append(f"新协议 artifact.{stream}.time_axis 必须声明 clock_domain/start/end")
        elif any(field not in axis for field in ("start", "end")):
            errors.append(f"新协议 artifact.{stream}.time_axis 缺少 start/end")
    return errors


def validate_version_consistency(
    manifest: Mapping[str, Any],
    *,
    parameters: Mapping[str, Any] | None = None,
    vehicle_profile: Mapping[str, Any] | None = None,
    firmware: Mapping[str, Any] | None = None,
) -> list[str]:
    """校验本轮实验的 schema/run/参数/车辆/固件版本绑定。"""
    errors: list[str] = []
    expected = {
        "parameter_version": manifest.get("parameter_version"),
        "vehicle_profile_version": manifest.get("vehicle_profile_version"),
        "firmware_version": manifest.get("firmware_version"),
    }
    for label, snapshot, field in (
        ("parameters", parameters, "parameter_version"),
        ("vehicle_profile", vehicle_profile, "vehicle_profile_version"),
        ("firmware", firmware, "firmware_version"),
    ):
        if manifest.get("schema_version") == SCHEMA_VERSION:
            if snapshot is None:
                errors.append(f"新协议缺少 {label} 快照")
                continue
            for required in (field, "run_id", "schema_version"):
                if required not in snapshot:
                    errors.append(f"新协议缺少 {label}.{required}")
            if snapshot.get("schema_version") != SCHEMA_VERSION:
                errors.append(f"{label}.schema_version 不一致")
        if snapshot and field in snapshot and snapshot[field] != expected[field]:
            errors.append(f"{label}.{field} 与 manifest.{field} 不一致")
        if snapshot and "run_id" in snapshot and snapshot["run_id"] != manifest.get("run_id"):
            errors.append(f"{label}.run_id 与 manifest.run_id 不一致")
    for name, metadata in _artifact_entries(manifest).items():
        if isinstance(metadata, dict):
            value = metadata.get("schema_version")
            if value is not None and value != manifest.get("schema_version", SCHEMA_VERSION):
                errors.append(f"artifact.{name}.schema_version 与 manifest 不一致")
            if "run_id" in metadata and metadata["run_id"] != manifest.get("run_id"):
                errors.append(f"artifact.{name}.run_id 与 manifest 不一致")
    return errors


def _validate_artifact_metadata(
    manifest: Mapping[str, Any], root: Path | None = None
) -> list[str]:
    errors: list[str] = []
    artifacts = manifest.get("artifacts")
    if artifacts is None:
        return errors
    if not isinstance(artifacts, dict):
        return ["manifest.artifacts 必须是对象"]
    for name, metadata in artifacts.items():
        if metadata in (None, ""):
            continue
        if isinstance(metadata, str):
            try:
                _safe_artifact_path(root or Path("."), metadata, str(name))
            except SchemaError as exc:
                errors.append(str(exc))
            continue  # Legacy path-only form remains readable.
        if not isinstance(metadata, dict):
            errors.append(f"manifest.artifacts.{name} 必须是路径或对象")
            continue
        path = metadata.get("path", metadata.get("file"))
        try:
            safe_path = _safe_artifact_path(root or Path("."), path, str(name))
            if safe_path is None:
                errors.append(f"artifact.{name}.path 必须是非空相对路径")
        except SchemaError as exc:
            errors.append(str(exc))
            safe_path = None
        for field in ("sha256", "size_bytes", "rows", "source", "units",
                      "rate", "time_axis", "coverage", "missing_semantics"):
            if field not in metadata:
                errors.append(f"缺少 manifest.artifacts.{name}.{field}")
        digest = metadata.get("sha256")
        if (
            not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest)
        ):
            errors.append(f"manifest.artifacts.{name}.sha256 必须是 64 位小写十六进制")
        for field in ("size_bytes", "rows"):
            if field in metadata and (
                type(metadata[field]) is not int or metadata[field] < 0
            ):
                errors.append(f"manifest.artifacts.{name}.{field} 必须是非负整数")
        if "coverage" in metadata:
            coverage = metadata["coverage"]
            if type(coverage) not in (int, float) or not math.isfinite(coverage) or not 0 <= coverage <= 1:
                errors.append(f"manifest.artifacts.{name}.coverage 必须在 [0, 1]")
        rate = metadata.get("rate")
        if isinstance(rate, dict):
            if "nominal_hz" not in rate and "nominal_period_s" not in rate:
                errors.append(f"manifest.artifacts.{name}.rate 缺少 nominal_hz 或 nominal_period_s")
            for field in ("nominal_hz", "nominal_period_s", "observed_count"):
                if field in rate and (
                    type(rate[field]) not in (int, float) or not math.isfinite(rate[field]) or rate[field] <= 0
                ):
                    errors.append(f"manifest.artifacts.{name}.rate.{field} 必须是正数")
        else:
            errors.append(f"manifest.artifacts.{name}.rate 必须是对象")
        source = metadata.get("source")
        if not isinstance(source, str) or source not in SOURCE_TYPES:
            errors.append(f"manifest.artifacts.{name}.source 必须是合法来源枚举")
        elif manifest.get("source_type") and source != manifest["source_type"]:
            errors.append(f"artifact.{name}.source 与 manifest.source_type 不一致")
        units = metadata.get("units")
        if not isinstance(units, dict) or not units or any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, str)
            or value.strip().lower() in {"", "unknown", "null", "none"}
            for key, value in units.items()
        ):
            errors.append(f"manifest.artifacts.{name}.units 必须是非空字符串映射")
        time_axis = metadata.get("time_axis")
        if isinstance(time_axis, str):
            if time_axis != "time":
                errors.append(f"manifest.artifacts.{name}.time_axis 字段无效")
        elif isinstance(time_axis, dict):
            if time_axis.get("field") != "time":
                errors.append(f"manifest.artifacts.{name}.time_axis.field 无效")
            if not isinstance(time_axis.get("clock_domain"), str) or not time_axis["clock_domain"].strip():
                errors.append(f"manifest.artifacts.{name}.time_axis.clock_domain 无效")
            for field in ("start", "end"):
                if field in time_axis:
                    try:
                        _finite(time_axis[field], f"artifact.{name}.time_axis.{field}")
                    except SchemaError as exc:
                        errors.append(str(exc))
        if isinstance(units, dict) and units.get("time") != "s":
            errors.append(f"artifact.{name}.units.time 必须是 s")
        if not isinstance(time_axis, (str, dict)):
            errors.append(f"manifest.artifacts.{name}.time_axis 必须是有效字段或对象")
        semantics = metadata.get("missing_semantics")
        if isinstance(semantics, str):
            semantics = [semantics]
        if not isinstance(semantics, list) or not semantics or any(
            not isinstance(item, str) or item not in MISSING_SEMANTICS for item in semantics
        ):
            errors.append(f"manifest.artifacts.{name}.missing_semantics 含非法值")
        if root is not None and safe_path is not None:
            artifact_path = safe_path
            if not artifact_path.exists():
                errors.append(f"artifact 文件不存在：{path}")
            elif not artifact_path.is_file():
                errors.append(f"artifact.{name} 不是文件")
            elif artifact_path.is_file():
                if isinstance(metadata.get("size_bytes"), int):
                    actual_size = artifact_path.stat().st_size
                    if actual_size != metadata["size_bytes"]:
                        errors.append(f"artifact.{name} size_bytes 不匹配")
                if isinstance(digest, str) and _SHA256_RE.fullmatch(digest):
                    actual = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
                    if actual != digest:
                        errors.append(f"artifact.{name} sha256 不匹配")
                if isinstance(metadata.get("rows"), int) and artifact_path.suffix == ".csv":
                    actual_rows = len(read_csv(artifact_path))
                    if actual_rows != metadata["rows"]:
                        errors.append(f"artifact.{name} rows 不匹配")
    return errors


def validate_manifest(manifest: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in REQUIRED_MANIFEST:
        if field not in manifest or manifest[field] in ("", None):
            errors.append(f"缺少 manifest.{field}")
    if "data_quality" in manifest and not isinstance(manifest["data_quality"], dict):
        errors.append("manifest.data_quality 必须是对象")
    if "schema_version" in manifest and manifest["schema_version"] != SCHEMA_VERSION:
        errors.append(f"不支持的 manifest.schema_version：{manifest['schema_version']}")
    if "source_type" in manifest and (
        not isinstance(manifest["source_type"], str) or manifest["source_type"] not in SOURCE_TYPES
    ):
        errors.append(f"非法 manifest.source_type：{manifest['source_type']}")
    quality = manifest.get("data_quality")
    if isinstance(quality, dict) and "status" in quality:
        if not isinstance(quality["status"], str) or quality["status"] not in QUALITY_STATUSES:
            errors.append(f"非法 manifest.data_quality.status：{quality['status']}")
    errors.extend(_validate_artifact_metadata(manifest))
    return errors


def validate_time_axis(
    rows: Iterable[dict[str, Any]],
    name: str,
    *,
    expected_period_s: float | None = None,
    tolerance_s: float = 1e-6,
) -> dict[str, Any]:
    """校验单调时间轴，并报告重复、间隔和覆盖统计。"""
    rows = list(rows)
    errors: list[str] = []
    if expected_period_s is not None:
        expected_period_s = _finite(expected_period_s, "expected_period_s")
        if expected_period_s <= 0:
            raise SchemaError("expected_period_s 必须为正数")
    if not rows:
        return {"errors": [f"{name} 为空"], "intervals_s": [], "coverage": 0.0,
                "time_start": None, "time_end": None}
    if "time" not in rows[0]:
        return {"errors": [f"{name} 缺少 time"], "intervals_s": [], "coverage": 0.0,
                "time_start": None, "time_end": None}
    previous = None
    times: list[float] = []
    for index, row in enumerate(rows):
        try:
            current = _finite(row.get("time"), f"{name}[{index}].time")
        except SchemaError as exc:
            errors.append(str(exc))
            continue
        if previous is not None and current < previous:
            errors.append(f"{name}[{index}].time 倒退")
        if previous is not None and current == previous:
            errors.append(f"{name}[{index}].time 重复")
        times.append(current)
        previous = current
    intervals = [b - a for a, b in zip(times, times[1:]) if b > a]
    if expected_period_s is not None and intervals:
        bad = [value for value in intervals if abs(value - expected_period_s) > tolerance_s]
        if bad:
            errors.append(
                f"{name} 采样间隔不符合期望 {expected_period_s:g}s："
                f"{len(bad)}/{len(intervals)}"
            )
    return {
        "errors": errors,
        "intervals_s": intervals,
        "interval_mean_s": mean(intervals) if intervals else None,
        "interval_min_s": min(intervals) if intervals else None,
        "interval_max_s": max(intervals) if intervals else None,
        "coverage": (min(1.0, len(times) / (round((max(times) - min(times)) /
                     expected_period_s) + 1)) if times and expected_period_s
                     else None),
        "time_start": times[0] if times else None,
        "time_end": times[-1] if times else None,
    }


def validate_series(
    rows: Iterable[dict[str, Any]],
    name: str,
    *,
    expected_period_s: float | None = None,
    tolerance_s: float = 1e-6,
) -> list[str]:
    return validate_time_axis(
        rows, name, expected_period_s=expected_period_s, tolerance_s=tolerance_s
    )["errors"]


def validate_marker_quality(
    rows: Iterable[Mapping[str, Any]],
    *,
    status_field: str = "detection_status",
    confidence_field: str = "confidence",
    valid_statuses: Iterable[str] = ("detected", "tracked", "manual"),
    min_confidence: float = 0.35,
    min_detection_ratio: float = 0.8,
) -> dict[str, Any]:
    """检查 marker/轨迹检测状态与置信度；返回可直接作为质量门的结果。"""
    rows = list(rows)
    for label, value in (("min_confidence", min_confidence),
                         ("min_detection_ratio", min_detection_ratio)):
        if not 0 <= _finite(value, label) <= 1:
            raise SchemaError(f"{label} 必须在 [0, 1]")
    accepted = {str(item).lower() for item in valid_statuses}
    errors: list[str] = []
    valid_count = 0
    confidence_values: list[float] = []
    for index, row in enumerate(rows):
        status = str(row.get(status_field, "")).lower()
        try:
            confidence = _optional_finite(
                row.get(confidence_field), f"marker[{index}].confidence"
            )
        except SchemaError as exc:
            errors.append(str(exc))
            confidence = None
        if confidence is None:
            errors.append(f"marker[{index}].confidence 缺失或无效")
        elif not 0 <= confidence <= 1:
            errors.append(f"marker[{index}].confidence 超出 [0, 1]")
        elif status in accepted and confidence >= min_confidence:
            valid_count += 1
        elif status in accepted:
            errors.append(f"marker[{index}] 置信度低于 {min_confidence:g}")
        if confidence is not None and 0 <= confidence <= 1:
            confidence_values.append(confidence)
    ratio = valid_count / len(rows) if rows else 0.0
    if not rows:
        errors.append("marker 为空")
    elif ratio < min_detection_ratio:
        errors.append(f"marker 有效检测率 {ratio:.3f} 低于 {min_detection_ratio:.3f}")
    return {
        "valid": not errors,
        "block_optimizer": bool(errors),
        "errors": errors,
        "samples": len(rows),
        "valid_samples": valid_count,
        "detected_ratio": ratio,
        "confidence_mean": mean(confidence_values) if confidence_values else None,
    }


validate_marker_detection_quality = validate_marker_quality


def validate_run(run_dir: str | Path) -> dict[str, Any]:
    root = Path(run_dir)
    errors: list[str] = []
    def safe_path(relative: str) -> Path | None:
        try:
            return _safe_artifact_path(root, relative, relative)
        except SchemaError as exc:
            errors.append(str(exc))
            return None

    manifest_path = safe_path("manifest.json")
    if manifest_path is None or not manifest_path.is_file():
        errors.append("缺少可安全读取的 manifest.json")
        gate = {"status": "blocked", "block_optimizer": True, "reasons": errors}
        return {"valid": False, "errors": errors, "files": [], "optimizer_gate": gate,
                "quality": {"status": "blocked", "block_optimizer": True}}
    manifest = load_json(manifest_path)
    errors.extend(validate_manifest(manifest))
    errors.extend(item for item in _validate_artifact_metadata(manifest, root)
                  if item not in errors)
    snapshots: dict[str, dict[str, Any] | None] = {}
    for key, relative in (
        ("parameters", "parameters.json"),
        ("vehicle_profile", "vehicle-profile.json"),
        ("firmware", "firmware.json"),
    ):
        path = safe_path(relative)
        if path is not None and path.is_file():
            value = load_json(path)
            snapshots[key] = value
    version_errors = validate_version_consistency(manifest, **snapshots)
    strict_blockers = _strict_protocol_errors(manifest)
    if manifest.get("schema_version") == SCHEMA_VERSION:
        strict_missing = [item for item in version_errors if item.startswith("新协议缺少 ")]
        strict_blockers.extend(strict_missing)
        version_errors = [item for item in version_errors if item not in strict_missing]
    errors.extend(version_errors)
    warnings = [
        f"建议补充 manifest.{field}"
        for field in RECOMMENDED_MANIFEST
        if field not in manifest or manifest[field] in ("", None)
    ]
    files: list[str] = []
    series: dict[str, list[dict[str, str]]] = {}
    time_quality: dict[str, dict[str, Any]] = {}
    for name, relative in SERIES_FILES.items():
        path = safe_path(relative)
        if path is not None and path.is_file():
            files.append(relative)
            series[name] = read_csv(path)
            artifact = _artifact_entries(manifest).get(name)
            artifact = artifact if isinstance(artifact, dict) else {}
            rate = artifact.get("rate", {})
            expected_period = rate.get("nominal_period_s") if isinstance(rate, dict) else None
            if expected_period is None and isinstance(rate, dict):
                hz = rate.get("nominal_hz")
                if type(hz) in (int, float) and math.isfinite(hz) and hz > 0:
                    expected_period = 1.0 / hz
            if type(expected_period) not in (int, float) or not math.isfinite(expected_period) or expected_period <= 0:
                expected_period = None
            time_quality[name] = validate_time_axis(
                series[name], name, expected_period_s=expected_period
            )
            errors.extend(time_quality[name]["errors"])
    overhead_rows = series.get("overhead", [])
    has_marker_fields = overhead_rows and "detection_status" in overhead_rows[0]
    marker_quality = validate_marker_quality(overhead_rows) if has_marker_fields else None
    if marker_quality and not marker_quality["valid"]:
        errors.extend(f"overhead.{item}" for item in marker_quality["errors"])
    if not files:
        errors.append("没有可分析的 telemetry/vision/imu/overhead 数据")
    missing_series = [
        name for name, relative in SERIES_FILES.items()
        if not (root / relative).exists()
    ]
    if missing_series:
        warnings.append(f"未提供可选数据流：{', '.join(missing_series)}")
    # Cross-stream checks use only observable CSV time axes and declared rates.
    if len(time_quality) >= 2:
        starts = {name: value["time_start"] for name, value in time_quality.items()
                  if value["time_start"] is not None}
        ends = {name: value["time_end"] for name, value in time_quality.items()
                if value["time_end"] is not None}
        if starts and max(starts.values()) - min(starts.values()) > 0.5:
            errors.append("跨流起始时间偏移超过 0.5s")
        if ends and max(ends.values()) - min(ends.values()) > 0.5:
            errors.append("跨流结束时间偏移超过 0.5s")
    for name, quality in time_quality.items():
        metadata = _artifact_entries(manifest).get(name)
        metadata = metadata if isinstance(metadata, dict) else {}
        rate = metadata.get("rate", {})
        expected = rate.get("nominal_period_s") if isinstance(rate, dict) else None
        if expected is None and isinstance(rate, dict):
            hz = rate.get("nominal_hz")
            if type(hz) in (int, float) and math.isfinite(hz) and hz > 0:
                expected = 1.0 / hz
        if type(expected) in (int, float) and math.isfinite(expected) and expected > 0 and any(
            interval > expected * 1.5 for interval in quality["intervals_s"]
        ):
            errors.append(f"{name} 存在采样频率缺口")
        declared_coverage = metadata.get("coverage")
        if isinstance(declared_coverage, (int, float)) and declared_coverage < 1.0:
            errors.append(f"{name} coverage 截断：{declared_coverage:g}")
        axis = metadata.get("time_axis")
        if isinstance(axis, dict) and quality["time_start"] is not None:
            for label, actual in (("start", quality["time_start"]), ("end", quality["time_end"])):
                if label in axis:
                    try:
                        declared = _finite(axis[label], f"{name}.{label}")
                        if abs(declared - actual) > 1e-6:
                            errors.append(f"{name} time_axis.{label} 与数据不一致")
                    except SchemaError as exc:
                        errors.append(str(exc))
    data_quality = manifest.get("data_quality")
    quality_status = data_quality.get("status") if isinstance(data_quality, dict) else None
    blockers = list(errors) + strict_blockers
    run_status = manifest.get("status")
    if isinstance(run_status, str) and run_status.lower() in FAILED_RUN_STATUSES:
        # 失败轮次仍保留在历史记录和候选排名中，但不能作为下一次搜索的基线。
        blockers.append(
            f"manifest.status={run_status}：失败实验只能用于历史分析，不能作为优化基线"
        )
    if isinstance(quality_status, str) and quality_status in {"partial", "low_confidence", "invalid", "blocked"}:
        blockers.append(f"manifest.data_quality.status={quality_status}")
    is_legacy = manifest.get("schema_version") != SCHEMA_VERSION
    if is_legacy:
        blockers.append("legacy manifest 只允许读取，不允许优化")
    errors = list(dict.fromkeys(errors))
    blockers = list(dict.fromkeys(blockers))
    optimizer_gate = {
        "block_optimizer": bool(blockers),
        "status": "blocked" if blockers else (quality_status or "complete"),
        "reasons": blockers,
    }
    # Legacy manifests stay structurally compatible; new protocol failures are
    # still explicit through optimizer_gate and errors.
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "missing_series": missing_series,
        "files": files,
        "manifest": _public_manifest(manifest),
        "row_counts": {key: len(value) for key, value in series.items()},
        "schema_version": manifest.get("schema_version", SCHEMA_VERSION),
        "quality": {
            "status": quality_status or ("invalid" if errors else "complete"),
            "block_optimizer": bool(blockers),
            "time_axes": time_quality,
            "marker": marker_quality,
        },
        "optimizer_gate": optimizer_gate,
    }
