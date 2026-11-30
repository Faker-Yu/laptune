"""离线 Agent 编排层。

把规则诊断、知识引用、优化器审查、沙盒审查和下一轮实验单串起来。
这里仍是确定性的离线流程；Codex/LLM 负责解释和取舍，不获得真实设备权限。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .decision import make_decision
from .knowledge import select_references
from .sandbox_review import review_sandbox


def _within(value: Any, bounds: list[Any]) -> bool:
    try:
        number = float(value)
        low, high = float(bounds[0]), float(bounds[1])
    except (TypeError, ValueError, IndexError):
        return False
    return low <= number <= high


def review_optimizer(
    request: dict[str, Any] | None,
    optimizer_result: dict[str, Any] | None,
) -> dict[str, Any]:
    if request is None:
        return {
            "status": "not_requested",
            "accepted_candidates": [],
            "rejected_candidates": [],
            "reason": "当前诊断未通过优化器调用门",
        }
    if not optimizer_result:
        return {
            "status": "awaiting_result",
            "accepted_candidates": [],
            "rejected_candidates": [],
            "reason": "已生成固定结构搜索请求，但尚未提供优化器结果",
        }
    bounds = {
        item.get("name"): item.get("range")
        for item in request.get("parameters", [])
        if isinstance(item, dict)
    }
    baseline = request.get("baseline_parameters", {})
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    candidates = optimizer_result.get("ranked_candidates", optimizer_result.get("candidates", []))
    if not isinstance(candidates, list):
        candidates = []
    for index, item in enumerate(candidates):
        if not isinstance(item, dict):
            rejected.append({"index": index, "reason": "候选不是对象"})
            continue
        params = item.get("parameters", item.get("params", {}))
        if not isinstance(params, dict) or not params:
            rejected.append({"index": index, "reason": "缺少完整参数快照"})
            continue
        if item.get("failed") is True or item.get("feasible") is False:
            rejected.append({
                "index": index, "parameters": deepcopy(params),
                "reason": "候选失败或不满足硬约束，保留排名记录但不能接受",
            })
            continue
        if item.get("source") == "baseline":
            rejected.append({
                "index": index, "parameters": deepcopy(params),
                "reason": "基线仅用于对照，不是新候选",
            })
            continue
        failures = []
        missing = [name for name in bounds if name not in params]
        unknown = [
            name for name, value in params.items()
            if name not in bounds and (
                name not in baseline or
                not isinstance(value, (int, float)) or isinstance(value, bool) or
                abs(value - baseline[name]) > 1e-9
            )
        ]
        if baseline:
            missing.extend(name for name in baseline if name not in params and name not in missing)
        if missing:
            failures.append(f"缺少参数：{', '.join(map(str, missing))}")
        if unknown:
            failures.append(f"存在未请求参数：{', '.join(map(str, unknown))}")
        failures.extend(
            str(name)
            for name, value in params.items()
            if name in bounds
            and (
                not isinstance(bounds[name], list)
                or not _within(value, bounds[name])
            )
        )
        if failures:
            rejected.append({
                "index": index,
                "parameters": deepcopy(params),
                "reason": "参数快照不完整、包含未知字段或越界：" + "；".join(failures),
            })
            continue
        accepted.append({
            "rank": len(accepted) + 1,
            "parameters": deepcopy(params),
            "predicted_metrics": deepcopy(item.get("predicted_metrics", {})),
            "uncertainty": deepcopy(item.get("uncertainty", {})),
            "constraint_violations": deepcopy(item.get("constraint_violations", [])),
            "source": "optimizer",
            "requires_human_review": True,
        })
    return {
        "status": "ready_for_review" if accepted else "no_acceptable_candidate",
        "accepted_candidates": accepted,
        "rejected_candidates": rejected,
        "reason": (
            "候选只通过了格式和边界审查，仍需沙盒/历史对照和人工复核"
            if accepted else "没有候选同时满足完整快照和参数边界"
        ),
    }


def _next_experiment(
    report: dict[str, Any],
    decision: dict[str, Any],
    optimizer_review: dict[str, Any],
    sandbox_review: dict[str, Any],
) -> dict[str, Any]:
    action = decision["recommended_action"]
    action_type = action["type"]
    if action_type == "request_optimizer" and optimizer_review["accepted_candidates"]:
        stage = "candidate_review"
        purpose = "审查固定控制结构内的候选，并准备相同场景的离线复测"
        changed = ["候选参数快照中的允许字段"]
        candidates = optimizer_review["accepted_candidates"][:3]
        expected = "候选应在固定结构、相同场景和相同种子下改善目标指标"
    elif action_type == "request_optimizer":
        stage = "optimizer_pending"
        purpose = "先获得优化器候选，再进行边界、沙盒和历史对照审查"
        changed = []
        candidates = []
        expected = "优化器输出完整候选、预测指标、不确定性和约束状态"
    elif action_type == "blocked_pending_data":
        stage = "data_repair"
        purpose = "补齐当前动作所依赖的数据、版本、单位或时间信息"
        changed = []
        candidates = []
        expected = "缺失字段补齐后，报告状态能够从 BLOCKED/NEED_DATA 重新评估"
    else:
        stage = "disambiguation"
        purpose = action.get("objective", "用最小实验区分竞争假设")
        changed = action.get("variables", [])
        candidates = []
        expected = "主假设与替代假设在至少一个可计算指标上出现可区分变化"

    return {
        "experiment_id": f"offline-next-{report.get('run_id', 'unknown')}",
        "stage": stage,
        "purpose": purpose,
        "fixed_variables": action.get("keep_fixed", []),
        "changed_variables": changed,
        "candidate_parameters": candidates,
        "required_channels": [
            "manifest",
            "parameter_snapshot",
            "metrics",
            "data_quality",
        ],
        "metrics": [
            "completion_status",
            "lateral_error_rms",
            "speed_error_rms",
            "saturation_ratio",
            "data_quality",
        ],
        "expected_observation": expected,
        "sandbox_status": sandbox_review["status"],
        "stop_conditions": decision["stop_conditions"],
        "rollback_config": decision["rollback_config"],
        "basis": {
            "theory_and_experience_are_guidance": True,
            "optimizer_review": optimizer_review["status"],
            "sandbox_review": sandbox_review["status"],
        },
        "status": "offline_plan_only",
        "human_review_required": True,
    }


def build_agent_plan(
    run_report: dict[str, Any],
    *,
    sandbox_result: dict[str, Any] | None = None,
    optimizer_result: dict[str, Any] | None = None,
    knowledge_root: str | None = None,
) -> dict[str, Any]:
    """执行 DATA_CHECK -> TRAJECTORY -> SENSOR_CONTROL -> EXPERIMENT... 流程。"""

    source = deepcopy(run_report)
    decision = make_decision(source)
    references = select_references(source, decision, root=knowledge_root)
    optimizer_review = review_optimizer(decision.get("optimizer_request"), optimizer_result)
    sandbox = review_sandbox(source, sandbox_result)

    decision["references"] = references
    decision["optimizer_review"] = optimizer_review
    decision["sandbox_review"] = sandbox
    decision["next_experiment"] = _next_experiment(
        source, decision, optimizer_review, sandbox,
    )
    decision["pipeline"] = [
        "DATA_CHECK",
        "TRAJECTORY",
        "SENSOR_CONTROL",
        "EXPERIMENT",
        "OPTIMIZER_OPTIONAL",
        "CANDIDATE_REVIEW",
        "SANDBOX_REVIEW",
        "ARCHIVE",
    ]
    decision["authority"] = {
        "real_vehicle_action_allowed": False,
        "requires_human_review": True,
        "offline_only": True,
    }
    return decision
