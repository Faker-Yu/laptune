"""Independent synthetic A/B reruns after an optimizer proposal.

This consumes only declared public model assumptions. Private truth is saved
outside each public run and is never consulted for candidate selection.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from smart_car_studio.metrics import compute_metrics
from smart_car_studio.schemas import load_json, validate_run, write_json
from smart_car_studio.virtual_data.evaluator import (
    PARAMETER_METADATA,
    apply_tuning_parameters,
    flatten_tuning_parameters,
    public_model_assumption,
)
from smart_car_studio.virtual_data.generator import VirtualExperimentConfig, generate_experiment


DEFAULT_TRACKS = ("ellipse", "s-bend", "tight")
DEFAULT_SEEDS = (901, 902, 903, 904, 905)


def retest(
    run_dir: Path,
    output: Path,
    candidate_id: str,
    *,
    tracks: tuple[str, ...] = DEFAULT_TRACKS,
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
) -> dict[str, Any]:
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"拒绝覆盖已有复测：{output}")
    if not tracks or not seeds or len(set(tracks)) != len(tracks) or len(set(seeds)) != len(seeds):
        raise ValueError("赛道和种子必须非空且不重复")
    manifest = load_json(run_dir / "manifest.json")
    snapshot = load_json(run_dir / "parameters.json")
    result = load_json(run_dir / "optimizer-result.json")
    fault = public_model_assumption(manifest)
    if (result.get("run_id") != manifest.get("run_id")
            or result.get("fixed_structure") != manifest.get("control_structure")
            or result.get("basis") != "synthetic_model_assumption"):
        raise ValueError("优化器结果与公开实验不匹配")
    baseline = flatten_tuning_parameters(snapshot)
    if result.get("full_baseline_parameters") != baseline:
        raise ValueError("优化器基线与当前快照不一致")
    matches = [
        item for item in result.get("ranked_candidates", [])
        if item.get("candidate_id") == candidate_id and item.get("source") != "baseline"
    ]
    if len(matches) != 1 or not matches[0].get("feasible") or matches[0].get("failed"):
        raise ValueError("候选不存在或未通过约束")
    proposed = matches[0]["parameters"]
    allowed = set(result.get("approved_parameter_names", []))
    if (set(proposed) != set(baseline)
            or any(proposed[name] != baseline[name] for name in set(baseline) - allowed)):
        raise ValueError("候选修改了未批准参数")
    candidate_snapshot = apply_tuning_parameters(snapshot, proposed)
    target = float(snapshot["speed"]["target_mps"])
    rows = []
    for track in tracks:
        for seed in seeds:
            metrics = []
            for label, values in (("baseline", snapshot), ("candidate", candidate_snapshot)):
                run_id = f"{label}-{track}-{seed}"
                model_parameters = {
                    key: value for key, value in values.items() if key not in PARAMETER_METADATA
                }
                directory = generate_experiment(
                    output / "public" / run_id,
                    VirtualExperimentConfig(
                        run_id=run_id, scenario_id="independent_synthetic_retest",
                        track_id=track, seed=seed, duration_s=3.0, sample_period_s=0.1,
                        target_speed_mps=target, fault=fault, parameters=model_parameters,
                    ),
                    truth_dir=output / "private" / run_id,
                )
                quality = validate_run(directory)
                metric = compute_metrics(directory)
                metrics.append({"run_dir": str(directory), "valid": quality["valid"],
                                "status": metric.get("status"),
                                "speed_error_rms": metric.get("speed_error_rms"),
                                "lateral_error_rms": metric.get("lateral_error_rms"),
                                "saturation_ratio": metric.get("saturation_ratio")})
            before, after = metrics
            comparable = (before["valid"] and after["valid"]
                          and before["status"] == after["status"] == "completed")
            rows.append({
                "track": track, "seed": seed,
                "baseline": before, "candidate": after,
                "comparable": comparable,
                "speed_improved": (
                    after["speed_error_rms"] < before["speed_error_rms"]
                    if comparable else None
                ),
                "lateral_not_worse": (
                    after["lateral_error_rms"] <= before["lateral_error_rms"] + 1e-6
                    if comparable else None
                ),
            })
    report = {
        "schema_version": "smart-car-synthetic-retest/v1",
        "source_run_id": manifest["run_id"], "candidate_id": candidate_id,
        "basis": "independent_synthetic_model_only",
        "real_vehicle_validation": False, "pid_mapping_to_rapier": False,
        "search_seeds": result.get("holdout_seeds", []),
        "retest_seeds": list(seeds), "tracks": list(tracks),
        "pairs": rows,
        "comparable_pairs": sum(row["comparable"] for row in rows),
        "speed_improved_pairs": sum(row["speed_improved"] is True for row in rows),
        "lateral_not_worse_pairs": sum(row["lateral_not_worse"] is True for row in rows),
        "jointly_improved_pairs": sum(
            row["speed_improved"] is True and row["lateral_not_worse"] is True
            for row in rows
        ),
    }
    report["disposition"] = (
        "eligible_for_human_review"
        if report["comparable_pairs"] == len(rows)
        and report["jointly_improved_pairs"] == len(rows)
        else "reject_or_redesign_candidate"
    )
    write_json(output / "report.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="候选参数独立合成配对复测")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("output", type=Path, help="必须是不存在的新目录")
    parser.add_argument("candidate_id")
    args = parser.parse_args()
    report = retest(args.run_dir, args.output, args.candidate_id)
    print(json.dumps({
        "report": str(args.output / "report.json"),
        "comparable_pairs": report["comparable_pairs"],
        "speed_improved_pairs": report["speed_improved_pairs"],
        "lateral_not_worse_pairs": report["lateral_not_worse_pairs"],
        "disposition": report["disposition"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
