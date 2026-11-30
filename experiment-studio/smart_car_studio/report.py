from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .agent_flow import build_agent_plan
from .metrics import compute_metrics
from .schemas import load_json, validate_run, write_json


def _artifact_error(field: str, reason: str, impact: str) -> dict[str, str]:
    return {
        "field": field,
        "reason": reason,
        "impact": impact,
        "workaround": "补齐文件后重新生成报告，不使用当前报告启动优化",
        "blocking_decision": "禁止接受候选或修改控制结构",
    }


def _optional_json(root: Path, name: str) -> tuple[dict[str, Any] | None, str | None]:
    path = root / name
    if not path.exists():
        return None, f"缺少 {name}"
    try:
        return load_json(path), None
    except ValueError as exc:
        return None, str(exc)


def _control_structure(
    manifest: dict[str, Any],
    parameters: dict[str, Any] | None,
    firmware: dict[str, Any] | None,
) -> str | None:
    for source in (manifest, parameters or {}, firmware or {}):
        value = source.get("control_structure")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def build_report(run_dir: str | Path) -> dict[str, Any]:
    root = Path(run_dir)
    validation = validate_run(run_dir)
    manifest = validation.get("manifest", {})
    metrics = compute_metrics(run_dir) if validation["files"] else {}

    parameters, parameters_error = _optional_json(root, "parameters.json")
    vehicle_profile, vehicle_error = _optional_json(root, "vehicle-profile.json")
    firmware, firmware_error = _optional_json(root, "firmware.json")

    missing_data: list[Any] = list(validation["errors"])
    if parameters_error:
        missing_data.append(_artifact_error(
            "parameters.json",
            parameters_error,
            "无法确认当前参数快照、参数边界和回滚版本",
        ))
    if vehicle_error:
        missing_data.append(_artifact_error(
            "vehicle-profile.json",
            vehicle_error,
            "无法确认仿真或历史实验使用的车辆配置",
        ))
    if firmware_error:
        missing_data.append(_artifact_error(
            "firmware.json",
            firmware_error,
            "无法确认当前控制结构和固件实现版本",
        ))

    if parameters and parameters.get("parameter_version") != manifest.get("parameter_version"):
        missing_data.append(_artifact_error(
            "parameters.json.parameter_version",
            "参数快照版本与 manifest.parameter_version 不一致",
            "回滚对象不确定，禁止继续优化",
        ))
    if vehicle_profile and (
        vehicle_profile.get("vehicle_profile_version")
        != manifest.get("vehicle_profile_version")
    ):
        missing_data.append(_artifact_error(
            "vehicle-profile.json.vehicle_profile_version",
            "车辆配置版本与 manifest.vehicle_profile_version 不一致",
            "无法确认仿真和实验指标对应的车辆配置",
        ))

    control_structure = _control_structure(manifest, parameters, firmware)
    report = {
        "version": 1,
        "schema_version": "smart-car-offline/v1",
        "record_type": "RunAnalysis",
        "run_id": manifest.get("run_id"),
        "run_ids": [manifest["run_id"]] if manifest.get("run_id") else [],
        "created_at": manifest.get("created_at") or manifest.get("timestamp"),
        "parameter_version": manifest.get("parameter_version"),
        "vehicle_profile_version": manifest.get("vehicle_profile_version"),
        "firmware_version": manifest.get("firmware_version"),
        "control_structure": control_structure,
        "random_seed": manifest.get("random_seed"),
        "manifest": manifest,
        "validation": validation,
        "metrics": metrics,
        "data_quality": manifest.get("data_quality", {}),
        "missing_data": missing_data,
        "data_warnings": validation.get("warnings", []),
        "missing_series": validation.get("missing_series", []),
        "evidence": [{"type": "local_artifact", "path": item} for item in validation["files"]],
        "parameter_snapshot": parameters or manifest.get("parameter_snapshot"),
        "vehicle_profile": vehicle_profile,
        "firmware_snapshot": firmware,
        "restore_files": ["parameters.json"] if parameters else [],
        "trajectory_layer_status": (
            "available"
            if "overhead/trajectory.csv" in validation.get("files", [])
            else "unavailable"
        ),
    }
    report["decision"] = build_agent_plan(report)
    return report


def save_report(run_dir: str | Path) -> Path:
    path = Path(run_dir) / "analysis-report.json"
    write_json(path, build_report(run_dir))
    return path
