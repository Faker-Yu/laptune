from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


DIAGNOSIS_LEVELS = {
    "data_quality",
    "trajectory",
    "sensor_control",
    "parameter_search",
    "structure_candidate",
    "blocked",
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _hypothesis(identifier: str, statement: str, category: str, **kwargs: Any) -> dict[str, Any]:
    return {
        "id": identifier,
        "statement": statement,
        "category": category,
        "prior": kwargs.get("prior", "offline_observation"),
        "supporting_evidence": kwargs.get("supporting", []),
        "contradicting_evidence": kwargs.get("contradicting", []),
        "confidence": max(0.0, min(1.0, float(kwargs.get("confidence", 0.35)))),
        "status": kwargs.get("status", "to_be_tested"),
    }


def _missing(field: str, reason: str) -> dict[str, str]:
    return {
        "field": field,
        "reason": reason,
        "impact": "无法确认本轮数据是否足以支持因果判断",
        "workaround": "保留原始记录，补齐对应文件或字段后重算指标",
        "blocking_decision": "禁止直接接受参数候选或修改控制结构",
    }


def _action(action_type: str, objective: str, **kwargs: Any) -> dict[str, Any]:
    return {
        "type": action_type,
        "priority": kwargs.get("priority", "high"),
        "objective": objective,
        "scope": "offline_only",
        "variables": kwargs.get("variables", []),
        "keep_fixed": kwargs.get("keep_fixed", []),
        "reason": kwargs.get("reason", ""),
    }


def _evidence(report: dict[str, Any], observations: list[str]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in report.get("evidence", []):
        if isinstance(item, dict):
            value = dict(item)
            value.setdefault("quality", "offline_observed")
            value.setdefault("supports", [])
            value.setdefault("weakens", [])
            result.append(value)
        else:
            result.append({
                "source": "run_report",
                "observation": str(item),
                "measurement": None,
                "unit": None,
                "quality": "offline_observed",
                "supports": [],
                "weakens": [],
            })
    result.extend({
        "source": "computed_metrics",
        "observation": item,
        "measurement": None,
        "unit": "unspecified",
        "quality": "offline_verified",
        "supports": [],
        "weakens": [],
    } for item in observations)
    return result


def _knowledge_layers(
    report: dict[str, Any],
    primary: dict[str, Any],
    alternatives: list[dict[str, Any]],
) -> dict[str, list[Any]]:
    """Keep reference roles separate from observed facts and hypotheses."""

    references = report.get("references") or []
    layers: dict[str, list[Any]] = {
        "theory": [],
        "experience": [],
        "vehicle_fact": [],
        "hypothesis": [],
        "simulation_result": [],
    }
    for item in references:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", ""))
        if role == "theory_guidance":
            layers["theory"].append(dict(item))
        elif role == "experience_guidance":
            layers["experience"].append(dict(item))
        elif role in {"vehicle_fact", "observed_evidence"}:
            layers["vehicle_fact"].append(dict(item))
        elif role == "simulation_result":
            layers["simulation_result"].append(dict(item))
    for hypothesis in [primary, *alternatives]:
        if isinstance(hypothesis, dict):
            layers["hypothesis"].append({
                "id": hypothesis.get("id"),
                "statement": hypothesis.get("statement"),
                "category": hypothesis.get("category"),
                "status": hypothesis.get("status"),
                "confidence": hypothesis.get("confidence"),
            })
    manifest = report.get("manifest") or {}
    for key in ("run_id", "track_id", "scenario_id", "parameter_version",
                "vehicle_profile_version", "firmware_version",
                "control_structure", "random_seed"):
        if key in manifest and manifest.get(key) is not None:
            layers["vehicle_fact"].append({
                "field": key,
                "value": manifest.get(key),
                "source": "manifest",
                "authority": "offline_observed",
            })
    sandbox = report.get("sandbox_result")
    if isinstance(sandbox, dict):
        layers["simulation_result"].append({
            "source": "sandbox_result",
            "basis": sandbox.get("basis", "simulation_only"),
            "status": sandbox.get("status", "provided"),
        })
    return layers


def _manifest_context(report: dict[str, Any]) -> dict[str, Any]:
    """Merge report and validation contexts without trusting one nesting shape."""
    context: dict[str, Any] = {}
    for candidate in (
        report,
        report.get("manifest"),
        report.get("validation", {}).get("manifest"),
    ):
        if isinstance(candidate, dict):
            context.update(candidate)
    return context


def _parameter_snapshot(report: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    for candidate in (
        report.get("parameter_snapshot"),
        report.get("parameters"),
        context.get("parameter_snapshot"),
    ):
        if isinstance(candidate, dict):
            return candidate
    return {}


def _control_structure(report: dict[str, Any], context: dict[str, Any],
                       snapshot: dict[str, Any]) -> str | None:
    candidates = [
        report.get("control_structure"),
        context.get("control_structure"),
        snapshot.get("control_structure"),
        report.get("firmware_snapshot", {}).get("control_structure")
        if isinstance(report.get("firmware_snapshot"), dict) else None,
    ]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _numeric_parameter_specs(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    excluded = {
        "schema_version",
        "record_type",
        "parameter_version",
        "control_structure",
        "source",
    }
    units = snapshot.get("parameter_units", {})
    if not isinstance(units, dict):
        units = {}
    specs: list[dict[str, Any]] = []

    def visit(node: dict[str, Any], prefix: str = "") -> None:
        for name, value in node.items():
            if name in excluded or name == "parameter_units" or isinstance(value, bool):
                continue
            full_name = f"{prefix}.{name}" if prefix else str(name)
            if isinstance(value, dict):
                # Geometry, sensor dimensions and timing are model context in
                # the first search stage, not tuning variables.
                if full_name.split(".", 1)[0] in {"vehicle", "sensor", "periods_s"}:
                    continue
                visit(value, full_name)
                continue
            if not isinstance(value, (int, float)):
                continue
            if full_name.split(".", 1)[0] not in {"speed", "steering"}:
                continue
            if value > 0:
                low, high = value * 0.5, value * 1.5
            elif value < 0:
                low, high = value * 1.5, value * 0.5
            else:
                low, high = -1.0, 1.0
            specs.append({
                "name": full_name,
                "range": [float(low), float(high)],
                "unit": str(units.get(full_name, units.get(name, "unspecified"))),
            })

    visit(snapshot)
    return specs


def _rollback(report: dict[str, Any]) -> dict[str, Any]:
    manifest = _manifest_context(report)
    parameter_version = (
        report.get("parameter_version")
        or manifest.get("parameter_version")
        or (report.get("parameter_snapshot") or {}).get("parameter_version")
    )
    vehicle_version = (
        report.get("vehicle_profile_version")
        or manifest.get("vehicle_profile_version")
        or (report.get("vehicle_profile") or {}).get("vehicle_profile_version")
    )
    restore_files = report.get("restore_files")
    if not isinstance(restore_files, list):
        restore_files = ["parameters.json"] if parameter_version else []
    return {
        "baseline_parameter_version": parameter_version,
        "baseline_vehicle_profile_version": vehicle_version,
        "restore_files": [str(item) for item in restore_files],
        "reason": "候选仅限离线分析，未经过人工审核不得写入车辆",
        "human_review_required": True,
    }


def make_decision(run_report: dict[str, Any]) -> dict[str, Any]:
    """生成确定性的、可审计的离线诊断记录，不授予真实车辆操作权限。"""
    metrics = dict(run_report.get("metrics") or {})
    context = _manifest_context(run_report)
    snapshot = _parameter_snapshot(run_report, context)
    missing_raw = list(run_report.get("missing_data") or [])
    missing_series = list(run_report.get("missing_series") or [])
    run_id = run_report.get("run_id") or context.get("run_id")
    observations: list[str] = []
    alternatives: list[dict[str, Any]] = []
    missing_data = [
        dict(item) if isinstance(item, dict) else _missing("validation", str(item))
        for item in missing_raw
    ]
    missing_data.extend(_missing(series, f"未提供 {series} 数据流") for series in missing_series)

    if metrics.get("lateral_error_rms") is not None:
        observations.append(f"俯拍横向误差 RMS={metrics['lateral_error_rms']}")
    if metrics.get("visual_valid_ratio") is not None and metrics["visual_valid_ratio"] < 0.95:
        observations.append(f"车载视觉有效率={metrics['visual_valid_ratio']}")
        alternatives.extend([
            _hypothesis("H2", "摄像头、阈值或安装条件导致视觉输入不稳定", "vision", confidence=0.45),
            _hypothesis("H3", "日志丢帧或时间错位造成视觉有效率被低估", "data", confidence=0.30),
        ])
    if metrics.get("saturation_ratio") is not None and metrics["saturation_ratio"] > 0.2:
        observations.append(f"控制输出饱和比例={metrics['saturation_ratio']}")
        alternatives.extend([
            _hypothesis("H4", "目标速度或执行器能力不足导致输出受限", "hardware", confidence=0.35),
            _hypothesis("H5", "增益、单位或限幅实现不一致导致控制量过大", "implementation", confidence=0.35),
        ])

    validation = run_report.get("validation") or {}
    if validation.get("valid") is False:
        missing_data.append(_missing(
            "validation.valid",
            "实验校验未通过，不能用当前指标覆盖数据质量错误",
        ))
    status = metrics.get("status", "unknown")
    if missing_data:
        diagnosis_level = "blocked" if not observations else "data_quality"
        primary = _hypothesis(
            "H0",
            "数据不完整，当前不具备安全数值优化条件",
            "data",
            prior="protocol_gate",
            supporting=["存在必需文件、字段或数据流缺失"],
            confidence=0.95,
            status="blocking",
        )
        action = _action("blocked_pending_data", "补齐或确认缺失数据对当前判断的影响",
                         reason="数据质量门控未通过")
        optimizer_request = None
    elif status not in {"completed", "unknown"}:
        diagnosis_level = "sensor_control"
        primary = _hypothesis(
            "H1",
            "本轮未完成，需要按失败时刻和保护触发点设计区分实验",
            "unknown",
            supporting=["实验状态不是 completed"],
            confidence=0.55,
        )
        action = _action("run_disambiguation_experiment",
                         "区分失败来自视觉、执行器、控制参数还是赛道条件",
                         reason="失败实验必须保留并先解释停止原因")
        optimizer_request = None
    elif alternatives:
        diagnosis_level = "sensor_control"
        primary = alternatives.pop(0)
        action = _action(
            "run_disambiguation_experiment",
            "用最小实验区分主假设与替代假设",
            variables=[{"name": "primary_factor", "values": ["baseline", "bounded_change"]}],
            keep_fixed=["track_id", "scenario_id", "vehicle_profile_version"],
            reason="当前存在输入、执行器或实现层面的竞争解释",
        )
        optimizer_request = None
    else:
        structure = _control_structure(run_report, context, snapshot)
        parameter_specs = _numeric_parameter_specs(snapshot)
        seed = run_report.get("random_seed", context.get("random_seed"))
        if not isinstance(seed, int) or isinstance(seed, bool):
            seed = None
        optimizer_ready = bool(structure and parameter_specs and seed is not None)
        diagnosis_level = "parameter_search"
        if optimizer_ready:
            primary = _hypothesis(
                "H1",
                "当前离线数据未暴露明显输入或保护异常，可在固定控制结构内进行小预算搜索",
                "parameter",
                supporting=["必需数据已提供", "未观察到明显视觉失效或持续饱和"],
                confidence=0.40,
            )
            action = _action(
                "request_optimizer",
                "在固定控制结构和明确边界内搜索参数候选",
                priority="medium",
                reason="优化器只搜索数值，不判断硬件或控制结构问题",
            )
            optimizer_request = {
                "enabled": True,
                "objective": "minimize tracking error under completion constraint",
                "fixed_structure": structure,
                "parameters": parameter_specs,
                "constraints": [
                    "parameter_delta_per_round must be bounded",
                    "failed_runs must remain in ranking",
                    "real_vehicle_action_allowed=false",
                ],
                "budget": 24,
                "seed": seed,
                "include_failed_runs": True,
                "requested_output": [
                    "ranked_candidates",
                    "predicted_metrics",
                    "uncertainty",
                    "constraint_violations",
                ],
            }
        else:
            diagnosis_level = "blocked"
            reasons = []
            if not structure:
                reasons.append("未声明 control_structure")
            if not parameter_specs:
                reasons.append("parameter_snapshot 没有可搜索的数值参数")
            if seed is None:
                reasons.append("缺少整数 random_seed")
            missing_data.extend(_missing(
                "optimizer.prerequisites",
                "；".join(reasons),
            ) for _ in [0])
            primary = _hypothesis(
                "H0",
                "控制结构、参数快照或随机种子不完整，当前不能安全启动参数搜索",
                "data",
                prior="optimizer_gate",
                supporting=reasons,
                confidence=0.95,
                status="blocking",
            )
            action = _action(
                "blocked_pending_data",
                "补齐固定控制结构、参数快照和随机种子后再生成优化候选",
                reason="优化器前置条件未满足",
            )
            optimizer_request = None

    if not alternatives:
        alternatives = [_hypothesis(
            "H2",
            "记录或时间对齐问题造成当前现象，而非控制参数本身",
            "data",
            contradicting=["当前没有足够的对齐残差证据"],
            confidence=0.25,
        )]
    expected_change: list[dict[str, Any]] = []
    if action["type"] == "request_optimizer":
        expected_change.append({
            "metric": "lateral_error_rms",
            "baseline": metrics.get("lateral_error_rms"),
            "expected": None,
            "tolerance": None,
            "direction": "decrease",
            "basis": "unverified_hypothesis",
            "verification": "在相同赛道、车况和随机种子下复测",
        })

    return {
        "schema_version": "smart-car-offline/v1",
        "record_type": "DiagnosisReport",
        "report_id": run_report.get("report_id") or f"diagnosis-{uuid4().hex[:12]}",
        "run_ids": list(run_report.get("run_ids") or ([run_id] if run_id else [])),
        "created_at": run_report.get("created_at") or _now(),
        "diagnosis_level": diagnosis_level if diagnosis_level in DIAGNOSIS_LEVELS else "blocked",
        "trajectory_layer_status": run_report.get("trajectory_layer_status", "unavailable"),
        "primary_hypothesis": primary,
        "alternative_hypotheses": alternatives,
        "evidence": _evidence(run_report, observations),
        "missing_data": missing_data,
        "recommended_action": action,
        "optimizer_request": optimizer_request,
        "candidate_parameters": [],
        "expected_change": expected_change,
        "stop_conditions": [
            "数据完整率低于阈值时停止并标记 blocked",
            "视觉或轨迹置信度过低时停止并保留原始数据",
            "输出持续饱和时停止候选",
            "候选违反参数边界时拒绝候选",
            "结果不可重复时回滚到基线",
        ],
        "rollback_config": _rollback(run_report),
        "confidence_basis": {
            "observed": observations,
            "inferred": [primary["statement"]],
            "proposed": [action["objective"]],
            "uncertainty": [
                "该记录由离线规则生成，不是统计置信区间",
                "没有实车验证，不得把仿真或经验当作因果证明",
            ],
        },
        "references": list(run_report.get("references") or []),
        "knowledge_layers": _knowledge_layers(
            run_report, primary, alternatives,
        ),
        "authority": {
            "real_vehicle_action_allowed": False,
            "requires_human_review": True,
        },
    }
