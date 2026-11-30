from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..marker_tracking import (
    MarkerGroundTruth,
    ObservationConfig,
    generate_marker_ground_truth,
    observe_marker,
    process_marker_observations,
)
from ..metrics import compute_metrics
from ..schemas import write_json


@dataclass
class FaultConfig:
    vision_dropout_probability: float = 0.0
    overhead_dropout_probability: float = 0.0
    imu_bias_g: float = 0.0
    gyro_bias_rad_s: float = 0.0
    steering_bias_rad: float = 0.0
    steering_deadzone_rad: float = 0.0
    steering_delay_s: float = 0.08
    left_motor_deadzone: float = 0.04
    right_motor_deadzone: float = 0.04
    left_motor_delay_s: float = 0.0
    right_motor_delay_s: float = 0.0
    camera_offset_px: float = 0.0
    slip_ratio: float = 0.0
    battery_scale: float = 1.0
    time_error_s: float = 0.0
    saturation_after_s: float | None = None


@dataclass
class VirtualExperimentConfig:
    run_id: str = "virtual-run-0001"
    track_id: str = "ellipse"
    scenario_id: str = "baseline"
    duration_s: float = 12.0
    sample_period_s: float = 0.1
    seed: int = 42
    target_speed_mps: float = 0.8
    fault: FaultConfig = field(default_factory=FaultConfig)
    public_fault_assumption: FaultConfig = field(default_factory=FaultConfig)
    parameters: dict[str, Any] = field(default_factory=dict)
    timestamp: str = "2026-10-15T00:00:00Z"


TRACKS = {"straight", "ellipse", "s-bend", "tight", "combined"}
PUBLIC_MODEL_ID = "virtual-bicycle-pi-pd/v2"
MARKER_ID = 23
MARKER_SIDE_M = 0.10
HOMOGRAPHY = [[100.0, 0.0, 100.0], [0.0, 100.0, 60.0], [0.0, 0.0, 1.0]]
INVERSE_HOMOGRAPHY = [[0.01, 0.0, -1.0], [0.0, 0.01, -0.6], [0.0, 0.0, 1.0]]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else ["time"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _track(track_id: str, s: float) -> tuple[float, float, float, float, str]:
    """Reference centerline parameterized by arc-like progress s in meters."""
    if track_id == "straight":
        return s, 0.0, 0.0, 0.0, "straight"
    if track_id == "ellipse":
        phase = s / 1.25
        return 1.0 * math.cos(phase), 0.6 * math.sin(phase), math.atan2(0.6 * math.cos(phase), -math.sin(phase)), 0.0, "corner"
    if track_id == "s-bend":
        return s, 0.35 * math.sin(s * 1.8), math.atan2(0.63 * math.cos(s * 1.8), 1.0), 0.0, "s_bend"
    if track_id == "tight":
        phase = s / 0.45
        return 0.45 * math.cos(phase), 0.45 * math.sin(phase), phase + math.pi / 2, 0.0, "tight_corner"
    phase = s / 1.1
    if phase < 2.0:
        return phase, 0.0, 0.0, 0.0, "straight"
    local = phase - 2.0
    return 2.0 + 0.7 * math.cos(local), 0.7 * math.sin(local), local + math.pi / 2, 0.0, "combined_corner"


def _observed_lateral_error(
    track_id: str,
    x: float,
    y: float,
    *,
    duration_s: float,
    target_speed_mps: float,
) -> float:
    """根据公开赛道几何，从观测世界坐标估计带符号横向误差。"""

    max_s = max(8.0, abs(x) + abs(y) + duration_s * max(target_speed_mps, 0.1) * 1.5)
    sample_count = max(240, int(max_s / 0.02))
    best: tuple[float, float] | None = None
    for index in range(sample_count + 1):
        s = max_s * index / sample_count
        ref_x, ref_y, ref_heading, _, _ = _track(track_id, s)
        distance_sq = (x - ref_x) ** 2 + (y - ref_y) ** 2
        if best is None or distance_sq < best[0]:
            normal_x, normal_y = -math.sin(ref_heading), math.cos(ref_heading)
            signed = (x - ref_x) * normal_x + (y - ref_y) * normal_y
            best = (distance_sq, signed)
    return best[1] if best is not None else 0.0


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _validate(config: VirtualExperimentConfig) -> None:
    if config.track_id not in TRACKS:
        raise ValueError(f"track_id 必须是 {sorted(TRACKS)}")
    if not isinstance(config.seed, int) or not config.run_id:
        raise ValueError("seed 必须是整数，run_id 不得为空")
    if config.duration_s <= 0 or config.sample_period_s <= 0 or config.sample_period_s > config.duration_s:
        raise ValueError("duration_s/sample_period_s 不合法")
    fault = config.fault
    _validate_fault(config.public_fault_assumption)
    _validate_fault(fault)
    if config.target_speed_mps < 0 or not math.isfinite(config.target_speed_mps):
        raise ValueError("目标速度必须是有限的非负数")


def _validate_fault(fault: FaultConfig) -> None:
    probabilities = (fault.vision_dropout_probability, fault.overhead_dropout_probability)
    if any(not 0 <= value <= 1 for value in probabilities):
        raise ValueError("丢帧概率必须在 [0, 1]")
    if fault.battery_scale <= 0 or fault.slip_ratio < 0 or fault.steering_delay_s < 0:
        raise ValueError("battery_scale 必须为正，slip_ratio/delay 必须非负")
    numeric_faults = asdict(fault)
    if any(
        not math.isfinite(value) or value < 0
        for name, value in numeric_faults.items()
        if value is not None and name not in {
            "imu_bias_g", "gyro_bias_rad_s", "steering_bias_rad",
            "camera_offset_px", "time_error_s",
        }
    ):
        raise ValueError("故障参数必须是有限的非负数")
    if any(
        not math.isfinite(value)
        for value in numeric_faults.values() if value is not None
    ):
        raise ValueError("故障参数必须是有限数值")


def _parameters(config: VirtualExperimentConfig) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "control_structure": {
            "name": "kinematic_bicycle_with_differential_drive",
            "version": "virtual-1",
            "speed_controller": "left_right_pi",
            "steering_controller": "pd",
        },
        "periods_s": {"speed": config.sample_period_s, "steering": config.sample_period_s},
        "speed": {
            "target_mps": config.target_speed_mps, "left_kp": 1.1, "left_ki": 0.35,
            "right_kp": 1.1, "right_ki": 0.35, "integral_limit": 1.0,
        },
        "steering": {"kp": 1.8, "kd": 0.18, "output_limit_rad": 0.48},
        "vehicle": {"wheelbase_m": 0.25, "track_width_m": 0.16, "max_motor_mps": 1.2},
        "sensor": {"camera_width_px": 188, "camera_height_px": 120, "row_px": 90},
    }
    for key, value in config.parameters.items():
        if isinstance(value, dict) and isinstance(defaults.get(key), dict):
            defaults[key] = {**defaults[key], **value}
        else:
            defaults[key] = value
    return defaults


