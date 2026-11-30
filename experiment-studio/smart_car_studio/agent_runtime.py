"""离线 Agent 运行时边界与三层编排。

这个模块不是 LLM runtime，也不连接车辆。它为 Codex/未来模型调用提供
可审计的程序视图；视图的字段声明不构成子 Agent 文件权限隔离。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .agent_flow import build_agent_plan
from .report import build_report
from .schemas import validate_run


OFFLINE_AUTHORITY = {
    "offline_only": True,
    "real_vehicle_action_allowed": False,
    "network_access": "disabled",
    "human_review_required": True,
}


class AgentRuntimeError(ValueError):
    """离线 Agent 输入分层或权限审计失败。"""


def _public_report(report: dict[str, Any]) -> dict[str, Any]:
    """复制报告并显式移除隐藏测试真值。"""

    value = deepcopy(report)
    forbidden = {
        "ground_truth",
        "ground_truth.json",
        "hidden_labels",
        "true_faults",
        "true_trajectory",
    }

    def scrub(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                key: scrub(item)
                for key, item in node.items()
                if str(key) not in forbidden
            }
        if isinstance(node, list):
            return [scrub(item) for item in node]
        return node

    return scrub(value)


def _authority(stage: str) -> dict[str, Any]:
    return {
        **OFFLINE_AUTHORITY,
        "stage": stage,
        "scope": "offline_analysis_only",
    }


def _trajectory_view(report: dict[str, Any]) -> dict[str, Any]:
    metrics = report.get("metrics")
    if not isinstance(metrics, dict):
        metrics = {}
    trajectory_metrics = {
        key: metrics.get(key)
        for key in (
            "lateral_error_rms",
            "lateral_error_samples",
            "overhead_samples",
            "elapsed_s",
            "stop_reason",
            "status",
        )
        if key in metrics
    }
    return {
        "schema_version": "smart-car-offline-agent/v1",
        "stage": "trajectory",
        "run_id": report.get("run_id"),
        "track_id": report.get("manifest", {}).get("track_id"),
        "trajectory_layer_status": report.get("trajectory_layer_status", "unavailable"),
        "metrics": trajectory_metrics,
        "trajectory": report.get("trajectory", []),
        "allowed_inputs": ["overhead/trajectory.csv", "overhead/trajectory.json", "metrics"],
        "forbidden_inputs": [
            "telemetry.csv",
            "vision.csv",
            "imu.csv",
            "optimizer_result",
            "sandbox_result",
            "ground-truth.json",
        ],
        "authority": _authority("trajectory"),
    }


def _sensor_view(report: dict[str, Any], trajectory_stage: dict[str, Any]) -> dict[str, Any]:
    value = _public_report(report)
    value.pop("decision", None)
    return {
        "schema_version": "smart-car-offline-agent/v1",
        "stage": "sensor_control",
        "run_id": report.get("run_id"),
        "trajectory_stage": trajectory_stage,
        "validation": value.get("validation", {}),
        "metrics": value.get("metrics", {}),
        "data_quality": value.get("data_quality", {}),
        "parameter_snapshot": value.get("parameter_snapshot"),
        "firmware_snapshot": value.get("firmware_snapshot"),
        "vehicle_profile": value.get("vehicle_profile"),
        "allowed_inputs": [
            "manifest.json",
            "telemetry.csv",
            "vision.csv",
            "imu.csv",
            "overhead/trajectory.csv",
            "parameters.json",
            "vehicle-profile.json",
            "firmware.json",
        ],
        "forbidden_inputs": [
            "optimizer_result",
            "sandbox_result",
            "ground-truth.json",
        ],
        "authority": _authority("sensor_control"),
    }


def _decision_view(
    report: dict[str, Any],
    sensor_stage: dict[str, Any],
    *,
    optimizer_result: dict[str, Any] | None,
    sandbox_result: dict[str, Any] | None,
) -> dict[str, Any]:
    plan = build_agent_plan(
        _public_report(report),
        optimizer_result=optimizer_result,
        sandbox_result=sandbox_result,
    )
    return {
        "schema_version": "smart-car-offline-agent/v1",
        "stage": "decision",
        "run_id": report.get("run_id"),
        "sensor_stage": sensor_stage,
        "plan": plan,
        "optimizer_input_allowed": bool(plan.get("optimizer_request")),
        "sandbox_input_allowed": True,
        "forbidden_inputs": ["ground-truth.json"],
        "authority": _authority("decision"),
    }


def run_agent_stages(
    run_report: dict[str, Any],
    *,
    optimizer_result: dict[str, Any] | None = None,
    sandbox_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """运行三层离线 Agent 流程并返回可保存的审计记录。"""

    report = _public_report(run_report)
    trajectory = _trajectory_view(report)
    sensor = _sensor_view(report, trajectory)
    decision = _decision_view(
        report,
        sensor,
        optimizer_result=optimizer_result,
        sandbox_result=sandbox_result,
    )
    return {
        "schema_version": "smart-car-offline-agent/v1",
        "record_type": "AgentSession",
        "run_id": report.get("run_id"),
        "stages": [trajectory, sensor, decision],
        "decision": decision["plan"],
        "authority": _authority("session"),
        "ground_truth_access": False,
    }


def run_agent_for_directory(
    run_dir: str | Path,
    *,
    optimizer_result: dict[str, Any] | None = None,
    sandbox_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从实验目录读取公开数据并运行三层 Agent。"""

    validation = validate_run(run_dir)
    report = build_report(run_dir)
    report["validation"] = validation
    return run_agent_stages(
        report,
        optimizer_result=optimizer_result,
        sandbox_result=sandbox_result,
    )


def audit_agent_session(session: dict[str, Any]) -> list[str]:
    """返回权限和分层违规；空列表表示通过。"""

    errors: list[str] = []
    if session.get("ground_truth_access") is not False:
        errors.append("AgentSession 必须声明 ground_truth_access=false")
    authority = session.get("authority", {})
    for key, expected in OFFLINE_AUTHORITY.items():
        if authority.get(key) != expected:
            errors.append(f"权限字段 {key} 不满足离线策略")
    stages = session.get("stages", [])
    if not isinstance(stages, list) or len(stages) != 3:
        errors.append("AgentSession 必须包含 trajectory/sensor_control/decision 三层")
        return errors
    if stages[0].get("stage") != "trajectory":
        errors.append("第一层必须是 trajectory")
    if any(item in stages[0].get("allowed_inputs", []) for item in ("telemetry.csv", "imu.csv")):
        errors.append("第一层不得读取车载传感器")
    if any(item in stages[0].get("allowed_inputs", []) for item in ("optimizer_result", "sandbox_result")):
        errors.append("第一层不得读取优化器或沙盒结果")
    if "ground-truth.json" in stages[0].get("allowed_inputs", []):
        errors.append("第一层不得读取隐藏真值")
    if "ground-truth.json" in stages[1].get("allowed_inputs", []):
        errors.append("第二层不得读取隐藏真值")
    if "ground-truth.json" in stages[2].get("allowed_inputs", []):
        errors.append("第三层不得读取隐藏真值")
    plan = session.get("decision", {})
    plan_authority = plan.get("authority", {}) if isinstance(plan, dict) else {}
    if plan_authority.get("real_vehicle_action_allowed") is not False:
        errors.append("决策结果不得开放真实车辆动作")
    if plan_authority.get("offline_only") is not True:
        errors.append("决策结果必须保持 offline_only=true")
    return errors
