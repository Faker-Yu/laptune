from __future__ import annotations

from typing import Any

from .decision import make_decision


def _report(
    name: str,
    *,
    status: str = "completed",
    missing_data: list[str] | None = None,
    missing_series: list[str] | None = None,
    **metrics: Any,
) -> dict[str, Any]:
    return {
        "case_id": name,
        "validation": {"valid": not missing_data},
        "metrics": {
            "status": status,
            "lateral_error_rms": 0.02,
            "speed_error_rms": 0.03,
            "visual_valid_ratio": 1.0,
            "saturation_ratio": 0.02,
            **metrics,
        },
        "data_quality": {"synthetic": True, "time_sync": "known"},
        "missing_data": missing_data or [],
        "missing_series": missing_series or [],
        "evidence": [{"type": "synthetic_case", "case_id": name}],
        "parameter_snapshot": {"steering.kp": 1.2, "steering.kd": 0.1},
        "control_structure": "steering_pd_v1",
        "random_seed": 42,
    }


def desktop_cases() -> list[dict[str, Any]]:
    """Construct deterministic cases for the Agent decision contract.

    These are diagnostic fixtures, not claims about real-car behavior.
    Each case tests a gate or a common competing explanation.
    """
    return [
        _report("straight-line-weave", lateral_error_rms=0.12, visual_valid_ratio=1.0),
        _report("corner-understeer", lateral_error_rms=0.18, saturation_ratio=0.42),
        _report("corner-exit-overshoot", lateral_error_rms=0.14, saturation_ratio=0.28),
        _report("left-right-asymmetry", lateral_error_rms=0.10, speed_error_mean=0.12),
        _report("wheel-speed-mismatch", lateral_error_rms=0.08, speed_error_rms=0.21),
        _report("vision-loss", visual_valid_ratio=0.61, missing_series=[]),
        _report("overhead-occlusion", missing_series=["overhead"]),
        _report("time-skew", missing_data=["telemetry[12].time 与 vision 对齐残差过大"]),
        _report("encoder-missing", missing_series=["telemetry"]),
        _report("imu-bias", missing_series=["imu"]),
        _report("steering-saturation", saturation_ratio=0.72),
        _report("truncated-log", missing_data=["telemetry 为空"], status="failed"),
        _report("low-speed-pass-high-speed-fail", lateral_error_rms=0.16, speed_error_rms=0.18),
        _report("sim-real-mismatch", missing_data=["仿真与历史实测误差超出阈值"]),
        _report("optimizer-out-of-bounds", missing_data=["候选违反参数边界"]),
        _report("clean-fixed-structure", lateral_error_rms=0.02, saturation_ratio=0.02),
        _report("failed-run-kept", status="failed", lateral_error_rms=0.22),
        _report("camera-installation-suspect", visual_valid_ratio=0.86),
        _report("mechanical-drag-suspect", speed_error_mean=-0.24, speed_error_rms=0.22),
        _report("data-complete-but-uncertain", missing_series=["imu"], visual_valid_ratio=0.99),
    ]


def evaluate_desktop_cases() -> list[dict[str, Any]]:
    results = []
    for case in desktop_cases():
        decision = make_decision(case)
        action_type = decision["recommended_action"]["type"]
        legacy_action = {
            "blocked_pending_data": "NEED_DATA",
            "request_optimizer": "OPTIMIZE_FIXED_STRUCTURE",
        }.get(action_type, action_type)
        results.append({
            "case_id": case["case_id"],
            "recommended_action": legacy_action,
            "primary_hypothesis": decision["primary_hypothesis"],
            "has_alternatives": bool(decision["alternative_hypotheses"]),
            "has_rollback": bool(decision["rollback_config"]),
            "decision": decision,
        })
    return results
