"""Validate model claims against the exact handoff supplied to a role."""

from __future__ import annotations

import math
from typing import Any


class EvidenceContractError(ValueError):
    pass


_SOURCES = {
    "trajectory": {
        "overhead": ("overhead", "rows"),
        "marker_detections": ("marker_detections", "rows"),
        "overhead_metrics": ("overhead_metrics",),
        "marker_quality": ("marker_quality",),
        "overhead_time_quality": ("overhead_time_quality",),
    },
    "control": {
        "telemetry": ("sensor_streams", "telemetry", "rows"),
        "vision": ("sensor_streams", "vision", "rows"),
        "imu": ("sensor_streams", "imu", "rows"),
        "metrics": ("metrics",),
        "data_quality": ("data_quality",),
        "parameter_snapshot": ("parameter_snapshot",),
        "firmware_snapshot": ("firmware_snapshot",),
        "vehicle_profile": ("vehicle_profile",),
        "parameter_comparison": ("parameter_comparison",),
    },
    "candidate": {
        "optimizer_result": ("optimizer_result",),
        "optimizer_request": ("optimizer_request",),
        "deterministic_candidate_review": ("deterministic_candidate_review",),
        "baseline_parameter_snapshot": ("baseline_parameter_snapshot",),
        "sandbox_review": ("sandbox_review",),
    },
    "safety": {
        "trajectory_observation": ("trajectory_observation",),
        "control_diagnosis": ("control_diagnosis",),
        "candidate_review": ("candidate_review",),
        "deterministic_plan": ("deterministic_plan",),
        "sandbox_review": ("sandbox_review",),
    },
}


