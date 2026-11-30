"""Fixed offline cases. IDs intentionally do not encode tracks or faults."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from ..metrics import compute_metrics
from ..schemas import load_json, validate_run, write_json
from .generator import FaultConfig, VirtualExperimentConfig, generate_experiment


@dataclass(frozen=True)
class VirtualCase:
    case_id: str
    track_id: str
    seed: int
    fault: FaultConfig = field(default_factory=FaultConfig)
    parameters: dict = field(default_factory=dict)
    damage: str | None = None


CASES = (
    VirtualCase("vx-08f2", "straight", 101),
    VirtualCase("vx-b73a", "ellipse", 102),
    VirtualCase("vx-19d4", "s-bend", 103),
    VirtualCase("vx-e05c", "tight", 104),
    VirtualCase("vx-6a91", "combined", 105),
    VirtualCase("vx-2c48", "straight", 106, FaultConfig(vision_dropout_probability=0.2)),
    VirtualCase("vx-f157", "ellipse", 107, FaultConfig(vision_dropout_probability=0.5)),
    VirtualCase("vx-9be0", "s-bend", 108, FaultConfig(overhead_dropout_probability=0.1)),
    VirtualCase("vx-44a3", "tight", 109, FaultConfig(overhead_dropout_probability=0.25)),
    VirtualCase("vx-c028", "combined", 110, FaultConfig(steering_bias_rad=0.1)),
    VirtualCase("vx-53d9", "straight", 111, FaultConfig(steering_bias_rad=-0.1)),
    VirtualCase("vx-a716", "ellipse", 112, FaultConfig(steering_deadzone_rad=0.12)),
    VirtualCase("vx-0d82", "s-bend", 113, FaultConfig(steering_delay_s=0.3)),
    VirtualCase("vx-7e35", "tight", 114, FaultConfig(left_motor_deadzone=0.2)),
    VirtualCase("vx-d294", "combined", 115, FaultConfig(right_motor_deadzone=0.2)),
    VirtualCase("vx-3b61", "straight", 116, FaultConfig(left_motor_delay_s=0.3)),
    VirtualCase("vx-8c47", "ellipse", 117, FaultConfig(right_motor_delay_s=0.3)),
    VirtualCase("vx-15af", "s-bend", 118, FaultConfig(camera_offset_px=5.0)),
    VirtualCase("vx-f602", "tight", 119, FaultConfig(slip_ratio=0.25)),
    VirtualCase("vx-49dc", "combined", 120, FaultConfig(battery_scale=0.7)),
    VirtualCase("vx-ef31", "straight", 121, FaultConfig(saturation_after_s=0.5)),
    VirtualCase("vx-74b0", "ellipse", 122, FaultConfig(imu_bias_g=0.1, gyro_bias_rad_s=0.05)),
    VirtualCase("vx-26e9", "s-bend", 123, FaultConfig(time_error_s=0.05)),
    VirtualCase("vx-b540", "combined", 124, FaultConfig(
        vision_dropout_probability=0.2, battery_scale=0.75, saturation_after_s=1.0
    )),
    VirtualCase("vx-4d0f", "straight", 125, parameters={"speed": {
        "left_kp": 0.2, "right_kp": 0.2, "left_ki": 0.01, "right_ki": 0.01,
    }}),
    VirtualCase("vx-64ea", "ellipse", 126, parameters={"steering": {
        "kp": 0.2, "kd": 0.0,
    }}),
    VirtualCase("vx-3e17", "s-bend", 127, parameters={"steering": {
        "kp": 4.0, "kd": 0.0,
    }}),
    VirtualCase("vx-c771", "straight", 128, damage="time_reverse"),
    VirtualCase("vx-527d", "ellipse", 129, damage="truncate"),
    VirtualCase("vx-cc42", "s-bend", 130, damage="cross_stream_shift"),
)


def case_definitions() -> tuple[VirtualCase, ...]:
    return CASES


def generate_case(parent: str | Path, case_id: str) -> tuple[Path, Path]:
    """Return (public run, separate private truth); never overwrite either."""
    case = next((item for item in CASES if item.case_id == case_id), None)
    if case is None:
        raise ValueError("未知虚拟案例 ID")
    root = Path(parent)
    public = root / case_id / "public"
    private = root / case_id / "private"
    generate_experiment(
        public,
        VirtualExperimentConfig(
            run_id=case_id, scenario_id=case_id, track_id=case.track_id,
            seed=case.seed, duration_s=3.0, fault=case.fault,
            parameters=case.parameters,
        ),
        truth_dir=private,
    )
    if case.damage:
        import csv
        source = public / ("vision.csv" if case.damage == "cross_stream_shift" else "telemetry.csv")
        with source.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if case.damage == "time_reverse":
            rows[5]["time"] = rows[3]["time"]
        elif case.damage == "truncate":
            rows = rows[:-5]
        elif case.damage == "cross_stream_shift":
            for row in rows:
                row["time"] = str(round(float(row["time"]) + 0.05, 6))
        with source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    if case.parameters:
        with TemporaryDirectory(prefix="smart-car-public-reference-") as directory:
            reference = generate_experiment(
                Path(directory) / "reference",
                VirtualExperimentConfig(
                    run_id=f"reference-{case_id}", scenario_id=case_id,
                    track_id=case.track_id, seed=case.seed, duration_s=3.0,
                    fault=case.fault,
                ),
                truth_dir=Path(directory) / "private",
            )
            original = load_json(reference / "parameters.json")
            current = load_json(public / "parameters.json")
            selected = [
                f"{section}.{name}"
                for section, changes in case.parameters.items()
                if isinstance(changes, dict)
                for name, value in changes.items()
                if value != original.get(section, {}).get(name)
            ]
            write_json(public / "parameter-comparison.json", {
                "schema_version": "smart-car-synthetic-comparison/v1",
                "basis": "public_synthetic_ab_same_seed",
                "run_id": case_id,
                "track_id": case.track_id,
                "seed": case.seed,
                "control_structure": load_json(public / "manifest.json")["control_structure"],
                "changed_parameters": selected,
                "reference_parameters": {
                    name: original[section][key]
                    for name in selected for section, key in [name.split(".", 1)]
                },
                "current_parameters": {
                    name: current[section][key]
                    for name in selected for section, key in [name.split(".", 1)]
                },
                "reference_metrics": compute_metrics(reference),
                "current_metrics": compute_metrics(public),
                "limitation": "合成模型中的同种子对照；不是实车因果或物理沙盒验证",
            })
    return public, private


def evaluate_case(public_run: str | Path) -> dict:
    """Public metrics and structural quality only; no truth access."""
    root = Path(public_run)
    quality = validate_run(root)
    metrics = compute_metrics(root)
    return {"quality_valid": quality["valid"], "optimizer_eligible": not quality["optimizer_gate"]["block_optimizer"],
            "metrics": metrics}


def score_case(public_run: str | Path, private_truth: str | Path) -> dict:
    """Post-hoc oracle scoring only; never feed this result to the optimizer."""
    public = Path(public_run)
    private = Path(private_truth)
    if public == private or public in private.parents or private in public.parents:
        raise ValueError("真值必须与公开实验分离")
    manifest = load_json(public / "manifest.json")
    truth = load_json(private / "ground-truth.json")
    if manifest["run_id"] != truth["run_id"]:
        raise ValueError("真值与公开实验 ID 不一致")
    samples = truth["samples"]
    lateral = [float(row["lateral_error_m"]) for row in samples]
    return {
        "case_id": manifest["run_id"],
        "oracle_lateral_error_rms": math.sqrt(sum(value * value for value in lateral) / len(lateral)),
        "public": evaluate_case(public),
        "scope": "post_hoc_synthetic_truth_scoring_only",
    }
