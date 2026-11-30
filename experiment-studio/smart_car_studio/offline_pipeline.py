"""Mac 离线实验闭环编排器。

输入是一个已经存在的实验目录，输出是同目录下可审计的 Agent 会话和
下一轮计划。真实设备、网络、烧录和参数写入在此模块中没有实现入口。
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

from .agent_runtime import audit_agent_session, run_agent_for_directory
from .metrics import compute_metrics
from .report import build_report
from .schemas import validate_run, write_json
from .virtual_data.search import run_virtual_search


class OfflinePipelineError(ValueError):
    """离线闭环输入或输出不符合协议。"""


def _authority() -> dict[str, Any]:
    return {
        "offline_only": True,
        "real_vehicle_action_allowed": False,
        "network_access": "disabled",
        "human_review_required": True,
    }


def run_offline_pipeline(
    run_dir: str | Path,
    *,
    optimizer_result: dict[str, Any] | None = None,
    sandbox_result: dict[str, Any] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """运行一轮完整的离线分析闭环。"""

    root = Path(run_dir)
    if not root.is_dir():
        raise OfflinePipelineError(f"实验目录不存在：{root}")
    validation = validate_run(root)
    metrics = compute_metrics(root) if validation.get("files") else {}
    report = build_report(root)
    report["validation"] = validation
    report["metrics"] = metrics

    session = run_agent_for_directory(
        root,
        optimizer_result=optimizer_result,
        sandbox_result=sandbox_result,
    )
    # The first decision is deliberately made before the optimizer is called.
    # This preserves the Agent's three-layer gate: data/trajectory/sensor
    # diagnosis decides whether a fixed-structure search is justified.
    virtual_optimizer_result = optimizer_result
    if virtual_optimizer_result is None:
        request = session.get("decision", {}).get("optimizer_request")
        if (
            validation.get("valid")
            and not validation.get("optimizer_gate", {}).get("block_optimizer", True)
            and isinstance(request, dict)
        ):
            try:
                virtual_optimizer_result = run_virtual_search(root, request)
            except (ValueError, OSError, TypeError) as exc:
                virtual_optimizer_result = {
                    "schema_version": "smart-car-offline/v1",
                    "record_type": "VirtualOptimizerResult",
                    "status": "failed",
                    "basis": "synthetic_verified",
                    "error": f"{type(exc).__name__}: {exc}",
                    "ranked_candidates": [],
                    "authority": _authority(),
                }
    if virtual_optimizer_result is not None and optimizer_result is None:
        session = run_agent_for_directory(
            root,
            optimizer_result=virtual_optimizer_result,
            sandbox_result=sandbox_result,
        )
    audit_errors = audit_agent_session(session)
    if audit_errors:
        raise OfflinePipelineError("Agent 会话权限审计失败：" + "；".join(audit_errors))

    decision = session.get("decision", {})
    result = {
        "schema_version": "smart-car-offline-pipeline/v1",
        "record_type": "OfflinePipelineResult",
        "run_id": report.get("run_id"),
        "validation": validation,
        "metrics": metrics,
        "report": report,
        "agent_session": session,
        "decision": decision,
        "optimizer_result": virtual_optimizer_result,
        "audit": {
            "passed": True,
            "errors": [],
            "ground_truth_used": False,
        },
        "authority": _authority(),
        # A blocked optimizer gate does not prevent an offline diagnostic
        # report from being produced. It only prevents candidate search.
        "result_status": (
            "blocked"
            if not validation.get("valid", False)
            else "offline_plan_ready"
        ),
    }
    if persist:
        write_json(root / "metrics.json", metrics)
        write_json(root / "agent-session.json", session)
        write_json(root / "analysis-report.json", report)
        if virtual_optimizer_result is not None:
            write_json(root / "optimizer-result.json", virtual_optimizer_result)
        write_json(root / "offline-pipeline.json", result)
    return result


def run_offline_history(
    run_dirs: Iterable[str | Path],
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """按给定顺序分析多轮实验，保留失败轮次和每轮独立审计。"""

    rounds: list[dict[str, Any]] = []
    for run_dir in run_dirs:
        rounds.append(run_offline_pipeline(run_dir, persist=persist))
    return {
        "schema_version": "smart-car-offline-pipeline/v1",
        "record_type": "OfflineHistory",
        "round_count": len(rounds),
        "rounds": rounds,
        "authority": _authority(),
        "all_ground_truth_used": any(
            item.get("audit", {}).get("ground_truth_used", True)
            for item in rounds
        ),
    }


def load_pipeline_result(run_dir: str | Path) -> dict[str, Any]:
    path = Path(run_dir) / "offline-pipeline.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OfflinePipelineError(f"无法读取离线闭环结果：{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise OfflinePipelineError("离线闭环结果顶层必须是对象")
    return deepcopy(value)
