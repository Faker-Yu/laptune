from __future__ import annotations

import argparse
import json
from pathlib import Path

OFFLINE_DEFAULTS = {
    "offline_only": True,
    "real_vehicle_action_allowed": False,
    "network_access": "disabled",
    "human_review_required": True,
}


def _load_json(path: str | None) -> dict | None:
    if not path:
        return None
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON 文件必须是对象：{path}")
    return value


def _compare(run_dirs: list[str]) -> dict:
    from .offline_pipeline import run_offline_history
    return run_offline_history(run_dirs)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mac 离线智能车实验工作台（不连接车辆、不烧录、不 ARM）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("generate", "生成新的本地虚拟实验 run"),
        ("analyze", "分析本地 run 并输出报告"),
        ("propose", "兼容旧入口：生成并保存分析报告"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("run_dir")
        if name == "generate":
            command.add_argument("--track-id", default="ellipse")
            command.add_argument("--scenario-id", default="baseline")
            command.add_argument("--duration", type=float, default=12.0)
            command.add_argument("--period", type=float, default=0.1)
            command.add_argument("--seed", type=int, default=42)

    validate = sub.add_parser("validate", help="校验本地实验归档")
    validate.add_argument("run_dir")
    metrics = sub.add_parser("metrics", help="计算本地实验指标")
    metrics.add_argument("run_dir")

    orchestrate = sub.add_parser("orchestrate", help="生成离线 Agent 编排计划")
    orchestrate.add_argument("run_dir")
    orchestrate.add_argument("--sandbox-json")
    orchestrate.add_argument("--optimizer-json")

    handoff = sub.add_parser("codex-handoff", help="生成指定角色的分层交接材料")
    handoff.add_argument("run_dir")
    handoff.add_argument("stage", choices=("trajectory", "control", "candidate", "safety"))

    record = sub.add_parser("codex-record", help="独立归档实际返回的 Codex 角色分析")
    record.add_argument("run_dir")
    record.add_argument("handoff_json")
    record.add_argument("analysis_json")

    failed = sub.add_parser("codex-failed", help="记录角色未能完成，不冒充模型分析")
    failed.add_argument("run_dir")
    failed.add_argument("stage", choices=("trajectory", "control", "candidate", "safety"))
    failed.add_argument("reason")

    summary = sub.add_parser("codex-summary", help="归档分层模型审查状态与下一轮计划")
    summary.add_argument("run_dir")

    codex_optimize = sub.add_parser("codex-optimize", help="经模型诊断与程序双重门控的离线搜索")
    codex_optimize.add_argument("run_dir")

    codex_sandbox = sub.add_parser("codex-sandbox", help="主动运行 Rapier 浏览器沙盒原生扰动趋势")
    codex_sandbox.add_argument("run_dir")

    optimize = sub.add_parser("optimize", help="执行或审查固定结构的离线虚拟搜索")
    optimize.add_argument("run_dir")
    optimize.add_argument("--optimizer-json")
    optimize.add_argument("--budget", type=int, default=None)
    optimize.add_argument("--local-rounds", type=int, default=1)

    marker = sub.add_parser("marker-track", help="处理已导出的人工点或标记点轨迹")
    marker.add_argument("input")
    marker.add_argument("output")
    marker.add_argument("--min-confidence", type=float, default=0.35)

    sandbox = sub.add_parser("sandbox-replay", help="回放本地沙盒或实验归档数据")
    sandbox.add_argument("run_dir")
    sandbox.add_argument("--limit", type=int, default=600)

    compare = sub.add_parser("compare", help="比较两个或多个本地 run")
    compare.add_argument("run_dirs", nargs="+")

    e2e = sub.add_parser("run-offline-e2e", help="执行单个 run 的离线端到端检查")
    e2e.add_argument("run_dir", help="已有 run 目录，或待生成的新目录")
    e2e.add_argument("--run-id", default=None)
    e2e.add_argument("--track-id", default="ellipse")
    e2e.add_argument("--scenario-id", default="baseline")
    e2e.add_argument("--duration", type=float, default=12.0)
    e2e.add_argument("--period", type=float, default=0.1)
    e2e.add_argument("--seed", type=int, default=42)

    sub.add_parser("cases", help="运行固定的离线案例检查")
    export = sub.add_parser("export-report", help="保存本地分析报告 JSON")
    export.add_argument("run_dir")

    trajectory = sub.add_parser("trajectory", help="兼容旧入口：从点文件导出轨迹 CSV")
    trajectory.add_argument("input")
    trajectory.add_argument("output")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "validate":
        from .schemas import validate_run
        value = validate_run(args.run_dir)
    elif args.command == "metrics":
        from .metrics import compute_metrics
        value = compute_metrics(args.run_dir)
    elif args.command == "generate":
        from .virtual_data import VirtualExperimentConfig, generate_experiment
        config = VirtualExperimentConfig(
            run_id=args.run_id if hasattr(args, "run_id") and args.run_id else Path(args.run_dir).name,
            track_id=args.track_id, scenario_id=args.scenario_id,
            duration_s=args.duration, sample_period_s=args.period, seed=args.seed,
        )
        generated = generate_experiment(args.run_dir, config)
        value = {"status": "generated", "run_dir": str(generated)}
    elif args.command in {"analyze", "propose"}:
        from .report import build_report, save_report
        value = build_report(args.run_dir)
        if args.command != "analyze":
            save_report(args.run_dir)
    elif args.command == "orchestrate":
        from .agent_runtime import run_agent_for_directory
        sandbox = _load_json(args.sandbox_json)
        optimizer = _load_json(args.optimizer_json)
        value = run_agent_for_directory(
            args.run_dir,
            sandbox_result=sandbox,
            optimizer_result=optimizer,
        )
        if isinstance(value, dict) and "next_experiment" not in value:
            value["next_experiment"] = value.get("decision", {}).get("next_experiment")
        if isinstance(value, dict) and isinstance(value.get("decision"), dict):
            for field in ("optimizer_request", "optimizer_review", "sandbox_review"):
                value.setdefault(field, value["decision"].get(field))
    elif args.command == "codex-handoff":
        from .codex_handoff import prepare_handoff
        value = prepare_handoff(args.run_dir, args.stage)
    elif args.command == "codex-record":
        from .codex_handoff import record_review
        value = record_review(
            args.run_dir, _load_json(args.handoff_json), _load_json(args.analysis_json),
        )
    elif args.command == "codex-failed":
        from .codex_handoff import mark_review_failed
        value = mark_review_failed(args.run_dir, args.stage, args.reason)
    elif args.command == "codex-summary":
        from .codex_handoff import build_codex_summary
        value = build_codex_summary(args.run_dir)
    elif args.command == "codex-optimize":
        from .codex_handoff import run_codex_optimizer
        value = run_codex_optimizer(args.run_dir)
    elif args.command == "codex-sandbox":
        from .codex_handoff import run_codex_sandbox
        value = run_codex_sandbox(args.run_dir)
    elif args.command == "optimize":
        from .offline_pipeline import load_pipeline_result
        from .agent_flow import review_optimizer
        try:
            pipeline = load_pipeline_result(args.run_dir)
        except (ValueError, OSError, json.JSONDecodeError):
            from .offline_pipeline import run_offline_pipeline
            pipeline = run_offline_pipeline(args.run_dir)
        request = pipeline.get("decision", {}).get("optimizer_request")
        supplied = _load_json(args.optimizer_json)
        if supplied is None and isinstance(request, dict):
            from .virtual_data.search import run_virtual_search
            supplied = run_virtual_search(
                args.run_dir,
                request,
                count=args.budget,
                local_rounds=args.local_rounds,
            )
            (Path(args.run_dir) / "optimizer-result.json").write_text(
                json.dumps(supplied, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        value = {
            "optimizer_result": supplied,
            "optimizer_review": review_optimizer(request, supplied),
        }
    elif args.command == "marker-track":
        import csv
        from .marker_tracking import process_marker_observations
        source = Path(args.input)
        with source.open("r", encoding="utf-8", newline="") as handle:
            observations = list(csv.DictReader(handle))
        result = process_marker_observations(observations)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        value = {"output": str(output), **result}
    elif args.command == "sandbox-replay":
        from .replay import build_replay
        value = build_replay(args.run_dir, limit=args.limit)
    elif args.command == "compare":
        value = _compare(args.run_dirs)
    elif args.command == "run-offline-e2e":
        from .offline_pipeline import run_offline_pipeline
        target = Path(args.run_dir)
        if not target.exists():
            from .virtual_data import VirtualExperimentConfig, generate_experiment
            config = VirtualExperimentConfig(
                run_id=args.run_id or target.name, track_id=args.track_id,
                scenario_id=args.scenario_id, duration_s=args.duration,
                sample_period_s=args.period, seed=args.seed,
            )
            target = generate_experiment(target, config)
        value = run_offline_pipeline(target)
    elif args.command == "export-report":
        from .report import save_report
        output = save_report(args.run_dir)
        value = {"ok": True, "format": "json", "path": str(output)}
    elif args.command == "trajectory":
        rows = extract_trajectory(load_points(args.input))
        write_csv(args.output, rows)
        value = {"output": str(Path(args.output)), "samples": len(rows)}
    else:
        from .cases import evaluate_desktop_cases
        value = {
            "version": 1,
            "case_count": len(evaluate_desktop_cases()),
            "results": evaluate_desktop_cases(),
        }
    value.update(OFFLINE_DEFAULTS)
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
