"""在公开合成实验上执行固定控制结构的参数搜索。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..optimizer import propose
from ..optimizer_protocol import MetricConstraint, ObjectiveSpec, SearchConstraints
from ..schemas import load_json, validate_run
from .evaluator import (
    VirtualEvaluationError,
    apply_tuning_parameters,
    evaluate_candidate_factory,
    flatten_tuning_parameters,
    public_model_assumption,
)


def _parameter_request(
    snapshot: dict[str, Any],
    request: dict[str, Any],
) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    baseline = flatten_tuning_parameters(snapshot)
    specs = request.get("parameters", [])
    if not isinstance(specs, list) or not specs:
        raise VirtualEvaluationError("优化请求没有参数范围")
    bounds: dict[str, tuple[float, float]] = {}
    for item in specs:
        if not isinstance(item, dict):
            raise VirtualEvaluationError("优化请求包含无效参数项")
        name = item.get("name")
        pair = item.get("range")
        if not isinstance(name, str) or name not in baseline:
            raise VirtualEvaluationError(f"优化请求参数不在公开快照中：{name}")
        if name in bounds:
            raise VirtualEvaluationError(f"重复批准参数：{name}")
        if not isinstance(pair, list) or len(pair) != 2:
            raise VirtualEvaluationError(f"优化请求缺少参数范围：{name}")
        try:
            low, high = float(pair[0]), float(pair[1])
        except (TypeError, ValueError, OverflowError) as exc:
            raise VirtualEvaluationError(f"参数范围无效：{name}") from exc
        if not all(math.isfinite(value) for value in (low, high)) or low > high or not low <= baseline[name] <= high:
            raise VirtualEvaluationError(f"参数范围不包含基线：{name}")
        bounds[name] = (low, high)
    return {name: baseline[name] for name in bounds}, bounds


def _max_deltas(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
) -> dict[str, float]:
    # 单轮允许变化量取搜索范围的 40%，避免一次候选跳离当前基线。
    return {
        name: min(
            abs(high - low) * 0.4,
            max(abs(baseline[name]) * 0.25, abs(high - low) * 0.1),
        )
        for name, (low, high) in bounds.items()
    }


def run_virtual_search(
    run_dir: str | Path,
    request: dict[str, Any],
    *,
    count: int | None = None,
    local_rounds: int = 1,
    holdout_seeds: tuple[int, ...] = (101, 202, 303, 404, 505),
) -> dict[str, Any]:
    """执行一轮可审计的虚拟候选搜索。

    该函数只在质量门通过、请求声明固定结构时运行。输出可直接交给
    ``review_optimizer``，但不会自动修改任何实验或车辆配置。
    """

    root = Path(run_dir)
    validation = validate_run(root)
    if not validation.get("valid", False):
        raise VirtualEvaluationError("数据质量门未通过，禁止启动优化器")
    if validation.get("optimizer_gate", {}).get("block_optimizer", True):
        reasons = validation.get("optimizer_gate", {}).get("reasons", [])
        detail = "；".join(str(item) for item in reasons[:3])
        raise VirtualEvaluationError(
            "优化基线质量门未通过，禁止启动优化器"
            + (f"：{detail}" if detail else "")
        )
    if not isinstance(request, dict) or not request.get("enabled"):
        raise VirtualEvaluationError("优化请求未启用")
    fixed_structure = request.get("fixed_structure")
    if not isinstance(fixed_structure, str) or not fixed_structure.strip():
        raise VirtualEvaluationError("优化请求必须声明固定控制结构")
    snapshot = load_json(root / "parameters.json")
    baseline, bounds = _parameter_request(snapshot, request)
    budget = int(count if count is not None else request.get("budget", 24))
    if budget < 1 or budget > 128:
        raise VirtualEvaluationError("虚拟搜索预算必须在 1 到 128 之间")
    manifest = load_json(root / "manifest.json")
    public_model_assumption(manifest)
    if fixed_structure != manifest.get("control_structure"):
        raise VirtualEvaluationError("固定控制结构与公开实验不一致")
    seed = manifest.get("random_seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise VirtualEvaluationError("实验缺少整数 random_seed")

    evaluator = evaluate_candidate_factory(
        root, holdout_seeds=holdout_seeds, approved_names=frozenset(bounds)
    )
    objectives = (
        ObjectiveSpec("lateral_error_rms", weight=10.0),
        ObjectiveSpec("speed_error_rms", weight=3.0),
        ObjectiveSpec("saturation_ratio", weight=2.0),
        ObjectiveSpec("completion_rate", direction="maximize", weight=25.0),
    )
    result = propose(
        baseline,
        bounds,
        evaluator,
        seed=seed,
        count=budget,
        local_rounds=max(0, int(local_rounds)),
        objectives=objectives,
        constraints=SearchConstraints(
            fixed_structure=fixed_structure,
            baseline_structure=fixed_structure,
            max_parameter_delta=_max_deltas(baseline, bounds),
            metric_constraints=(
                MetricConstraint("completion_rate", ">=", 0.0),
            ),
            require_completed=False,
        ),
        failure_penalty=100.0,
        search_id=f"virtual-{root.name}-{seed}",
        return_result=True,
    )
    baseline_metrics = dict(next(
        item.metrics for item in result.candidates if item.source == "baseline"
    ))
    full_baseline = flatten_tuning_parameters(snapshot)
    candidates = []
    for item in result.candidates:
        value = item.to_dict()
        # The search state contains only approved coordinates. The reviewer
        # receives the complete snapshot and checks all others are unchanged.
        value["searched_parameters"] = dict(value["parameters"])
        full = {**full_baseline, **value["searched_parameters"]}
        value["parameters"] = full
        value["full_parameters"] = full
        value["parameter_snapshot"] = apply_tuning_parameters(snapshot, full)
        value["predicted_metrics"] = dict(value.get("metrics") or {})
        value["evidence_type"] = "synthetic_model_assumption"
        candidates.append(value)
    ranked = candidates
    return {
        "schema_version": "smart-car-offline/v1",
        "record_type": "VirtualOptimizerResult",
        "status": result.status,
        "basis": "synthetic_model_assumption",
        "public_model_assumption": manifest["public_model_assumption"],
        "evaluation_scope": "declared_model_same_fault_counterfactual_only",
        "excluded_claims": ["original_run_revalidation", "real_vehicle_validation", "hidden_truth_fitting"],
        "run_id": manifest.get("run_id"),
        "fixed_structure": fixed_structure,
        "budget": budget,
        "local_rounds": max(0, int(local_rounds)),
        "seed": seed,
        "holdout_seeds": list(holdout_seeds),
        "baseline_parameters": baseline,
        "full_baseline_parameters": full_baseline,
        "approved_parameter_names": list(bounds),
        "baseline_metrics": baseline_metrics,
        "ranked_candidates": ranked,
        "candidate_count": len(ranked),
        "failed_candidate_count": sum(1 for item in ranked if item.get("failed")),
        "search_state": result.state.to_dict(),
        "uncertainty": {
            "source": "fixed-seed-holdout-synthetic-runs",
            "real_vehicle_validation": False,
        },
        "authority": {
            "offline_only": True,
            "real_vehicle_action_allowed": False,
            "human_review_required": True,
            "network_access": "disabled",
        },
    }