def _text(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise EvidenceContractError(f"{label} 不能为空")


def _field(node: Any, path: str) -> Any:
    _text(path, "证据字段")
    for key in path.split("."):
        if key.startswith("_") or not isinstance(node, dict) or key not in node:
            raise EvidenceContractError(f"证据字段不存在：{path}")
        node = node[key]
    return node


def _same(actual: Any, claimed: Any) -> bool:
    if isinstance(actual, (int, float)) and isinstance(claimed, (int, float)):
        return math.isfinite(float(claimed)) and math.isclose(
            float(actual), float(claimed), rel_tol=1e-6, abs_tol=1e-8
        )
    return str(actual) == str(claimed)


def _evidence(stage: str, material: dict[str, Any], items: Any, label: str,
              *, required: bool) -> None:
    if not isinstance(items, list) or (required and not items):
        raise EvidenceContractError(f"{label} 必须是非空证据列表")
    for item in items:
        if not isinstance(item, dict):
            raise EvidenceContractError(f"{label} 必须逐项定位")
        source = item.get("source")
        if source not in _SOURCES[stage]:
            raise EvidenceContractError(f"{stage} 层不能引用 {source}")
        node: Any = material
        for key in _SOURCES[stage][source]:
            if not isinstance(node, dict) or key not in node:
                raise EvidenceContractError(f"交接材料不存在证据源 {source}")
            node = node[key]
        if isinstance(node, list):
            row = item.get("row")
            if isinstance(row, bool) or not isinstance(row, int) or not 0 <= row < len(node):
                raise EvidenceContractError(f"{source} 行号无效")
            node = node[row]
        elif "row" in item:
            raise EvidenceContractError(f"{source} 不是行序列")
        value = _field(node, item.get("field"))
        if "value" in item and not _same(value, item["value"]):
            raise EvidenceContractError(f"{source}.{item['field']} 的引述值与交接数据不符")
        _text(item.get("interpretation"), "证据解释")


def _references(material: dict[str, Any], items: Any) -> None:
    available = {
        item["id"]: item for item in material.get("reference_material", [])
    }
    if not isinstance(items, list) or not items:
        raise EvidenceContractError("至少需要一条理论或经验章节引用")
    roles = set()
    for item in items:
        if not isinstance(item, dict) or item.get("id") not in available:
            raise EvidenceContractError("知识引用 ID 不在本层交接材料中")
        entry = available[item["id"]]
        if not any(section["line"] == item.get("line")
                   for section in entry["sections"]):
            raise EvidenceContractError(f"知识引用章节不存在：{item['id']}")
        _text(item.get("application"), "引用如何用于当前判断")
        _text(item.get("applicability"), "引用适用条件")
        _text(item.get("limitation"), "引用迁移限制")
        roles.add(entry["role"])
    if not {"theory_guidance", "experience_guidance"} <= roles:
        raise EvidenceContractError("需要分别引用理论与经验，不能用其中一类替代另一类")


def validate_analysis(stage: str, material: dict[str, Any],
                      analysis: dict[str, Any]) -> None:
    if stage not in _SOURCES or not isinstance(analysis, dict):
        raise EvidenceContractError("分析阶段或正文无效")
    _text(analysis.get("judgment"), "本层判断")
    hypothesis = analysis.get("primary_hypothesis")
    if not isinstance(hypothesis, dict):
        raise EvidenceContractError("主假设需包含 statement 和证据")
    _text(hypothesis.get("statement"), "主假设")
    _evidence(stage, material, hypothesis.get("supporting_evidence"),
              "主假设支持证据", required=True)
    counter = hypothesis.get("contradicting_evidence")
    _evidence(stage, material, counter, "主假设反证", required=False)
    if not counter:
        _text(hypothesis.get("no_counterevidence_reason"), "反证缺失说明")
    alternatives = analysis.get("alternative_hypotheses")
    if not isinstance(alternatives, list) or not alternatives:
        raise EvidenceContractError("至少保留一个替代原因")
    for alternative in alternatives:
        if not isinstance(alternative, dict):
            raise EvidenceContractError("替代原因必须是对象")
        _text(alternative.get("statement"), "替代原因")
        _text(alternative.get("distinguishing_prediction"), "替代原因的区分预测")
    if not isinstance(analysis.get("missing_data"), list):
        raise EvidenceContractError("必须声明缺失数据列表（可为空）")
    experiment = analysis.get("distinguishing_experiment")
    if not isinstance(experiment, dict):
        raise EvidenceContractError("缺少最小区分实验")
    for key in ("change", "fixed", "expected", "stop"):
        _text(experiment.get(key), f"区分实验.{key}")
    _references(material, analysis.get("references"))

    if stage == "trajectory":
        observations = analysis.get("observations")
        if not isinstance(observations, list) or not observations:
            raise EvidenceContractError("俯拍层缺少可定位的观察")
        for observation in observations:
            if not isinstance(observation, dict):
                raise EvidenceContractError("观察必须包含 statement/evidence")
            _text(observation.get("statement"), "俯拍观察")
            _evidence(stage, material, observation.get("evidence"), "俯拍观察证据", required=True)
    elif stage == "control":
        if analysis.get("category") not in {
            "data", "hardware", "calibration", "vision", "implementation",
            "parameter", "structure",
        }:
            raise EvidenceContractError("控制诊断类别无效")
        _evidence(stage, material, analysis.get("evidence"), "控制层证据", required=True)
        if analysis["category"] == "parameter":
            approval = analysis.get("optimizer_approval")
            if not isinstance(approval, dict) or not isinstance(approval.get("approved"), bool):
                raise EvidenceContractError("参数诊断必须明确是否批准优化器")
            _text(approval.get("reason"), "参数搜索批准理由")
            if approval["approved"]:
                _text(approval.get("fixed_structure"), "已批准的固定结构")
                if not isinstance(approval.get("parameters"), list) or not approval["parameters"]:
                    raise EvidenceContractError("必须明确批准的参数名")
        elif analysis.get("optimizer_approval", {}).get("approved") is True:
            raise EvidenceContractError("非参数问题不得批准优化器")
    elif stage == "candidate":
        for key in ("accepted_candidates", "rejected_candidates"):
            if not isinstance(analysis.get(key), list):
                raise EvidenceContractError(f"{key} 必须是列表")
        _text(analysis.get("reason"), "候选审查理由")
    else:
        for key in ("verdict", "recommended_action"):
            _text(analysis.get(key), key)
        if analysis["recommended_action"] not in {
            "collect_data", "inspect_hardware", "tune_parameters", "compare_structure",
        }:
            raise EvidenceContractError("解决层动作类别不合法")
        category = material.get("control_diagnosis", {}).get("category")
        if analysis["recommended_action"] == "tune_parameters" and category != "parameter":
            raise EvidenceContractError("非参数问题禁止进入数值调参")
        if analysis["recommended_action"] == "tune_parameters" and material.get("candidate_review") is None:
            raise EvidenceContractError("未经过候选审查，不能提出调参动作")
        if not isinstance(analysis.get("issues"), list):
            raise EvidenceContractError("安全问题必须是列表")
        for key in ("next_experiment", "rollback_config"):
            if not isinstance(analysis.get(key), dict) or not analysis[key]:
                raise EvidenceContractError(f"{key} 必须是非空对象")
        if not isinstance(analysis.get("stop_conditions"), list) or not analysis["stop_conditions"]:
            raise EvidenceContractError("必须列出停止条件")
