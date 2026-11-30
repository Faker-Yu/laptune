"""Codex 角色的离线交接材料和独立模型审计记录。

交接材料是按字段构造的数据副本，不是对子 Agent 的文件系统隔离。
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .agent_runtime import OFFLINE_AUTHORITY
from .agent_flow import review_optimizer
from .evidence_contract import EvidenceContractError, validate_analysis
from .knowledge import stage_references
from .report import build_report
from .sandbox_review import review_sandbox
from .schemas import SERIES_FILES, read_csv, validate_run, write_json


ROLES = {
    "trajectory": "trajectory_analyst",
    "control": "control_diagnostician",
    "candidate": "candidate_reviewer",
    "safety": "safety_reviewer",
}
RECORD_NAME = "codex-analysis.json"
MAX_ROWS = 1200


class HandoffError(ValueError):
    """交接顺序、来源或内容不满足离线约束。"""


def _digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _assert_public(value: Any) -> None:
    forbidden = ("ground_truth", "hidden_label", "true_fault", "true_trajectory")
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(token in normalized for token in forbidden):
                raise HandoffError(f"交接材料包含隐藏真值字段：{key}")
            _assert_public(item)
    elif isinstance(value, list):
        for item in value:
            _assert_public(item)


def _rows(root: Path, stream: str) -> dict[str, Any]:
    relative = SERIES_FILES[stream]
    path = root / relative
    rows = read_csv(path) if path.is_file() and not path.is_symlink() else []
    _assert_public(rows)
    return {
        "stream": stream,
        "rows": rows[:MAX_ROWS],
        "row_count": len(rows),
        "truncated": len(rows) > MAX_ROWS,
    }


def _public_calibration(root: Path) -> dict[str, Any] | None:
    path = root / "overhead" / "calibration.json"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandoffError(f"俯拍标定文件不可用：{exc}") from exc
    if not isinstance(value, dict):
        raise HandoffError("俯拍标定文件必须是对象")
    _assert_public(value)
    return value


def _sandbox_trend(root: Path, report: dict[str, Any]) -> dict[str, Any] | None:
    path = root / "sandbox-trend.json"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandoffError(f"沙盒趋势归档不可用：{exc}") from exc
    _assert_public(result)
    if (not isinstance(result, dict) or result.get("run_id") != report.get("run_id")
            or result.get("basis") != "simulation_only"
            or result.get("pid_mapping_allowed") is not False):
        raise HandoffError("沙盒结果与当前实验或教学证据边界不符")
    return result


def _record(root: Path, run_id: str | None) -> dict[str, Any]:
    path = root / RECORD_NAME
    if not path.exists():
        return {
            "schema_version": "smart-car-codex-review/v1",
            "run_id": run_id,
            "model_analysis_status": "pending",
            "reviews": {},
            "authority": dict(OFFLINE_AUTHORITY),
        }
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandoffError(f"模型审计记录无法读取：{exc}") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != "smart-car-codex-review/v1"
        or value.get("run_id") != run_id
        or not isinstance(value.get("reviews"), dict)
    ):
        raise HandoffError("模型审计记录与当前实验不匹配")
    return value


def _success(record: dict[str, Any], stage: str) -> dict[str, Any]:
    review = record["reviews"].get(stage)
    if not isinstance(review, dict) or review.get("status") != "completed":
        raise HandoffError(f"{ROLES[stage]} 尚未成功完成，不能跳至下一层")
    return review


def _checked_success(
    root: Path, record: dict[str, Any], stage: str
) -> dict[str, Any]:
    review = _success(record, stage)
    current = prepare_handoff(root, stage)
    if review.get("handoff_sha256") != current.get("handoff_sha256"):
        raise HandoffError(f"{ROLES[stage]} 的数据已变化，请重新分析")
    return review


def _quality_blockers(validation: dict[str, Any], report: dict[str, Any]) -> list[Any]:
    return list(dict.fromkeys(validation.get("errors", []) + validation.get(
        "optimizer_gate", {}
    ).get("reasons", []))) + list(report.get("missing_data", []))


def _approved_request(report: dict[str, Any], diagnosis: dict[str, Any]) -> dict[str, Any]:
    if diagnosis.get("category") != "parameter":
        raise HandoffError("控制诊断不是固定结构参数问题")
    approval = diagnosis.get("optimizer_approval")
    request = deepcopy(report.get("decision", {}).get("optimizer_request"))
    if not isinstance(approval, dict) or approval.get("approved") is not True:
        raise HandoffError("第二层未批准固定结构参数搜索")
    names = approval.get("parameters")
    if not isinstance(names, list) or not names or any(
        not isinstance(name, str) for name in names
    ) or len(names) != len(set(names)):
        raise HandoffError("模型未明确批准待搜索参数名")
    if not isinstance(request, dict) or not request.get("enabled"):
        raise HandoffError("程序规则未允许固定结构搜索")
    if approval.get("fixed_structure") != request.get("fixed_structure"):
        raise HandoffError("模型批准结构与参数快照不一致")
    specs = request.get("parameters")
    if not isinstance(specs, list):
        raise HandoffError("程序参数范围不存在")
    allowed = {item.get("name"): item for item in specs if isinstance(item, dict)}
    if set(names) - set(allowed):
        raise HandoffError("模型批准了程序未允许的参数")
    gain_names = {
        "speed.left_kp", "speed.left_ki", "speed.right_kp", "speed.right_ki",
        "steering.kp", "steering.kd",
    }
    if set(names) - gain_names:
        raise HandoffError("目标速度、执行器限幅及其他非增益字段不属于本轮固定结构搜索")
    request["parameters"] = [allowed[name] for name in names]
    from .virtual_data.evaluator import flatten_tuning_parameters
    request["baseline_parameters"] = flatten_tuning_parameters(report["parameter_snapshot"])
    return request


def prepare_handoff(run_dir: str | Path, stage: str) -> dict[str, Any]:
    """准备单个角色的最小数据副本；失败时不伪造后续层。"""
    if stage not in ROLES:
        raise HandoffError(f"未知角色阶段：{stage}")
    root = Path(run_dir)
    if not root.is_dir() or root.is_symlink():
        raise HandoffError("实验目录不存在或是符号链接")
    validation = validate_run(root)
    report = build_report(root)
    record = _record(root, report.get("run_id"))
    blockers = _quality_blockers(validation, report)
    if blockers:
        return {
            "schema_version": "smart-car-codex-handoff/v1",
            "run_id": report.get("run_id"),
            "status": "blocked",
            "stage": "data_check",
            "reason": blockers,
            "next_experiment": report["decision"].get("next_experiment"),
            "recommended_action": "补齐数据、版本或时间信息后重新校验；不调用优化器或角色诊断",
            "partial_observation": {
                "trajectory_layer_status": report.get("trajectory_layer_status"),
                "overhead_metrics": {
                    key: report.get("metrics", {}).get(key)
                    for key in ("lateral_error_rms", "lateral_error_samples", "overhead_samples")
                },
                "interpretation": "仅是可用数据的局部描述，不构成三层诊断",
            },
            "model_analysis_status": "not_started",
            "authority": dict(OFFLINE_AUTHORITY),
        }
    if stage == "trajectory":
        overhead = _rows(root, "overhead")
        marker_path = root / "marker-detections.csv"
        marker_rows = read_csv(marker_path) if marker_path.is_file() and not marker_path.is_symlink() else []
        _assert_public(marker_rows)
        material = {
            "track_id": report.get("manifest", {}).get("track_id"),
            "trajectory_layer_status": report.get("trajectory_layer_status"),
            "overhead": overhead,
            "marker_detections": {
                "rows": marker_rows[:MAX_ROWS],
                "row_count": len(marker_rows),
                "truncated": len(marker_rows) > MAX_ROWS,
            },
            "overhead_calibration": _public_calibration(root),
            "marker_quality": validation.get("quality", {}).get("marker"),
            "overhead_time_quality": validation.get("quality", {}).get(
                "time_axes", {}
            ).get("overhead"),
            "overhead_metrics": {
                key: report.get("metrics", {}).get(key)
                for key in ("lateral_error_rms", "lateral_error_samples", "overhead_samples")
            },
        }
    elif stage == "control":
        previous = _checked_success(root, record, "trajectory")
        comparison_path = root / "parameter-comparison.json"
        comparison = None
        if comparison_path.is_file() and not comparison_path.is_symlink():
            try:
                comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise HandoffError(f"公开对照记录损坏：{exc}") from exc
            _assert_public(comparison)
            manifest = report.get("manifest", {})
            if (
                not isinstance(comparison, dict)
                or comparison.get("schema_version") != "smart-car-synthetic-comparison/v1"
                or comparison.get("basis") != "public_synthetic_ab_same_seed"
                or comparison.get("run_id") != report.get("run_id")
                or comparison.get("seed") != manifest.get("random_seed")
                or comparison.get("track_id") != manifest.get("track_id")
                or comparison.get("control_structure") != manifest.get("control_structure")
                or manifest.get("source_type") != "synthetic"
                or not isinstance(comparison.get("changed_parameters"), list)
            ):
                raise HandoffError("公开 A/B 对照与本实验身份或控制结构不一致")
        material = {
            "trajectory_observation": previous["analysis"],
            "sensor_streams": {
                name: _rows(root, name) for name in ("telemetry", "vision", "imu")
            },
            "metrics": report.get("metrics", {}),
            "data_quality": {
                "quality": validation.get("quality", {}).get("status"),
                "time_axes": {
                    key: value for key, value in validation.get("quality", {}).get(
                        "time_axes", {}
                    ).items() if key in {"telemetry", "vision", "imu"}
                },
            },
            "parameter_snapshot": report.get("parameter_snapshot"),
            "firmware_snapshot": report.get("firmware_snapshot"),
            "vehicle_profile": report.get("vehicle_profile"),
            "parameter_comparison": comparison,
        }
    elif stage == "candidate":
        diagnosis = _checked_success(root, record, "control")["analysis"]
        request = _approved_request(report, diagnosis)
        if validation.get("optimizer_gate", {}).get("block_optimizer") or not request:
            raise HandoffError("确定性优化器质量门未通过")
        optimizer_path = root / "optimizer-result.json"
        if not optimizer_path.is_file() or optimizer_path.is_symlink():
            raise HandoffError("尚无优化器结果；先运行离线优化，不能假定候选存在")
        try:
            result = json.loads(optimizer_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HandoffError(f"优化器结果不可用：{exc}") from exc
        _assert_public(result)
        if not isinstance(result, dict) or result.get("status") == "failed":
            raise HandoffError("优化器未成功返回候选")
        if (
            result.get("run_id") != report.get("run_id")
            or result.get("fixed_structure") != request["fixed_structure"]
            or set(result.get("approved_parameter_names", []))
            != {item["name"] for item in request["parameters"]}
            or result.get("full_baseline_parameters") != request["baseline_parameters"]
            or result.get("basis") != "synthetic_model_assumption"
        ):
            raise HandoffError("优化器输出与本轮实验、批准范围或公开基线不一致")
        optimizer_review = review_optimizer(request, result)
        if optimizer_review["status"] != "ready_for_review":
            raise HandoffError("优化器结果没有通过程序候选审查")
        short_result = {
            key: result.get(key) for key in (
                "run_id", "fixed_structure", "basis", "budget", "seed",
                "candidate_count", "failed_candidate_count", "holdout_seeds",
                "baseline_metrics", "approved_parameter_names",
            )
        }
        short_result["ranked_candidates"] = [
            {
                key: item.get(key) for key in (
                    "candidate_id", "source", "parameters", "predicted_metrics",
                    "failed", "feasible", "constraint_violations", "uncertainty",
                )
            }
            for item in result["ranked_candidates"]
            if item.get("source") != "baseline" and item.get("feasible")
        ][:3]
        short_result["failure_examples"] = [
            {"candidate_id": item.get("candidate_id"), "constraint_violations": item.get("constraint_violations")}
            for item in result["ranked_candidates"] if item.get("failed")
        ][:3]
        short_result["full_archive"] = "optimizer-result.json"
        material = {
            "control_diagnosis": diagnosis,
            "optimizer_request": request,
            "optimizer_result": short_result,
            "deterministic_candidate_review": {
                **optimizer_review,
                "accepted_candidates": optimizer_review["accepted_candidates"][:3],
                "rejected_candidates": optimizer_review["rejected_candidates"][:3],
                "full_archive": "optimizer-result.json",
            },
            "baseline_parameter_snapshot": report.get("parameter_snapshot"),
            "sandbox_basis": "simulation_only",
            "sandbox_review": review_sandbox(report, _sandbox_trend(root, report)),
            "rollback_config": report["decision"].get("rollback_config"),
        }
    else:
        observation = _checked_success(root, record, "trajectory")["analysis"]
        diagnosis = _checked_success(root, record, "control")["analysis"]
        if diagnosis.get("category") == "parameter" and diagnosis.get(
            "optimizer_approval", {}
        ).get("approved") is True:
            candidate = _checked_success(root, record, "candidate")["analysis"]
        else:
            candidate = None
        plan = deepcopy(report["decision"])
        plan.pop("report_id", None)
        plan.pop("created_at", None)
        material = {
            "trajectory_observation": observation,
            "control_diagnosis": diagnosis,
            "candidate_review": candidate,
            "deterministic_plan": plan,
            "sandbox_review": review_sandbox(report, _sandbox_trend(root, report)),
        }
    material["reference_material"] = stage_references(stage)
    handoff = {
        "schema_version": "smart-car-codex-handoff/v1",
        "run_id": report.get("run_id"),
        "status": "ready",
        "stage": stage,
        "role": ROLES[stage],
        "material": material,
        "authority": dict(OFFLINE_AUTHORITY),
    }
    _assert_public(handoff)
    handoff["handoff_sha256"] = _digest(handoff)
    return handoff


def record_review(
    run_dir: str | Path, handoff: dict[str, Any], analysis: dict[str, Any]
) -> dict[str, Any]:
    """只归档实际返回的角色分析，不以确定性计划代替模型结论。"""
    stage = handoff.get("stage")
    if stage not in ROLES or handoff.get("status") != "ready":
        raise HandoffError("只有已准备的角色交接可以记录分析")
    current = prepare_handoff(run_dir, stage)
    if current["handoff_sha256"] != handoff.get("handoff_sha256"):
        raise HandoffError("交接材料已变化，请重新取得本层输入")
    if not isinstance(analysis, dict) or not analysis:
        raise HandoffError("没有模型分析正文，不能标记为完成")
    _assert_public(analysis)
    try:
        validate_analysis(stage, current["material"], analysis)
    except EvidenceContractError as exc:
        raise HandoffError(f"{ROLES[stage]} 证据合同未通过：{exc}") from exc
    root = Path(run_dir)
    record = _record(root, current["run_id"])
    record["reviews"][stage] = {
        "role": ROLES[stage],
        "status": "completed",
        "handoff_sha256": current["handoff_sha256"],
        "reference_ids": [item["id"] for item in analysis["references"]],
        "analysis": analysis,
    }
    record["model_analysis_status"] = (
        "completed" if stage == "safety" else "in_progress"
    )
    write_json(root / RECORD_NAME, record)
    return record


def mark_review_failed(run_dir: str | Path, stage: str, reason: str) -> dict[str, Any]:
    """子角色不可用时显式留下未完成状态。"""
    if stage not in ROLES or not reason.strip():
        raise HandoffError("需指定有效角色阶段和失败原因")
    root = Path(run_dir)
    validation = validate_run(root)
    record = _record(root, validation.get("manifest", {}).get("run_id"))
    record["reviews"][stage] = {
        "role": ROLES[stage], "status": "failed", "reason": reason,
    }
    record["model_analysis_status"] = "模型分析未完成"
    write_json(root / RECORD_NAME, record)
    return record


def run_codex_optimizer(run_dir: str | Path) -> dict[str, Any]:
    """Codex 主流程专用搜索：质量门与已归档的模型参数诊断同时满足。"""
    root = Path(run_dir)
    validation = validate_run(root)
    report = build_report(root)
    if _quality_blockers(validation, report):
        raise HandoffError("数据质量门未通过，禁止启动优化器")
    record = _record(root, report.get("run_id"))
    diagnosis = _checked_success(root, record, "control")["analysis"]
    request = _approved_request(report, diagnosis)
    if validation.get("optimizer_gate", {}).get("block_optimizer") or not request:
        raise HandoffError("确定性优化器门未通过")
    from .virtual_data.search import run_virtual_search
    result = run_virtual_search(root, request)
    if not isinstance(result, dict) or result.get("status") == "failed":
        raise HandoffError("优化器未成功返回结果")
    _assert_public(result)
    write_json(root / "optimizer-result.json", result)
    return result


def run_codex_sandbox(run_dir: str | Path) -> dict[str, Any]:
    """Run the actual Rapier/Three browser model; never map tuning gains."""
    root = Path(run_dir)
    validation = validate_run(root)
    report = build_report(root)
    if _quality_blockers(validation, report):
        raise HandoffError("数据质量门未通过，禁止把沙盒当作当前数据复核")
    record = _record(root, report.get("run_id"))
    diagnosis = _checked_success(root, record, "control")["analysis"]
    if diagnosis.get("category") not in {
        "parameter", "hardware", "calibration", "vision", "implementation", "structure",
    }:
        raise HandoffError("当前诊断无需沙盒原生扰动对照")
    track = {
        "ellipse": "oval", "oval": "oval", "s-bend": "s-bend",
        "straight": "straight", "tight": "hairpin", "hairpin": "hairpin",
    }.get(report.get("manifest", {}).get("track_id"))
    if track is None:
        raise HandoffError("当前赛道没有明确的沙盒等价场景，跳过趋势对照")
    from uuid import uuid4
    from .sandbox_adapter import DEFAULT_SANDBOX_ROOT, run_comparison
    output = DEFAULT_SANDBOX_ROOT / "qa-artifacts" / f"agent-trend-{uuid4().hex}.json"
    seed = report.get("random_seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise HandoffError("当前实验缺少整数种子，无法运行可复现沙盒对照")
    comparison = run_comparison(output, track=track, seed=seed)
    trend = {
        "run_id": report["run_id"], "basis": "simulation_only",
        "source": comparison["source"], "source_file": str(output),
        "pid_mapping_allowed": False, "real_vehicle_validation": False,
        "track_mapping": {"from": report["manifest"]["track_id"], "to": track,
                          "equivalence": "geometry_not_calibrated"},
        "runtime": comparison["runtime"], "request": comparison["request"],
        "runs": [
            {"scenario": item["scenario"], "status": item["run"]["status"],
             "metrics": item["run"]["metrics"]}
            for item in comparison["runs"]
        ],
        "comparison": comparison["comparison"],
        "limitation": comparison["limitation"],
    }
    write_json(root / "sandbox-trend.json", trend)
    return trend


def build_codex_summary(run_dir: str | Path, *, persist: bool = True) -> dict[str, Any]:
    """合并只读程序结果和独立角色审查，不把程序报告冒充模型分析。"""
    root = Path(run_dir)
    validation = validate_run(root)
    report = build_report(root)
    record = _record(root, report.get("run_id"))
    blockers = _quality_blockers(validation, report)
    status = "data_blocked" if blockers else "模型分析未完成"
    fresh: dict[str, dict[str, Any]] = {}
    stale_stages: dict[str, str] = {}
    if not blockers:
        for stage in ("trajectory", "control", "candidate", "safety"):
            review = record["reviews"].get(stage)
            if not isinstance(review, dict) or review.get("status") != "completed":
                continue
            try:
                fresh[stage] = _checked_success(root, record, stage)["analysis"]
            except HandoffError as exc:
                stale_stages[stage] = str(exc)
        control_diagnosis = fresh.get("control", {})
        needs_candidate = (
            control_diagnosis.get("category") == "parameter"
            and control_diagnosis.get("optimizer_approval", {}).get("approved") is True
        )
        required = {"trajectory", "control", "safety"}
        if needs_candidate:
            required.add("candidate")
        if record.get("model_analysis_status") == "completed" and required <= fresh.keys():
            status = "completed"
    control = fresh.get("control", {})
    candidate = fresh.get("candidate", {})
    safety = fresh.get("safety", {})
    result = {
        "schema_version": "smart-car-codex-summary/v1",
        "run_id": report.get("run_id"),
        "status": status,
        "quality_blockers": blockers,
        "stale_stages": stale_stages,
        "deterministic_report": "analysis-report.json",
        "model_review_record": RECORD_NAME,
        "reviews": record["reviews"],
        "layers": {
            "data_check": {
                "status": "blocked" if blockers else "passed",
                "blockers": blockers,
            },
            "observation": fresh.get("trajectory"),
            "diagnosis": control or None,
            "solution": safety or None,
        },
        "completion_meaning": "仅表示模型角色和证据合同完成，不表示故障已证实或参数已改善",
        "primary_hypothesis": control.get("primary_hypothesis") if status == "completed" else None,
        "alternative_hypotheses": control.get("alternative_hypotheses") if status == "completed" else None,
        "evidence": control.get("evidence") if status == "completed" else None,
        "candidate_parameters": candidate.get("accepted_candidates") if status == "completed" else None,
        "sandbox_review": candidate.get("sandbox_review") if status == "completed" else None,
        "next_experiment": safety.get("next_experiment") if status == "completed" else None,
        "stop_conditions": safety.get("stop_conditions") if status == "completed" else None,
        "rollback_config": safety.get("rollback_config") if status == "completed" else None,
        "deterministic_fallback_plan": report["decision"].get("next_experiment"),
        "simulation_status": "simulation_only",
        "authority": dict(OFFLINE_AUTHORITY),
    }
    if persist:
        write_json(root / "codex-summary.json", result)
        from .layered_report import render_layered_report
        (root / "codex-report.md").write_text(render_layered_report(result), encoding="utf-8")
    return result
