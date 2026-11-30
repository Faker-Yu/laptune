from __future__ import annotations

import math
import random
import copy
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .optimizer_protocol import (
    MetricConstraint,
    ObjectiveSpec,
    OptimizationResult,
    SearchConstraints,
    SearchState,
    _finite,
    _jsonable,
)


DEFAULT_WEIGHTS = {
    "failure": 100.0,
    "lateral_error_rms": 10.0,
    "speed_error_rms": 3.0,
    "saturation_ratio": 2.0,
    "elapsed_s": 0.01,
}

DEFAULT_OBJECTIVES = (
    "lateral_error_rms",
    "speed_error_rms",
    "saturation_ratio",
    "elapsed_s",
)


@dataclass(frozen=True)
class Candidate:
    """One evaluated parameter set.

    The first four fields are the original public API. Additional fields are
    optional audit data and therefore do not break old four-argument callers.
    Scores are normalized for minimization: lower is better.
    """

    candidate_id: str
    parameters: dict[str, float]
    score: float | None
    source: str
    metrics: dict[str, Any] = field(default_factory=dict)
    objective_values: dict[str, float | None] = field(default_factory=dict)
    uncertainty: dict[str, float | None] = field(default_factory=dict)
    constraint_violations: tuple[str, ...] = ()
    feasible: bool = True
    failed: bool = False
    parameter_delta: dict[str, float] = field(default_factory=dict)
    uncertainty_source: str = "not_provided"
    evidence_type: str = "unknown"
    predicted_metrics: dict[str, Any] | None = None

    @property
    def failure(self) -> bool:
        return self.failed

    def to_dict(self) -> dict[str, Any]:
        return _jsonable({
            "candidate_id": self.candidate_id,
            "parameters": dict(self.parameters),
            "score": self.score,
            "source": self.source,
            "metrics": dict(self.metrics),
            "objective_values": dict(self.objective_values),
            "uncertainty": dict(self.uncertainty),
            "constraint_violations": list(self.constraint_violations),
            "feasible": self.feasible,
            "failed": self.failed,
            "parameter_delta": dict(self.parameter_delta),
            "uncertainty_source": self.uncertainty_source,
            "evidence_type": self.evidence_type,
            "predicted_metrics": self.predicted_metrics,
        })

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Candidate":
        return cls(
            candidate_id=str(value.get("candidate_id", "candidate-unknown")),
            parameters={
                str(key): float(item)
                for key, item in value.get("parameters", {}).items()
            },
            score=None if value.get("score") is None else float(value.get("score")),
            source=str(value.get("source", "unknown")),
            metrics=dict(value.get("metrics", {})),
            objective_values={
                str(key): (None if item is None else float(item))
                for key, item in value.get("objective_values", {}).items()
            },
            uncertainty={
                str(key): (None if item is None else float(item))
                for key, item in value.get("uncertainty", {}).items()
            },
            constraint_violations=tuple(value.get("constraint_violations", [])),
            feasible=bool(value.get("feasible", True)),
            failed=bool(value.get("failed", False)),
            parameter_delta={
                str(key): float(item)
                for key, item in value.get("parameter_delta", {}).items()
            },
            uncertainty_source=str(value.get("uncertainty_source", "not_provided")),
            evidence_type=str(value.get("evidence_type", "unknown")),
            predicted_metrics=value.get("predicted_metrics"),
        )


def _is_failure(metrics: dict[str, Any]) -> bool:
    status = str(metrics.get("status", "")).lower()
    return bool(
        metrics.get("failed", False)
        or metrics.get("failure", False)
        or status not in {"completed", "success", "ok"}
    )


def _default_objective_specs(weights: dict[str, float] | None = None) -> tuple[ObjectiveSpec, ...]:
    selected = weights or DEFAULT_WEIGHTS
    return tuple(
        ObjectiveSpec(metric=metric, weight=float(selected.get(metric, 0.0)))
        for metric in DEFAULT_OBJECTIVES if selected.get(metric, 0.0) != 0
    )


