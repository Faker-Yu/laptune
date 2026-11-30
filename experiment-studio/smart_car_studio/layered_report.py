"""Human-readable, provenance-preserving view of a Codex run."""

from __future__ import annotations

from typing import Any


def _evidence(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        f"- `{item['source']}`"
        + (f" 第 {item['row']} 行" if "row" in item else "")
        + f" · `{item['field']}`：{item['interpretation']}"
        for item in items if isinstance(item, dict)
    ]


def _section(title: str, value: Any) -> list[str]:
    lines = [f"## {title}"]
    if not isinstance(value, dict):
        return lines + ["未完成；不得据此作因果判断或数值调参。", ""]
    lines += [f"**判断**：{value.get('judgment', '未说明')}"]
    if title.startswith("第二层"):
        lines += [f"**问题类别**：{value.get('category', '未判断')}"]
    if title.startswith("第三层"):
        lines += [f"**下一步类别**：{value.get('recommended_action', '未判断')}"]
    hypothesis = value.get("primary_hypothesis", {})
    lines += [f"**主假设**：{hypothesis.get('statement', '未说明')}"]
    lines += ["**数据依据**："] + _evidence(hypothesis.get("supporting_evidence"))
    lines += ["**反证或不足**："] + (
        _evidence(hypothesis.get("contradicting_evidence"))
        or [str(hypothesis.get("no_counterevidence_reason", "未说明"))]
    )
    if title.startswith("第一层"):
        lines += ["**可观察现象**："]
        for observation in value.get("observations", []):
            lines.append(f"- {observation['statement']}")
            lines.extend(_evidence(observation["evidence"]))
    lines += ["**替代解释**："]
    for item in value.get("alternative_hypotheses", []):
        lines.append(f"- {item['statement']}；区分预测：{item['distinguishing_prediction']}")
    lines += ["**理论与经验（只用于解释，不是当前车实测）**："]
    for item in value.get("references", []):
        lines.append(
            f"- `{item['id']}` 第 {item['line']} 行：{item['application']}；"
            f"适用：{item['applicability']}；限制：{item['limitation']}"
        )
    experiment = value.get("distinguishing_experiment", {})
    lines += [
        f"**最小区分实验**：改变 {experiment.get('change', '未说明')}；"
        f"固定 {experiment.get('fixed', '未说明')}；"
        f"预期 {experiment.get('expected', '未说明')}；"
        f"停止 {experiment.get('stop', '未说明')}",
        f"**缺失数据**：{', '.join(map(str, value.get('missing_data', []))) or '未报告'}",
    ]
    if title.startswith("第三层"):
        lines += [
            f"**复核结论**：{value.get('verdict', '未说明')}",
            f"**下一轮方案**：{value.get('next_experiment', {})}",
            f"**停止条件**：{value.get('stop_conditions', [])}",
            f"**回滚配置**：{value.get('rollback_config', {})}",
        ]
    return lines + [""]


def render_layered_report(summary: dict[str, Any]) -> str:
    layers = summary["layers"]
    lines = [
        f"# 实验 {summary.get('run_id') or '未知'}：离线三层分析",
        f"状态：{summary['status']}。{summary['completion_meaning']}",
        "数据来源为离线归档；不连接车辆、不应用参数。",
        "",
        "## 数据检查",
        ("阻断：" + "；".join(map(str, layers["data_check"]["blockers"]))
         if layers["data_check"]["blockers"] else "通过当前程序质量门。"),
        "",
    ]
    lines += _section("第一层：俯拍观察", layers["observation"])
    lines += _section("第二层：车载诊断", layers["diagnosis"])
    candidate = summary["reviews"].get("candidate", {}).get("analysis")
    lines += ["## 条件性优化器与沙盒"]
    if candidate:
        lines += [
            f"候选审查：{candidate.get('reason')}",
            f"接受候选：{candidate.get('accepted_candidates', [])}",
            f"拒绝候选：{candidate.get('rejected_candidates', [])}",
            f"物理沙盒：{candidate.get('sandbox_review', '未复核')}",
        ]
    else:
        lines += ["未进入参数候选审查；不得将规则报告或仿真结果当作候选验证。"]
    lines += [""]
    lines += _section("第三层：解决与安全复核", layers["solution"])
    if layers["solution"] is None:
        lines += [f"当前可执行的补数据/区分方案：{summary.get('deterministic_fallback_plan')}", ""]
    return "\n".join(lines).rstrip() + "\n"
