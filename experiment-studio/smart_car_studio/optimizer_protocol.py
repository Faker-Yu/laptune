from __future__ import annotations

import json
import hashlib
import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any, Literal


SearchStatus = Literal["pending", "running", "paused", "cancelled", "completed", "failed"]


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _jsonable(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def _tuple_state(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_tuple_state(item) for item in value)
    return value


@dataclass(frozen=True)
class ObjectiveSpec:
    """One minimization/maximization objective used by the offline optimizer."""

    metric: str
    direction: Literal["minimize", "maximize"] = "minimize"
    weight: float = 1.0
    missing_value: float | None = None
    scale: float = 1.0

    def __post_init__(self) -> None:
        if not self.metric or self.direction not in {"minimize", "maximize"}:
            raise ValueError("Invalid objective name/direction")
        if _finite(self.weight) is None or self.weight < 0:
            raise ValueError("Objective weight must be finite and nonnegative")
        if _finite(self.scale) is None or self.scale <= 0:
            raise ValueError("Objective scale must be finite and positive")

    def normalized_value(self, metrics: dict[str, Any]) -> float | None:
        value = _finite(metrics.get(self.metric))
        # A missing_value is retained for protocol compatibility, but it is
        # never used as a measured objective. Missing/NaN/Inf must not become
        # an artificial zero-error result.
        if value is None:
            return None
        value /= self.scale
        return _finite(value if self.direction == "minimize" else -value)


@dataclass(frozen=True)
class MetricConstraint:
    metric: str
    operator: Literal["<=", ">=", "<", ">", "=="] = "<="
    value: float = 0.0
    tolerance: float = 0.0

    def __post_init__(self) -> None:
        if not self.metric or self.operator not in {"<=", ">=", "<", ">", "=="}:
            raise ValueError("Invalid metric constraint")
        if _finite(self.value) is None or _finite(self.tolerance) is None or self.tolerance < 0:
            raise ValueError("Constraint values must be finite; tolerance must be nonnegative")

    def check(self, metrics: dict[str, Any]) -> str | None:
        actual = _finite(metrics.get(self.metric))
        if actual is None:
            return f"缺少或无效指标 {self.metric}"
        limit = float(self.value)
        tolerance = abs(float(self.tolerance))
        passed = {
            "<=": actual <= limit + tolerance,
            ">=": actual >= limit - tolerance,
            "<": actual < limit + tolerance,
            ">": actual > limit - tolerance,
            "==": abs(actual - limit) <= tolerance,
        }[self.operator]
        if passed:
            return None
        return (
            f"指标约束失败：{self.metric}={actual:g} "
            f"{self.operator} {limit:g}（容差 {tolerance:g}）"
        )


@dataclass(frozen=True)
class SearchConstraints:
    """Constraints that apply to a fixed control structure.

    `fixed_structure` is descriptive and auditable. The optimizer never changes
    a structure; it only samples numeric parameters declared in `bounds`.
    """

    fixed_structure: str | None = None
    baseline_structure: str | None = None
    max_parameter_delta: dict[str, float] = field(default_factory=dict)
    metric_constraints: tuple[MetricConstraint, ...] = ()
    require_completed: bool = False

    def __post_init__(self) -> None:
        for name in (self.fixed_structure, self.baseline_structure):
            if name is not None and (not isinstance(name, str) or not name.strip()):
                raise ValueError("Structure must be a nonempty string")
        if self.baseline_structure and not self.fixed_structure:
            raise ValueError("baseline_structure requires fixed_structure")
        if self.baseline_structure and self.fixed_structure != self.baseline_structure:
            raise ValueError("Baseline structure differs from fixed structure")
        if any(_finite(v) is None or v < 0 for v in self.max_parameter_delta.values()):
            raise ValueError("Parameter deltas must be finite and nonnegative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "fixed_structure": self.fixed_structure,
            "baseline_structure": self.baseline_structure,
            "max_parameter_delta": dict(self.max_parameter_delta),
            "metric_constraints": [asdict(item) for item in self.metric_constraints],
            "require_completed": self.require_completed,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "SearchConstraints":
        if not value:
            return cls()
        constraints = tuple(
            MetricConstraint(**item)
            for item in value.get("metric_constraints", [])
        )
        return cls(
            fixed_structure=value.get("fixed_structure"),
            baseline_structure=value.get("baseline_structure"),
            max_parameter_delta={
                str(key): float(item)
                for key, item in value.get("max_parameter_delta", {}).items()
            },
            metric_constraints=constraints,
            require_completed=bool(value.get("require_completed", False)),
        )


@dataclass
class SearchState:
    """JSON-serializable checkpoint for cancellation and later resumption."""

    search_id: str
    status: SearchStatus = "pending"
    seed: int = 42
    phase: str = "random"
    total_budget: int = 0
    random_points: list[dict[str, float]] = field(default_factory=list)
    random_index: int = 0
    pending_points: list[dict[str, float]] = field(default_factory=list)
    local_round: int = 0
    local_index: int = 0
    evaluated: list[dict[str, Any]] = field(default_factory=list)
    baseline: dict[str, float] = field(default_factory=dict)
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)
    objectives: list[dict[str, Any]] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)
    local_rounds: int = 0
    next_candidate_index: int = 0
    cancelled_reason: str | None = None
    failure: str | None = None
    rng_state: Any = None
    schema_version: int = 2
    failure_penalty: float = 100.0
    history_count: int = 0
    integrity_sha256: str | None = None

    def seal(self) -> None:
        """Detect accidental checkpoint edits, not malicious re-signing."""
        payload = self.to_dict()
        payload.pop("integrity_sha256")
        self.integrity_sha256 = hashlib.sha256(
            json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
        ).hexdigest()

    def verify_integrity(self) -> None:
        expected = self.integrity_sha256
        if self.schema_version != 2 or not expected:
            raise ValueError("Checkpoint lacks supported version/integrity; restart search")
        payload = self.to_dict()
        payload.pop("integrity_sha256")
        actual = hashlib.sha256(
            json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
        ).hexdigest()
        if actual != expected:
            raise ValueError("Checkpoint integrity mismatch")

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["bounds"] = {
            key: [float(pair[0]), float(pair[1])] for key, pair in self.bounds.items()
        }
        value["rng_state"] = _jsonable(self.rng_state)
        return _jsonable(value)

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, sort_keys=True, allow_nan=False)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "SearchState":
        raw_bounds = value.get("bounds", {})
        bounds = {
            str(key): (float(pair[0]), float(pair[1]))
            for key, pair in raw_bounds.items()
        }
        return cls(
            search_id=str(value.get("search_id", "offline-search")),
            status=value.get("status", "pending"),
            seed=int(value.get("seed", 42)),
            phase=str(value.get("phase", "random")),
            total_budget=int(value.get("total_budget", 0)),
            random_points=[dict(item) for item in value.get("random_points", [])],
            random_index=int(value.get("random_index", 0)),
            pending_points=[dict(item) for item in value.get("pending_points", [])],
            local_round=int(value.get("local_round", 0)),
            local_index=int(value.get("local_index", 0)),
            evaluated=[dict(item) for item in value.get("evaluated", [])],
            baseline={str(key): float(item) for key, item in value.get("baseline", {}).items()},
            bounds=bounds,
            objectives=[dict(item) for item in value.get("objectives", [])],
            constraints=dict(value.get("constraints", {})),
            local_rounds=int(value.get("local_rounds", 0)),
            next_candidate_index=int(value.get("next_candidate_index", 0)),
            cancelled_reason=value.get("cancelled_reason"),
            failure=value.get("failure"),
            rng_state=_tuple_state(value.get("rng_state")),
            schema_version=value.get("schema_version", 1),
            failure_penalty=value.get("failure_penalty", 100.0),
            history_count=value.get("history_count", 0),
            integrity_sha256=value.get("integrity_sha256"),
        )

    @classmethod
    def from_json(cls, value: str) -> "SearchState":
        return cls.from_dict(json.loads(value))


@dataclass
class OptimizationResult:
    candidates: list[Any]
    state: SearchState

    @property
    def status(self) -> SearchStatus:
        return self.state.status

    @property
    def cancelled(self) -> bool:
        return self.state.status == "cancelled"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "cancelled": self.cancelled,
            "candidates": [
                item.to_dict() if hasattr(item, "to_dict") else item
                for item in self.candidates
            ],
            "state": self.state.to_dict(),
        }


def random_points(
    baseline: dict[str, float],
    bounds: dict[str, tuple[float, float]],
    *,
    seed: int,
    count: int,
) -> list[dict[str, float]]:
    """Create deterministic points, retaining baseline as the first point."""

    rng = random.Random(seed)
    points = [dict(baseline)]
    for _ in range(max(0, count - 1)):
        points.append({**baseline, **{
            key: low + rng.random() * (high - low)
            for key, (low, high) in bounds.items()
        }})
    return points