def _coerce_objectives(
    objectives: Iterable[ObjectiveSpec | dict[str, Any]] | None,
    weights: dict[str, float] | None = None,
) -> tuple[ObjectiveSpec, ...]:
    if objectives is None:
        return _default_objective_specs(weights)
    result: list[ObjectiveSpec] = []
    for item in objectives:
        if isinstance(item, ObjectiveSpec):
            result.append(item)
        elif isinstance(item, dict):
            result.append(ObjectiveSpec(**item))
        else:
            raise TypeError("objectives 必须由 ObjectiveSpec 或字典组成")
    if not result or not any(item.weight > 0 for item in result):
        raise ValueError("At least one positive-weight objective is required")
    if len({item.metric for item in result}) != len(result):
        raise ValueError("Duplicate objective metric")
    return tuple(result)


def score_multi_objective(
    metrics: dict[str, Any],
    objectives: Iterable[ObjectiveSpec | dict[str, Any]] | None = None,
    *,
    failure_penalty: float = 100.0,
) -> dict[str, Any]:
    """Score objectives while retaining per-objective audit details."""

    specs = _coerce_objectives(objectives)
    if _finite(failure_penalty) is None or failure_penalty < 0:
        raise ValueError("failure_penalty must be finite and nonnegative")
    values: dict[str, float | None] = {}
    contributions: dict[str, float] = {}
    missing: list[str] = []
    score = 0.0
    for spec in specs:
        if spec.weight == 0:
            continue
        value = spec.normalized_value(metrics)
        if value is None:
            values[spec.metric] = None
            missing.append(spec.metric)
            continue
        values[spec.metric] = value
        contribution = float(spec.weight) * value
        contributions[spec.metric] = contribution
        score += contribution
    failed = _is_failure(metrics)
    if failed:
        score += float(failure_penalty)
        contributions["failure"] = float(failure_penalty)
    return {
        "score": None if missing or not math.isfinite(score) else score,
        "objective_values": values,
        "weighted_contributions": contributions,
        "missing_objectives": missing,
        "failed": failed,
        "incomplete": bool(missing) or not math.isfinite(score),
    }


def score_metrics(metrics: dict[str, Any], weights: dict[str, float] | None = None) -> float:
    """Backward-compatible scalar score."""

    if not metrics:
        return 100.0
    selected = weights or DEFAULT_WEIGHTS
    result = score_multi_objective(
        metrics,
        _default_objective_specs(selected),
        failure_penalty=selected.get("failure", 0.0),
    )
    return float(result["score"]) if result["score"] is not None else float("inf")


def _coerce_constraints(
    constraints: SearchConstraints | dict[str, Any] | None,
    *,
    fixed_structure: str | None = None,
    baseline_structure: str | None = None,
    max_parameter_delta: dict[str, float] | float | None = None,
    metric_constraints: Iterable[MetricConstraint | dict[str, Any]] | None = None,
    require_completed: bool = False,
    parameters: Iterable[str] = (),
) -> SearchConstraints:
    if isinstance(constraints, SearchConstraints):
        current = constraints
    else:
        current = SearchConstraints.from_dict(constraints)
    delta = dict(current.max_parameter_delta)
    if max_parameter_delta is not None:
        if isinstance(max_parameter_delta, (int, float)):
            delta.update({key: float(max_parameter_delta) for key in parameters})
        else:
            delta.update({str(key): float(item) for key, item in max_parameter_delta.items()})
    metric_items = list(current.metric_constraints)
    if metric_constraints is not None:
        metric_items = [
            item if isinstance(item, MetricConstraint) else MetricConstraint(**item)
            for item in metric_constraints
        ]
    return SearchConstraints(
        fixed_structure=fixed_structure if fixed_structure is not None else current.fixed_structure,
        baseline_structure=(
            baseline_structure
            if baseline_structure is not None
            else current.baseline_structure
        ),
        max_parameter_delta=delta,
        metric_constraints=tuple(metric_items),
        require_completed=require_completed or current.require_completed,
    )


