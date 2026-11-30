"""把参数候选送入虚拟车辆闭环的离线评估适配器。

这里故意不读取 ``ground-truth.json``。仅接受生成器声明的公开模型假设，
在同一故障条件下生成候选，再用工作台公开指标评价。
这使优化器与真实 Agent 的责任边界保持一致：优化器搜索指标，Agent
解释指标并决定是否值得继续实验。
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

from ..metrics import compute_metrics
from ..schemas import load_json, validate_run
from .generator import PUBLIC_MODEL_ID, FaultConfig, VirtualExperimentConfig, generate_experiment


class VirtualEvaluationError(ValueError):
    """虚拟评估的输入不满足离线协议。"""


TUNING_ROOTS = frozenset({"speed", "steering"})
PARAMETER_METADATA = frozenset({
    "schema_version",
    "record_type",
    "created_at",
    "run_id",
    "parameter_version",
    "source",
    "parameter_units",
})


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def flatten_tuning_parameters(snapshot: dict[str, Any]) -> dict[str, float]:
    """提取优化器允许改变的 speed/steering 数值参数。"""

    result: dict[str, float] = {}

    def visit(node: dict[str, Any], prefix: str = "") -> None:
        for name, value in node.items():
            if name in {
                "schema_version",
                "record_type",
                "parameter_version",
                "control_structure",
                "source",
                "parameter_units",
            } or isinstance(value, bool):
                continue
            full_name = f"{prefix}.{name}" if prefix else str(name)
            if isinstance(value, dict):
                visit(value, full_name)
                continue
            if full_name.split(".", 1)[0] not in TUNING_ROOTS:
                continue
            number = _finite(value)
            if number is not None:
                result[full_name] = number

    visit(snapshot)
    return result


def _set_nested(snapshot: dict[str, Any], name: str, value: float) -> None:
    parts = name.split(".")
    node: dict[str, Any] = snapshot
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = float(value)


def apply_tuning_parameters(
    snapshot: dict[str, Any],
    candidate: dict[str, float],
) -> dict[str, Any]:
    """返回候选参数快照，不修改调用方对象。"""

    updated = deepcopy(snapshot)
    baseline = flatten_tuning_parameters(snapshot)
    unknown = sorted(set(candidate) - set(baseline))
    missing = sorted(set(baseline) - set(candidate))
    if unknown:
        raise VirtualEvaluationError(f"候选包含未知调参字段：{', '.join(unknown)}")
    if missing:
        raise VirtualEvaluationError(f"候选缺少调参字段：{', '.join(missing)}")
    for name, value in candidate.items():
        number = _finite(value)
        if number is None:
            raise VirtualEvaluationError(f"候选参数不是有限数字：{name}")
        _set_nested(updated, name, number)
    return updated


def _model_parameters(snapshot: dict[str, Any]) -> dict[str, Any]:
    """去除归档元数据，只把车辆模型配置交给虚拟生成器。"""

    return {
        key: deepcopy(value)
        for key, value in snapshot.items()
        if key not in PARAMETER_METADATA
    }


def _sample_period(run_dir: Path, manifest: dict[str, Any]) -> float:
    artifacts = manifest.get("artifacts", {})
    if isinstance(artifacts, dict):
        telemetry = artifacts.get("telemetry")
        if isinstance(telemetry, dict):
            rate = telemetry.get("rate", {})
            if isinstance(rate, dict):
                value = _finite(rate.get("nominal_hz"))
                if value and value > 0:
                    return 1.0 / value
    path = run_dir / "telemetry.csv"
    if path.exists():
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        times = [_finite(row.get("time")) for row in rows]
        times = [item for item in times if item is not None]
        if len(times) >= 2:
            gaps = [
                right - left
                for left, right in zip(times, times[1:])
                if right > left
            ]
            if gaps:
                return max(0.001, statistics.median(gaps))
    return 0.1


def _duration(run_dir: Path) -> float:
    path = run_dir / "telemetry.csv"
    if path.exists():
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        times = [_finite(row.get("time")) for row in rows]
        times = [item for item in times if item is not None]
        if len(times) >= 2:
            return max(0.1, times[-1] - times[0])
    return 12.0


def _control_structure(manifest: dict[str, Any], snapshot: dict[str, Any]) -> str:
    value = manifest.get("control_structure")
    if isinstance(value, str) and value.strip():
        return value.strip()
    value = snapshot.get("control_structure")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "virtual-fixed-structure"


def public_model_assumption(manifest: dict[str, Any]) -> FaultConfig:
    """Fail closed when replay conditions are unknown; never infer faults from truth."""
    assumption = manifest.get("public_model_assumption")
    if (
        manifest.get("source_type") != "synthetic"
        or not isinstance(assumption, dict)
        or assumption.get("model_id") != PUBLIC_MODEL_ID
        or assumption.get("source") != "declared_synthetic"
        or assumption.get("scope") != "counterfactual_synthetic_only"
        or not isinstance(assumption.get("fault"), dict)
        or set(assumption["fault"]) != set(FaultConfig.__dataclass_fields__)
    ):
        raise VirtualEvaluationError("缺少兼容的公开模型/故障假设，不能评价原条件")
    try:
        fault = FaultConfig(**assumption["fault"])
        # The generator validates ranges before any replay.
        from .generator import _validate
        _validate(VirtualExperimentConfig(fault=fault))
    except (TypeError, ValueError) as exc:
        raise VirtualEvaluationError("公开故障假设无效") from exc
    return fault


def _candidate_metrics(
    run_dir: Path,
    candidate: dict[str, float],
    *,
    seed: int,
    fault: FaultConfig,
) -> dict[str, Any]:
    manifest = load_json(run_dir / "manifest.json")
    snapshot = load_json(run_dir / "parameters.json")
    updated = apply_tuning_parameters(snapshot, candidate)
    duration = _duration(run_dir)
    period = _sample_period(run_dir, manifest)
    target_speed = (
        _finite(updated.get("speed", {}).get("target_mps"))
        if isinstance(updated.get("speed"), dict)
        else None
    )
    if target_speed is None:
        raise VirtualEvaluationError("候选目标速度不是有限数字")
    track_id = str(manifest.get("track_id", "ellipse"))
    scenario_id = str(manifest.get("scenario_id", "baseline"))
    config = VirtualExperimentConfig(
        run_id=f"candidate-{seed}",
        track_id=track_id,
        scenario_id=scenario_id,
        duration_s=duration,
        sample_period_s=min(period, duration),
        seed=seed,
        target_speed_mps=target_speed,
        fault=fault,
        # parameters.json also contains run/version metadata. Passing those
        # fields into the generator would create a new manifest while keeping
        # the old parameter_version/run_id, and the quality gate would reject
        # every otherwise valid candidate.
        parameters=_model_parameters(updated),
    )
    with tempfile.TemporaryDirectory(prefix="smart-car-eval-") as directory:
        generated = generate_experiment(
            Path(directory) / config.run_id, config, truth_dir=Path(directory) / "private"
        )
        validation = validate_run(generated)
        metrics = compute_metrics(generated)
        with (generated / "telemetry.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        fault_active_ratio = (
            sum(row["fault_active"] == "true" for row in rows) / len(rows) if rows else None
        )
    if not validation.get("valid", False):
        return {
            "status": "failed",
            "failure": True,
            "control_structure": _control_structure(manifest, snapshot),
            "evaluation_error": "候选生成的合成实验未通过数据质量门",
            "evidence_type": "synthetic_model_assumption",
        }
    completed = str(metrics.get("status", "")) == "completed"
    metrics.update({
        "status": "completed" if completed else "failed",
        "failure": not completed,
        "control_structure": _control_structure(manifest, snapshot),
        "completion_rate": 1.0 if completed else 0.0,
        "evidence_type": "synthetic_model_assumption",
        "public_model_id": PUBLIC_MODEL_ID,
        "fault_active_ratio": fault_active_ratio,
    })
    return metrics


def _uncertainty(
    primary: dict[str, Any],
    holdouts: Iterable[dict[str, Any]],
) -> dict[str, float]:
    values: dict[str, list[float]] = {}
    for item in [primary, *holdouts]:
        for key in (
            "lateral_error_rms",
            "speed_error_rms",
            "saturation_ratio",
            "completion_rate",
        ):
            number = _finite(item.get(key))
            if number is not None:
                values.setdefault(key, []).append(number)
    result: dict[str, float] = {}
    for key, items in values.items():
        result[key] = float(statistics.pstdev(items)) if len(items) > 1 else 0.0
    return result


def evaluate_candidate_factory(
    run_dir: str | Path,
    *,
    holdout_seeds: tuple[int, ...] = (),
    approved_names: frozenset[str] | None = None,
) -> Any:
    """Search coordinates may be a subset; every replay receives a full snapshot."""

    root = Path(run_dir)
    manifest = load_json(root / "manifest.json")
    snapshot = load_json(root / "parameters.json")
    fault = public_model_assumption(manifest)
    baseline = flatten_tuning_parameters(snapshot)
    if not baseline:
        raise VirtualEvaluationError("parameters.json 没有 speed/steering 数值参数")
    approved = frozenset(baseline) if approved_names is None else approved_names
    if not approved or not approved <= baseline.keys():
        raise VirtualEvaluationError("批准字段不在完整基线中")

    def evaluate(candidate: dict[str, float]) -> dict[str, Any]:
        if set(candidate) != approved:
            raise VirtualEvaluationError("候选字段与批准的搜索子集不一致")
        full_candidate = {**baseline, **candidate}
        seed = int(manifest.get("random_seed", 0))
        primary = _candidate_metrics(root, full_candidate, seed=seed, fault=fault)
        holdouts = [
            _candidate_metrics(root, full_candidate, seed=int(item), fault=fault)
            for item in holdout_seeds
        ]
        result = dict(primary)
        if any(item.get("failure") for item in holdouts):
            result["status"] = "failed"
            result["failure"] = True
            result["evaluation_error"] = "至少一个保留种子生成失败"
        result["uncertainty"] = _uncertainty(primary, holdouts)
        result["holdout_metrics"] = [
            {
                key: value
                for key, value in item.items()
                if key in {
                    "lateral_error_rms",
                    "speed_error_rms",
                    "saturation_ratio",
                    "completion_rate",
                    "failure",
                    "evaluation_error",
                    "fault_active_ratio",
                    "status",
                }
            }
            for item in holdouts
        ]
        return result

    return evaluate


def evaluate_baseline(
    run_dir: str | Path,
    *,
    holdout_seeds: tuple[int, ...] = (),
) -> dict[str, Any]:
    root = Path(run_dir)
    manifest = load_json(root / "manifest.json")
    snapshot = load_json(root / "parameters.json")
    baseline = flatten_tuning_parameters(snapshot)
    evaluator = evaluate_candidate_factory(root, holdout_seeds=holdout_seeds)
    return evaluator(baseline)
