"""沙盒结果审查。

沙盒只提供仿真依据。该模块负责把仿真支持、矛盾和不可判定状态显式化，
不会把仿真排名升级为实车结论。
"""

from __future__ import annotations

import math
from typing import Any


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def review_sandbox(
    run_report: dict[str, Any],
    sandbox_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not sandbox_result:
        return {
            "status": "unavailable",
            "basis": "none",
            "decision_weight": "none",
            "supports": [],
            "contradicts": [],
            "missing": ["sandbox_result"],
            "reason": "当前没有提供沙盒候选或对照结果",
            "real_vehicle_validation": False,
        }

    basis = str(sandbox_result.get("basis", "simulation_only"))
    if basis != "simulation_only":
        basis = "simulation_only"
    if sandbox_result.get("pid_mapping_allowed") is False:
        runs = sandbox_result.get("runs")
        comparisons = sandbox_result.get("comparison")
        if not isinstance(runs, list) or not isinstance(comparisons, list) or len(runs) < 2:
            return {
                "status": "inconclusive", "basis": basis, "decision_weight": "none",
                "supports": [], "contradicts": [], "missing": ["完整的沙盒原生对照"],
                "reason": "沙盒原生扰动结果不完整", "real_vehicle_validation": False,
                "candidate_verified": False,
            }
        return {
            "status": "sensitivity_only",
            "basis": basis,
            "decision_weight": "qualitative_only",
            "supports": [],
            "contradicts": [],
            "missing": ["工作台与沙盒 PID 数值映射", "实车模型校准"],
            "reason": "实际运行了 Rapier/Three 原生扰动对照；只能检视趋势，不能验证工作台候选数值",
            "scenarios": comparisons,
            "real_vehicle_validation": False,
            "candidate_verified": False,
            "track_mapping": sandbox_result.get("track_mapping"),
        }
    baseline = sandbox_result.get("baseline_metrics")
    candidate = sandbox_result.get("candidate_metrics")
    holdout = sandbox_result.get("holdout_metrics")
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        return {
            "status": "inconclusive",
            "basis": basis,
            "decision_weight": "low",
            "supports": [],
            "contradicts": [],
            "missing": ["baseline_metrics", "candidate_metrics"],
            "reason": "缺少可比较的基线或候选指标",
            "real_vehicle_validation": False,
        }

    supports: list[str] = []
    contradicts: list[str] = []
    for metric, direction in (
        ("lateral_error_rms", "decrease"),
        ("speed_error_rms", "decrease"),
        ("completion_rate", "increase"),
        ("saturation_ratio", "decrease"),
    ):
        before = _number(baseline.get(metric))
        after = _number(candidate.get(metric))
        if before is None or after is None:
            continue
        improved = after < before if direction == "decrease" else after > before
        label = f"{metric}: {before:g} -> {after:g}"
        (supports if improved else contradicts).append(label)

    model_error = _number(sandbox_result.get("model_error"))
    holdout_available = isinstance(holdout, dict) and bool(holdout)
    if contradicts and not supports:
        status = "contradictory"
    elif supports and (holdout_available or model_error is not None):
        status = "supportive"
    else:
        status = "inconclusive"

    warnings = [
        "仿真结果只能用于候选筛选和敏感性分析",
        "没有实车留出验证，不能证明因果或真实最优",
    ]
    if not holdout_available:
        warnings.append("缺少沙盒留出场景，存在过拟合风险")
    if model_error is not None:
        warnings.append(f"模型误差摘要={model_error:g}")
    return {
        "status": status,
        "basis": basis,
        "decision_weight": "low" if status != "supportive" else "supporting_only",
        "supports": supports,
        "contradicts": contradicts,
        "missing": [] if holdout_available else ["holdout_metrics"],
        "reason": "；".join(warnings),
        "real_vehicle_validation": False,
        "track_id": run_report.get("manifest", {}).get("track_id"),
        "candidate_id": sandbox_result.get("candidate_id"),
    }