def _artifact(path: Path, *, units: dict[str, str], rate_hz: float, coverage: float = 1.0,
              missing_semantics: list[str] | None = None,
              relative_path: str | None = None) -> dict[str, Any]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = max(0, sum(1 for _ in handle) - 1)
    return {
        "path": relative_path or path.name,
        "sha256": digest, "size_bytes": path.stat().st_size, "rows": rows,
        "source": "synthetic", "units": units,
        "rate": {"nominal_hz": rate_hz, "observed_count": rows},
        "time_axis": {
            "field": "time", "clock_domain": "simulation",
            "start": 0.0, "end": round((rows - 1) / rate_hz, 6) if rows else 0.0,
        },
        "coverage": coverage,
        "missing_semantics": missing_semantics or ["valid", "missing"],
    }


def generate_experiment(
    output_dir: str | Path,
    config: VirtualExperimentConfig | None = None,
    *,
    truth_dir: str | Path | None = None,
) -> Path:
    """Generate a complete deterministic offline run; no vehicle I/O is performed."""
    config = config or VirtualExperimentConfig()
    _validate(config)
    root = Path(output_dir)
    if root.exists():
        raise FileExistsError(f"禁止覆盖已有实验目录：{root}")
    private = Path(truth_dir) if truth_dir is not None else root
    if truth_dir is not None:
        if private.exists() or private == root or root in private.parents or private in root.parents:
            raise FileExistsError(f"真值目录必须独立且不得覆盖：{private}")
        private.mkdir(parents=True)
    root.mkdir(parents=True)
    rng = random.Random(config.seed)
    params = _parameters(config)
    parameter_version = f"virtual-parameters-{hashlib.sha256(repr(params).encode()).hexdigest()[:12]}"
    created_at = config.timestamp
    fault = config.fault
    dt = config.sample_period_s
    steps = int(config.duration_s / dt) + 1
    truth: list[dict[str, Any]] = []
    telemetry: list[dict[str, Any]] = []
    vision: list[dict[str, Any]] = []
    imu: list[dict[str, Any]] = []
    marker_truth_rows: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []

    # State: kinematic bicycle pose, wheel speeds and PI/PD controller memory.
    x, y, heading, _, _ = _track(config.track_id, 0.0)
    speed = 0.0
    left_speed = right_speed = 0.0
    left_integral = right_integral = 0.0
    previous_heading_error = 0.0
    delayed_steering: list[float] = []
    progress = 0.0
    for index in range(steps):
        t = round(index * dt, 6)
        ref_x, ref_y, ref_heading, _, segment = _track(config.track_id, progress)
        dx, dy = x - ref_x, y - ref_y
        normal_x, normal_y = -math.sin(ref_heading), math.cos(ref_heading)
        lateral_error = dx * normal_x + dy * normal_y
        heading_error = _wrap(heading - ref_heading)
        camera_error = lateral_error + fault.camera_offset_px / 100.0
        target = float(params["speed"]["target_mps"])
        target_left = target - 0.02 * heading_error
        target_right = target + 0.02 * heading_error
        integral_limit = float(params["speed"]["integral_limit"])
        left_integral = max(-integral_limit, min(integral_limit, left_integral + (target_left - left_speed) * dt))
        right_integral = max(-integral_limit, min(integral_limit, right_integral + (target_right - right_speed) * dt))
        left_cmd = params["speed"]["left_kp"] * (target_left - left_speed) + params["speed"]["left_ki"] * left_integral
        right_cmd = params["speed"]["right_kp"] * (target_right - right_speed) + params["speed"]["right_ki"] * right_integral
        raw_steering = -(params["steering"]["kp"] * camera_error + params["steering"]["kd"] *
                         (heading_error - previous_heading_error) / dt)
        steering_limit = float(params["steering"]["output_limit_rad"])
        steering = max(-steering_limit, min(steering_limit, raw_steering))
        if abs(steering) < fault.steering_deadzone_rad:
            steering = 0.0
        steering = max(-steering_limit, min(steering_limit, steering + fault.steering_bias_rad))
        delayed_steering.append(steering)
        delay_steps = int(round(fault.steering_delay_s / dt))
        applied_steering = delayed_steering[-1 - delay_steps] if len(delayed_steering) > delay_steps else 0.0
        max_motor = float(params["vehicle"]["max_motor_mps"])
        left_drive = min(max_motor, max(0.0, left_cmd) * fault.battery_scale)
        right_drive = min(max_motor, max(0.0, right_cmd) * fault.battery_scale)
        left_drive = max(0.0, left_drive - fault.left_motor_deadzone)
        right_drive = max(0.0, right_drive - fault.right_motor_deadzone)
        fault_active = fault.saturation_after_s is not None and t >= fault.saturation_after_s
        if fault_active:
            left_drive *= 0.35
            right_drive *= 0.35
        # A finite actuator time constant avoids the alternating full-step PI response.
        left_speed += (left_drive - left_speed) * dt / (0.2 + fault.left_motor_delay_s + dt)
        right_speed += (right_drive - right_speed) * dt / (0.2 + fault.right_motor_delay_s + dt)
        speed = max(0.0, (left_speed + right_speed) / 2.0 * (1.0 - fault.slip_ratio))
        yaw_rate = speed / params["vehicle"]["wheelbase_m"] * math.tan(applied_steering)
        heading += yaw_rate * dt
        x += speed * math.cos(heading) * dt
        y += speed * math.sin(heading) * dt
        progress += speed * dt
        saturated = (abs(raw_steering) > steering_limit or left_cmd > max_motor
                     or right_cmd > max_motor or left_cmd < 0 or right_cmd < 0)
        truth.append({"time": t, "world_x_m": x, "world_y_m": y, "heading_rad": heading,
                      "lateral_error_m": lateral_error, "segment": segment, "speed_mps": speed})
        line_valid = rng.random() >= fault.vision_dropout_probability
        vision.append({"time": round(t + fault.time_error_s, 6),
                       "visual_error": round(camera_error * 100 + rng.gauss(0, 0.5), 6) if line_valid else "",
                       "line_valid": str(line_valid).lower(), "confidence": round(0.95 if line_valid else 0.0, 4)})
        telemetry.append({"time": round(t + fault.time_error_s, 6), "speed": round(speed + rng.gauss(0, 0.005), 6),
                          "target_speed": target, "left_wheel_speed": round(left_speed, 6),
                          "right_wheel_speed": round(right_speed, 6), "steering_command": round(applied_steering, 6),
                          "saturated": str(saturated).lower(), "fault_active": str(fault_active).lower()})
        imu.append({"time": round(t + fault.time_error_s, 6), "accel_x_g": round(rng.gauss(0, 0.01) + fault.imu_bias_g, 6),
                    "accel_y_g": round(rng.gauss(0, 0.01), 6), "accel_z_g": round(1 + rng.gauss(0, 0.01), 6),
                    "gyro_z_rad_s": round(yaw_rate + fault.gyro_bias_rad_s, 6), "valid": "true"})
        marker_truth_rows.append({"time": t, "center_x": x, "center_y": y, "heading": heading,
                                  "marker_id": MARKER_ID, "frame_index": index, "segment": segment})
        previous_heading_error = heading_error

    marker_truth = generate_marker_ground_truth(marker_truth_rows, marker_id=MARKER_ID, side_m=MARKER_SIDE_M)
    marker_truth_csv: list[dict[str, Any]] = []
    for item in marker_truth:
        marker_truth_csv.append({"time": item.time, "marker_id": item.marker_id, "side_m": item.side_m,
                                 "center_x": round(item.center_x, 6), "center_y": round(item.center_y, 6),
                                 "heading": round(item.heading, 6), "frame_index": item.frame_index})
        observation = observe_marker(
            item, HOMOGRAPHY,
            ObservationConfig(noise_px=0.35, miss_probability=fault.overhead_dropout_probability,
                              seed=config.seed),
            rng=rng,
        )
        observation["segment"] = item.segment
        observations.append(observation)
    public_marker = []
    for item in observations:
        public_marker.append({
            "time": item["time"], "frame_index": item["frame_index"], "marker_id": item["marker_id"],
            "expected_marker_id": MARKER_ID,
            "corner_1": json.dumps(item["corner_1"], separators=(",", ":")),
            "corner_2": json.dumps(item["corner_2"], separators=(",", ":")),
            "corner_3": json.dumps(item["corner_3"], separators=(",", ":")),
            "corner_4": json.dumps(item["corner_4"], separators=(",", ":")),
            "corners": json.dumps(item["corners"], separators=(",", ":")),
            "observation": json.dumps(
                {"marker_id": item["marker_id"], "corners": item["corners"]},
                separators=(",", ":"),
            ),
            "status": item["status"], "confidence": item["confidence"], "segment": item["segment"],
        })
    # Use marker_tracking's detector for the observed trajectory, then expose only derived public columns.
    detected = process_marker_observations(observations, calibration={"homography": INVERSE_HOMOGRAPHY})
    overhead = []
    for row in detected["trajectory"]:
        observed_x = row.get("world_x")
        observed_y = row.get("world_y")
        lateral_error = ""
        try:
            if row.get("valid_world") and observed_x is not None and observed_y is not None:
                lateral_error = round(
                    _observed_lateral_error(
                        config.track_id,
                        float(observed_x),
                        float(observed_y),
                        duration_s=config.duration_s,
                        target_speed_mps=config.target_speed_mps,
                    ),
                    6,
                )
        except (TypeError, ValueError):
            lateral_error = ""
        overhead.append({"time": row["time"], "image_x": row["image_x"] or "", "image_y": row["image_y"] or "",
                         "world_x": row["world_x"] or "", "world_y": row["world_y"] or "",
                         "heading": row["world_heading"] or "", "velocity_estimate": row["velocity_estimate"] or "",
                         "confidence": row.get("confidence", 0.0), "segment": row.get("segment", "unknown"),
                         "lateral_error": lateral_error, "valid_world": str(row.get("valid_world", False)).lower(),
                         "detection_status": row.get("status", "not_detected")})

    actuator_failure = any(
        row["fault_active"] == "true" and row["time"] >= fault.saturation_after_s + 0.5
        and row["speed"] < 0.5 * float(params["speed"]["target_mps"])
        for row in telemetry
    ) if fault.saturation_after_s is not None else False
    manifest = {
        "schema_version": "smart-car-offline/v1", "record_type": "RunManifest",
        "run_id": config.run_id, "timestamp": created_at, "created_at": created_at,
        "source_type": "synthetic", "track_id": config.track_id, "scenario_id": config.scenario_id,
        "random_seed": config.seed, "operator": "offline-virtual-data-generator",
        "firmware_version": "virtual-firmware-1", "parameter_version": parameter_version,
        "vehicle_profile_version": "virtual-vehicle-1",
        "status": "failed" if actuator_failure else "completed",
        "control_structure": "kinematic_bicycle_with_differential_drive:left_right_pi:steering_pd",
        "public_model_assumption": {
            "model_id": PUBLIC_MODEL_ID, "source": "declared_synthetic",
            "fault": asdict(config.public_fault_assumption),
            "scope": "counterfactual_synthetic_only",
        },
        "stop_reason": "actuator_response_failure" if actuator_failure else "completed",
        "ground_truth_separate": True, "raw_retained": False,
        "data_quality": {"status": "complete", "time_alignment": "identity", "synthetic": True},
        "artifacts": {},
        "raw_artifacts": [],
    }
    write_json(root / "vehicle-profile.json", {
        "schema_version": "smart-car-offline/v1", "record_type": "VehicleProfile", "created_at": created_at,
        "run_id": config.run_id,
        "vehicle_profile_version": "virtual-vehicle-1", "source": "assumption", "uncertainty": "high",
        "geometry": {"wheelbase_m": params["vehicle"]["wheelbase_m"], "track_width_m": params["vehicle"]["track_width_m"]},
        "actuators": {"max_steering_rad": params["steering"]["output_limit_rad"]}, "sensors": params["sensor"],
        "validity": {"track_id": config.track_id},
    })
    write_json(root / "parameters.json", {"schema_version": "smart-car-offline/v1", "record_type": "ParameterSnapshot",
                                          "created_at": created_at, "run_id": config.run_id,
                                          "parameter_version": parameter_version, **params})
    write_json(root / "firmware.json", {"schema_version": "smart-car-offline/v1", "record_type": "FirmwareSnapshot",
                                        "created_at": created_at, "run_id": config.run_id,
                                        "parameter_version": parameter_version, "firmware_version": "virtual-firmware-1",
                                        "control_structure": params["control_structure"], "log_format_version": "virtual-csv-2"})
    write_json(root / "overhead/calibration.json", {"schema_version": "smart-car-offline/v1",
                                                    "record_type": "Calibration", "created_at": created_at,
                                                    "source": "synthetic", "homography": INVERSE_HOMOGRAPHY,
                                                    "marker_id": MARKER_ID, "marker_side_m": MARKER_SIDE_M})
    _write_csv(root / "telemetry.csv", telemetry)
    _write_csv(root / "vision.csv", vision)
    _write_csv(root / "imu.csv", imu)
    _write_csv(root / "marker-detections.csv", public_marker)
    _write_csv(root / "overhead/trajectory.csv", overhead)
    # Legacy consumers read the trajectory at the run root; keep this alias
    # identical to the canonical overhead stream.
    _write_csv(root / "trajectory.csv", overhead)
    # Truth is intentionally confined to this private artifact and not registered in manifest.artifacts.
    _write_csv(private / "marker-ground-truth.csv", marker_truth_csv)
    write_json(private / "ground-truth.json", {"schema_version": "smart-car-offline/v1", "record_type": "GroundTruth",
                                               "created_at": created_at, "run_id": config.run_id,
                                               "marker_id": MARKER_ID, "injected_fault": asdict(fault),
                                               "samples": truth})
    metrics = compute_metrics(root)
    metrics.update({"schema_version": "smart-car-offline/v1", "created_at": created_at,
                    "record_type": "MetricSummary", "metric_status": "offline_verified",
                    "ground_truth_used_for_metrics": False, "missing_data": []})
    write_json(root / "metrics.json", metrics)
    public_specs = {
        "telemetry": ("telemetry.csv", {"time": "s", "speed": "m/s", "target_speed": "m/s", "steering_command": "rad"}),
        "vision": ("vision.csv", {"time": "s", "visual_error": "px", "confidence": "1"}),
        "imu": ("imu.csv", {"time": "s", "accel_x_g": "g", "gyro_z_rad_s": "rad/s"}),
        "marker_detections": ("marker-detections.csv", {"time": "s", "corners": "px", "confidence": "1"}),
        "overhead": ("overhead/trajectory.csv", {"time": "s", "image_x": "px", "world_x": "m", "velocity_estimate": "m/s"}),
    }
    for name, (relative, units) in public_specs.items():
        path = root / relative
        with path.open(encoding="utf-8", newline="") as handle:
            count = max(0, sum(1 for _ in handle) - 1)
        with path.open(encoding="utf-8", newline="") as handle:
            coverage = sum(
                1 for row in csv.DictReader(handle)
                if row.get("detection_status", "detected") not in {"not_detected", ""}
            ) / max(count, 1)
        manifest["artifacts"][name] = _artifact(
            path, units=units, rate_hz=1.0 / dt, coverage=coverage, relative_path=relative,
            missing_semantics=["valid", "missing", "dropped"] if coverage < 1.0 else ["valid", "missing"],
        )
    write_json(root / "manifest.json", manifest)
    return root
