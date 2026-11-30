"""本地理论/经验知识库的轻量选择器。

这里不把 Markdown 直接当作规则执行。选择器只返回带角色和适用边界的
引用，供 Codex Agent 在诊断报告中审计；当前车辆数据仍然优先。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any


DEFAULT_KNOWLEDGE_ROOT = Path(__file__).resolve().parents[2] / "knowledge"


@dataclass(frozen=True)
class KnowledgeEntry:
    identifier: str
    role: str
    topic: str
    path: str
    keywords: tuple[str, ...]
    limitation: str

    def to_dict(self, *, reason: str, score: int) -> dict[str, Any]:
        return {
            "id": self.identifier,
            "role": self.role,
            "topic": self.topic,
            "path": self.path,
            "selection_reason": reason,
            "match_score": score,
            "applicability": "指导假设和实验设计，不是当前车辆实测证据",
            "limitation": self.limitation,
        }


_CATALOG = (
    KnowledgeEntry(
        "THEORY-PID", "theory_guidance", "pid",
        "knowledge/theory/pid.md",
        ("pid", "gain", "parameter", "saturation", "integral", "steering", "speed"),
        "必须同时核对公式、采样周期、误差单位、输出单位和下游限幅。",
    ),
    KnowledgeEntry(
        "THEORY-DISCRETE", "theory_guidance", "discrete-control",
        "knowledge/theory/discrete-control.md",
        ("time", "timestamp", "sampling", "delay", "gap", "alignment", "period"),
        "不能用低频遥测替代控制周期，也不能把接收间隔当作物理采样周期。",
    ),
    KnowledgeEntry(
        "THEORY-VISION", "theory_guidance", "vision-geometry",
        "knowledge/theory/vision-geometry.md",
        ("vision", "visual", "pixel", "camera", "line", "row", "lookahead"),
        "像素误差不自动等于米制横向误差，必须保留相机几何和有效性。",
    ),
    KnowledgeEntry(
        "THEORY-IMU", "theory_guidance", "imu-and-cascade",
        "knowledge/theory/imu-and-cascade.md",
        ("imu", "gyro", "yaw", "rate", "cascade", "inner", "outer", "structure"),
        "没有实际被控量反馈时，不能把命令量称为真实角度内环反馈。",
    ),
    KnowledgeEntry(
        "THEORY-IDENTIFICATION", "theory_guidance", "system-identification",
        "knowledge/theory/system-identification.md",
        ("model", "identify", "delay", "deadzone", "actuator", "sandbox", "calibration"),
        "一次拟合不能证明唯一真实物理参数，必须用留出数据检查预测。",
    ),
    KnowledgeEntry(
        "THEORY-OPTIMIZATION", "theory_guidance", "optimization",
        "knowledge/theory/optimization.md",
        ("optimizer", "search", "candidate", "objective", "constraint", "budget", "parameter"),
        "只在固定控制结构和可计算指标下搜索参数，不直接优化原始波形。",
    ),
    KnowledgeEntry(
        "THEORY-DYNAMICS", "theory_guidance", "vehicle-dynamics",
        "knowledge/theory/vehicle-dynamics.md",
        ("slip", "drift", "grip", "tire", "wheel", "vehicle", "corner", "saturation"),
        "运动学或教学轮胎模型不能直接当作当前车辆动力学真值。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-STRAIGHT", "experience_guidance", "straight-line",
        "knowledge/experience/straight-line.md",
        ("straight", "蛇形", "偏", "oscillation", "sway", "baseline", "speed"),
        "直道现象具有多原因，不能看到蛇形就直接降低 P。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-CORNER", "experience_guidance", "cornering",
        "knowledge/experience/cornering.md",
        ("corner", "弯", "entry", "exit", "understeer", "overshoot", "curve"),
        "不同车型、速度和弯道几何的经验不能直接迁移为数值。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-STEERING", "experience_guidance", "steering",
        "knowledge/experience/steering.md",
        ("steering", "servo", "command", "return", "hysteresis", "turn"),
        "舵机命令不是实测舵角，先排中位、行程、回差和供电。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-SLIP", "experience_guidance", "wheel-slip",
        "knowledge/experience/wheel-slip.md",
        ("slip", "wheel", "encoder", "grip", "drift", "speed", "trajectory"),
        "没有独立位移/速度参考时只能报告不一致，不能确认打滑。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-VISION", "experience_guidance", "vision-failure",
        "knowledge/experience/vision-failure.md",
        ("vision", "line", "lost", "camera", "threshold", "frame", "pixel"),
        "视觉有效不等于识别正确，需保留原图和中间结果。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-IMU", "experience_guidance", "imu-debugging",
        "knowledge/experience/imu-debugging.md",
        ("imu", "gyro", "bias", "drift", "temperature", "vibration"),
        "静止零偏检查不能替代动态轴向、延迟和温漂验证。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-MECHANICAL", "experience_guidance", "mechanical-checks",
        "knowledge/experience/mechanical-checks.md",
        ("hardware", "mechanical", "motor", "servo", "battery", "mount", "calibration"),
        "机械排查结果必须版本化，不能用 PID 长期补偿未确认的硬件问题。",
    ),
    KnowledgeEntry(
        "EXPERIENCE-COMPETITION", "experience_guidance", "competition-practice",
        "knowledge/experience/competition-practice.md",
        ("competition", "track", "repeat", "run", "pit", "experiment"),
        "比赛经验主要用于排查顺序和实验设计，不是当前车规律。",
    ),
)


def _tokens(report: dict[str, Any], decision: dict[str, Any]) -> set[str]:
    text = " ".join(
        str(value)
        for value in (
            report.get("control_structure"),
            decision.get("diagnosis_level"),
            decision.get("recommended_action", {}).get("type"),
            decision.get("primary_hypothesis", {}).get("statement"),
            decision.get("primary_hypothesis", {}).get("category"),
            report.get("track_id"),
            report.get("scenario_id"),
        )
        if value is not None
    ).lower()
    metrics = report.get("metrics")
    if isinstance(metrics, dict):
        text += " " + " ".join(str(key).lower() for key in metrics)
    return set(text.replace("_", " ").replace("-", " ").split())


def load_entries(root: str | Path | None = None) -> list[KnowledgeEntry]:
    """只返回实际存在的本地资料，避免报告引用不存在的路径。"""

    base = Path(root or DEFAULT_KNOWLEDGE_ROOT)
    return [
        entry for entry in _CATALOG
        if (base / entry.path.removeprefix("knowledge/")).is_file()
    ]


def select_references(
    report: dict[str, Any],
    decision: dict[str, Any],
    *,
    root: str | Path | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """按当前问题选择少量理论和经验引用，而不是把整个知识库塞给模型。"""

    tokens = _tokens(report, decision)
    scored: list[tuple[int, KnowledgeEntry]] = []
    for entry in load_entries(root):
        score = sum(
            1
            for keyword in entry.keywords
            if keyword.lower() in tokens or keyword.lower() in " ".join(tokens)
        )
        if entry.topic == "optimization" and decision.get("optimizer_request") is not None:
            score += 5
        if entry.topic in {"discrete-control", "system-identification"} and (
            decision.get("diagnosis_level") in {"data_quality", "blocked", "parameter_search"}
        ):
            score += 2
        if score:
            scored.append((score, entry))

    scored.sort(key=lambda item: (-item[0], item[1].identifier))
    selected: list[dict[str, Any]] = []
    roles = {"theory_guidance": 0, "experience_guidance": 0}
    for score, entry in scored:
        if len(selected) >= max(1, limit):
            break
        # 保证有机会同时呈现理论和经验，避免单一来源支配判断。
        if roles[entry.role] >= max(1, limit // 2) and len(selected) < limit - 1:
            continue
        selected.append(entry.to_dict(
            reason=f"与 {decision.get('diagnosis_level')} / "
                   f"{decision.get('recommended_action', {}).get('type')} 相关",
            score=score,
        ))
        roles[entry.role] += 1

    return selected


def stage_references(stage: str, *, root: str | Path | None = None) -> list[dict[str, Any]]:
    """Provide small, verifiable excerpts without exposing other-stage evidence."""
    choices = {
        "trajectory": ("THEORY-VISION", "THEORY-DYNAMICS", "EXPERIENCE-STRAIGHT", "EXPERIENCE-CORNER"),
        "control": ("THEORY-PID", "THEORY-DISCRETE", "THEORY-VISION", "THEORY-IMU",
                    "EXPERIENCE-STEERING", "EXPERIENCE-VISION", "EXPERIENCE-SLIP",
                    "EXPERIENCE-IMU", "EXPERIENCE-MECHANICAL"),
        "candidate": ("THEORY-OPTIMIZATION", "THEORY-IDENTIFICATION", "EXPERIENCE-COMPETITION"),
        "safety": ("THEORY-OPTIMIZATION", "EXPERIENCE-COMPETITION"),
    }
    if stage not in choices:
        raise ValueError(f"Unknown knowledge stage: {stage}")
    base = Path(root or DEFAULT_KNOWLEDGE_ROOT)
    entries = {item.identifier: item for item in load_entries(base)}
    result = []
    for identifier in choices[stage]:
        entry = entries.get(identifier)
        if entry is None:
            continue
        source = base / entry.path.removeprefix("knowledge/")
        lines = source.read_text(encoding="utf-8").splitlines()
        sections = []
        for index, line in enumerate(lines):
            if not re.match(r"^## \d+\.", line):
                continue
            section_number = int(line[3:].split(".", 1)[0])
            if section_number not in {1, 3, 5, 6, 7}:
                continue
            end = next((next_index for next_index in range(index + 1, len(lines))
                        if lines[next_index].startswith("## ")), len(lines))
            sections.append({
                "heading": line[3:].strip(),
                "line": index + 1,
                "excerpt": " ".join(part.strip() for part in lines[index + 1:end]
                                    if part.strip())[:180],
            })
        result.append({
            "id": identifier, "role": entry.role, "path": entry.path,
            "limitation": entry.limitation, "sections": sections,
        })
    return result