def _safe_bounds(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    constraints: SearchConstraints,
) -> dict[str, tuple[float, float]]:
    if not baseline or any(_finite(v) is None for v in baseline.values()):
        raise ValueError("Baseline must contain finite numeric parameters")
    if set(bounds) - set(baseline):
        raise ValueError("All search parameters must exist in baseline")
    if set(constraints.max_parameter_delta) - set(baseline):
        raise ValueError("Delta constraint contains unknown parameters")
    safe: dict[str, tuple[float, float]] = {}
    for key, pair in bounds.items():
        if len(pair) != 2 or any(_finite(v) is None for v in pair):
            raise ValueError("Bounds must contain two finite values")
        low, high = float(pair[0]), float(pair[1])
        if not low <= baseline[key] <= high:
            raise ValueError("Baseline must lie inside ordered bounds")
        if key in constraints.max_parameter_delta and key in baseline:
            delta = abs(float(constraints.max_parameter_delta[key]))
            low = max(low, float(baseline[key]) - delta)
            high = min(high, float(baseline[key]) + delta)
        safe[key] = (low, high)
    return safe


def _parameter_delta(
    point: dict[str, float],
    baseline: dict[str, float],
) -> dict[str, float]:
    return {
        key: float(point[key]) - float(baseline[key])
        for key in point
        if key in baseline
    }


def _constraint_violations(
    point: dict[str, float],
    metrics: dict[str, Any],
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    constraints: SearchConstraints,
) -> list[str]:
    violations: list[str] = []
    for key in set(point) | set(baseline):
        value = _finite(point.get(key))
        if value is None or key not in baseline:
            violations.append(f"缺少或无效/未知参数：{key}")
        elif key not in bounds and value != baseline[key]:
            violations.append(f"固定参数被改变：{key}")
    for key, pair in bounds.items():
        if key not in point:
            violations.append(f"缺少参数 {key}")
            continue
        value = _finite(point[key])
        low, high = float(pair[0]), float(pair[1])
        if value is None or not low <= value <= high:
            violations.append(f"参数越界：{key}={value} 不在 [{low:g}, {high:g}]")
    for key, delta_limit in constraints.max_parameter_delta.items():
        if key not in point or key not in baseline:
            violations.append(f"无法检查单轮变化量：缺少 {key}")
            continue
        if _finite(point[key]) is None:
            violations.append(f"无效参数变化量：{key}")
            continue
        delta = abs(float(point[key]) - float(baseline[key]))
        if delta > abs(float(delta_limit)) + 1e-12:
            violations.append(
                f"单轮变化量超限：{key} delta={delta:g} > {abs(float(delta_limit)):g}"
            )
    if constraints.fixed_structure:
        observed_structure = metrics.get("control_structure", metrics.get("structure"))
        if observed_structure is None:
            violations.append(
                f"缺少固定结构证据：需要 {constraints.fixed_structure}"
            )
        elif str(observed_structure) != constraints.fixed_structure:
            violations.append(
                "控制结构不一致："
                f"{observed_structure!s} != {constraints.fixed_structure!s}"
            )
        if (
            constraints.baseline_structure is not None
            and constraints.baseline_structure != constraints.fixed_structure
        ):
            violations.append(
                "基线控制结构与固定结构不一致："
                f"{constraints.baseline_structure!s} != {constraints.fixed_structure!s}"
            )
        if "structure" in metrics and metrics["structure"] != constraints.fixed_structure:
            violations.append("structure 与固定结构不一致")
    else:
        violations.append("未声明固定控制结构，仅供旧接口离线诊断")
    if constraints.require_completed and _is_failure(metrics):
        violations.append("候选实验未完成")
    for item in constraints.metric_constraints:
        violation = item.check(metrics)
        if violation:
            violations.append(violation)
    return violations


def _extract_uncertainty(
    metrics: dict[str, Any],
    objective_values: dict[str, float | None],
    prior_candidates: list[Candidate],
    point: dict[str, float],
) -> tuple[dict[str, float | None], str]:
    raw = metrics.get("uncertainty")
    if not isinstance(raw, dict):
        raw = metrics.get("metric_std")
    uncertainty: dict[str, float | None] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            number = _finite(value)
            if number is not None and number >= 0:
                uncertainty[str(key)] = number
    if uncertainty:
        source = "evaluator"
    else:
        # Repeated parameter values alone do not establish independent trials,
        # identical scenarios or a calibrated predictive distribution.
        uncertainty["score"] = None
        source = "not_provided"
    uncertainty.setdefault("score", None)
    for key in objective_values:
        uncertainty.setdefault(key, None)
    return uncertainty, source


def _rank_key(item: Candidate) -> tuple[int, int, float, float]:
    # Keep failed and infeasible runs in the result, but do not let a low raw
    # error hide a completed feasible run. Score remains the tie-breaker.
    return (
        0 if item.feasible and _finite(item.score) is not None else 1,
        0 if not item.failed else 1,
        item.score if item.score is not None and math.isfinite(item.score) else float("inf"),
        (
            float(item.uncertainty["score"])
            if _finite(item.uncertainty.get("score")) is not None
            else float("inf")
        ),
    )


def rank_candidates(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Return all candidates ranked without dropping failures."""

    return sorted(list(candidates), key=_rank_key)


def _candidate_from_evaluation(
    candidate_id: str,
    point: dict[str, float],
    metrics: dict[str, Any],
    source: str,
    *,
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    constraints: SearchConstraints,
    objectives: tuple[ObjectiveSpec, ...],
    prior_candidates: list[Candidate],
    failure_penalty: float,
) -> Candidate:
    details = score_multi_objective(
        metrics,
        objectives,
        failure_penalty=failure_penalty,
    )
    # The original list API allowed a lightweight evaluator to optimize one
    # metric. Keep that compatibility while preserving strict constraints and
    # the offline report's own data-quality gate.
    if details["missing_objectives"] and any(
        _finite(metrics.get(item.metric)) is not None for item in objectives
    ):
        available = tuple(
            item for item in objectives
            if _finite(metrics.get(item.metric)) is not None
        )
        details = score_multi_objective(
            metrics,
            available,
            failure_penalty=failure_penalty,
        )
    violations = _constraint_violations(point, metrics, baseline, bounds, constraints)
    failed = bool(details["failed"])
    incomplete = bool(details["incomplete"])
    if incomplete and not details["missing_objectives"]:
        violations.append("目标评分数值溢出")
    violations.extend(
        f"缺少或无效目标指标：{metric}"
        for metric in details["missing_objectives"]
    )
    uncertainty, uncertainty_source = _extract_uncertainty(
        metrics,
        details["objective_values"],
        prior_candidates,
        point,
    )
    return Candidate(
        candidate_id=candidate_id,
        parameters=dict(point),
        score=float(details["score"]) if details["score"] is not None else None,
        source=source,
        metrics=_jsonable(copy.deepcopy(metrics)),
        objective_values=dict(details["objective_values"]),
        uncertainty=uncertainty,
        constraint_violations=tuple(violations),
        feasible=not violations and not incomplete,
        failed=failed,
        parameter_delta=_parameter_delta(point, baseline),
        uncertainty_source=uncertainty_source,
        evidence_type=str(metrics.get("evidence_type") or "unknown"),
    )


def _history_candidates(
    history: Iterable[Candidate | dict[str, Any]] | None,
    *,
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    constraints: SearchConstraints,
    objectives: tuple[ObjectiveSpec, ...],
    failure_penalty: float,
) -> list[Candidate]:
    result: list[Candidate] = []
    for index, item in enumerate(history or []):
        if isinstance(item, Candidate):
            item = item.to_dict()
        if not isinstance(item, dict):
            raise ValueError("History entries must be Candidate or dict")
        point = {
            str(key): value
            for key, value in item.get("parameters", {}).items()
        }
        metrics = dict(item.get("metrics", {}))
        result.append(
            _candidate_from_evaluation(
                str(item.get("candidate_id", f"history-{index:03d}")),
                point,
                metrics,
                str(item.get("source", "history")),
                baseline=baseline,
                bounds=bounds,
                constraints=constraints,
                objectives=objectives,
                prior_candidates=result,
                failure_penalty=failure_penalty,
            )
        )
    return result


def _local_points(
    best: Candidate,
    bounds: dict[str, tuple[float, float]],
    round_index: int,
    rng: random.Random,
) -> list[dict[str, float]]:
    points: list[dict[str, float]] = []
    for key, (low, high) in bounds.items():
        span = (high - low) * (0.25 ** (round_index + 1))
        point = dict(best.parameters)
        point[key] = min(high, max(low, point[key] + rng.uniform(-span, span)))
        points.append(point)
    return points


def _new_state(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    *,
    seed: int,
    count: int,
    local_rounds: int,
    objectives: tuple[ObjectiveSpec, ...],
    constraints: SearchConstraints,
    search_id: str,
) -> SearchState:
    rng = random.Random(seed)
    random_points = [dict(baseline)]
    for _ in range(max(0, count - 1)):
        random_points.append({**baseline, **{
            key: low + rng.random() * (high - low)
            for key, (low, high) in bounds.items()
        }})
    return SearchState(
        search_id=search_id,
        status="pending",
        seed=seed,
        total_budget=len(random_points) + max(0, local_rounds) * len(bounds),
        random_points=random_points,
        baseline=dict(baseline),
        bounds=dict(bounds),
        objectives=[
            {
                "metric": item.metric,
                "direction": item.direction,
                "weight": item.weight,
                "missing_value": item.missing_value,
                "scale": item.scale,
            }
            for item in objectives
        ],
        constraints=constraints.to_dict(),
        local_rounds=max(0, local_rounds),
        rng_state=rng.getstate(),
    )


def _state_candidates(state: SearchState) -> list[Candidate]:
    return [
        Candidate.from_dict(item)
        for item in state.evaluated
        if isinstance(item, dict)
    ]


def optimize(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    evaluate: Callable[[dict[str, float]], dict[str, Any]],
    *,
    seed: int = 42,
    count: int = 24,
    local_rounds: int = 2,
    objectives: Iterable[ObjectiveSpec | dict[str, Any]] | None = None,
    constraints: SearchConstraints | dict[str, Any] | None = None,
    fixed_structure: str | None = None,
    baseline_structure: str | None = None,
    max_parameter_delta: dict[str, float] | float | None = None,
    metric_constraints: Iterable[MetricConstraint | dict[str, Any]] | None = None,
    require_completed: bool = False,
    failure_penalty: float = 100.0,
    history: Iterable[Candidate | dict[str, Any]] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    state: SearchState | dict[str, Any] | None = None,
    search_id: str = "offline-search",
) -> OptimizationResult:
    """Run a resumable, offline-only parameter search."""

    if isinstance(state, dict):
        state = SearchState.from_dict(state)
    if state is None:
        constraints_obj = _coerce_constraints(
            constraints,
            fixed_structure=fixed_structure,
            baseline_structure=baseline_structure,
            max_parameter_delta=max_parameter_delta,
            metric_constraints=metric_constraints,
            require_completed=require_completed,
            parameters=baseline,
        )
        objective_specs = _coerce_objectives(objectives)
        search_bounds = _safe_bounds(baseline, bounds, constraints_obj)
        state = _new_state(
            baseline,
            search_bounds,
            seed=seed,
            count=count,
            local_rounds=local_rounds,
            objectives=objective_specs,
            constraints=constraints_obj,
            search_id=search_id,
        )
        candidates = _history_candidates(
            history,
            baseline=baseline,
            bounds=bounds,
            constraints=constraints_obj,
            objectives=objective_specs,
            failure_penalty=failure_penalty,
        )
        state.evaluated = [item.to_dict() for item in candidates]
    else:
        baseline = dict(state.baseline)
        bounds = dict(state.bounds)
        objective_specs = tuple(ObjectiveSpec(**item) for item in state.objectives)
        constraints_obj = SearchConstraints.from_dict(state.constraints)
        candidates = _state_candidates(state)
        if not candidates and history:
            candidates = _history_candidates(
                history,
                baseline=baseline,
                bounds=bounds,
                constraints=constraints_obj,
                objectives=objective_specs,
                failure_penalty=failure_penalty,
            )
            state.evaluated = [item.to_dict() for item in candidates]

    if state.status == "completed":
        return OptimizationResult(rank_candidates(candidates), state)
    state.status = "running"
    rng = random.Random()
    if state.rng_state is not None:
        try:
            rng.setstate(state.rng_state)
        except (TypeError, ValueError):
            rng.seed(state.seed)
    else:
        rng.seed(state.seed)

    def cancelled() -> bool:
        return bool(cancel_check and cancel_check())

    while True:
        if cancelled():
            state.status = "cancelled"
            state.cancelled_reason = "cancel_check returned true"
            state.rng_state = rng.getstate()
            state.evaluated = [item.to_dict() for item in candidates]
            return OptimizationResult(rank_candidates(candidates), state)

        if state.pending_points:
            point = state.pending_points.pop(0)
            source = "local"
        elif state.phase == "random" and state.random_index < len(state.random_points):
            point = dict(state.random_points[state.random_index])
            source = "random" if state.random_index else "baseline"
            state.random_index += 1
        elif state.phase == "random":
            state.phase = "local"
            state.local_round = 0
            state.local_index = 0
            continue
        elif state.local_round < state.local_rounds:
            if candidates:
                best = rank_candidates(candidates)[0]
                state.pending_points = _local_points(
                    best,
                    state.bounds,
                    state.local_round,
                    rng,
                )
                state.local_index = 0
                state.local_round += 1
                continue
            state.local_round = state.local_rounds
            continue
        else:
            state.status = "completed"
            state.rng_state = rng.getstate()
            state.evaluated = [item.to_dict() for item in candidates]
            return OptimizationResult(rank_candidates(candidates), state)

        candidate_index = state.next_candidate_index
        state.next_candidate_index += 1
        candidate_id = (
            f"candidate-{candidate_index:03d}"
            if source in {"random", "baseline"}
            else f"local-{state.local_round - 1}-{candidate_index:03d}"
        )
        try:
            metrics = evaluate(dict(point))
            if not isinstance(metrics, dict):
                metrics = {
                    "status": "failed",
                    "failure": True,
                    "evaluation_error": "evaluate 必须返回 dict",
                }
        except Exception as exc:
            metrics = {
                "status": "failed",
                "failure": True,
                "evaluation_error": f"{type(exc).__name__}: {exc}",
            }
        candidate = _candidate_from_evaluation(
            candidate_id,
            point,
            metrics,
            source,
            baseline=state.baseline,
            bounds=state.bounds,
            constraints=constraints_obj,
            objectives=objective_specs,
            prior_candidates=candidates,
            failure_penalty=failure_penalty,
        )
        candidates.append(candidate)
        state.evaluated = [item.to_dict() for item in candidates]
        state.rng_state = rng.getstate()


def resume(
    state: SearchState | dict[str, Any],
    evaluate: Callable[[dict[str, float]], dict[str, Any]],
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> OptimizationResult:
    """Continue a previously cancelled/paused search from its checkpoint."""

    return optimize(
        {},
        {},
        evaluate,
        state=state,
        cancel_check=cancel_check,
    )


def propose(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    evaluate: Callable[[dict[str, float]], dict[str, Any]],
    seed: int = 42,
    count: int = 24,
    local_rounds: int = 2,
    *,
    objectives: Iterable[ObjectiveSpec | dict[str, Any]] | None = None,
    constraints: SearchConstraints | dict[str, Any] | None = None,
    fixed_structure: str | None = None,
    baseline_structure: str | None = None,
    max_parameter_delta: dict[str, float] | float | None = None,
    metric_constraints: Iterable[MetricConstraint | dict[str, Any]] | None = None,
    require_completed: bool = False,
    failure_penalty: float = 100.0,
    history: Iterable[Candidate | dict[str, Any]] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    state: SearchState | dict[str, Any] | None = None,
    search_id: str = "offline-search",
    return_result: bool = False,
    return_state: bool = False,
) -> list[Candidate] | OptimizationResult:
    """Backward-compatible list API with optional resumable result output."""

    result = optimize(
        baseline,
        bounds,
        evaluate,
        seed=seed,
        count=count,
        local_rounds=local_rounds,
        objectives=objectives,
        constraints=constraints,
        fixed_structure=fixed_structure,
        baseline_structure=baseline_structure,
        max_parameter_delta=max_parameter_delta,
        metric_constraints=metric_constraints,
        require_completed=require_completed,
        failure_penalty=failure_penalty,
        history=history,
        cancel_check=cancel_check,
        state=state,
        search_id=search_id,
    )
    if return_result or return_state:
        return result
    return result.candidates
