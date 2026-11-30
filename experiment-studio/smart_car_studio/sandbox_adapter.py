"""主动调用浏览器物理沙盒，仅比较固定控制器下的教学模型扰动。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


DEFAULT_SANDBOX_ROOT = Path(__file__).resolve().parents[2] / "camera-car-sandbox"
TRACKS = ("straight", "oval", "s-bend", "hairpin")
SCENARIOS = ("baseline", "actuator_delay", "low_grip", "camera_disturbance")


class SandboxAdapterError(RuntimeError):
    """本地浏览器调用或结果校验失败。"""


def _number(name: str, value: float, lower: float, upper: float, *, exclusive=False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} 必须是有限数值")
    if (value <= lower if exclusive else value < lower) or value > upper:
        raise ValueError(f"{name} 必须在 {'(' if exclusive else '['}{lower}, {upper}] 内")
    return value


def run_comparison(
    output: str | Path,
    *,
    track: str = "oval",
    seed: int = 42,
    servo_delay_ms: float = 60,
    grip_scale: float = 0.7,
    camera_latency_ms: float = 60,
    camera_pixel_noise: float = 8,
    sandbox_root: str | Path = DEFAULT_SANDBOX_ROOT,
    node_executable: str | None = None,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """运行四个同种子场景并保存完整运行记录；不接受工作台 PID 参数。"""
    root = Path(sandbox_root).resolve()
    destination = Path(output).resolve()
    if not destination.is_relative_to(root) or destination.suffix != ".json":
        raise ValueError("输出只能是物理沙盒目录内的 JSON 文件")
    if destination.exists():
        raise FileExistsError(f"归档已存在，不能覆盖：{destination}")
    if track not in TRACKS or isinstance(seed, bool) or not isinstance(seed, int) or not -(2**31) <= seed < 2**31:
        raise ValueError("赛道或随机种子无效")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, int) or timeout_s <= 0:
        raise ValueError("timeout_s 必须是正整数")
    request = {
        "track": track,
        "seed": seed,
        "servoDelayMs": _number("servo_delay_ms", servo_delay_ms, 0, 300),
        "gripScale": _number("grip_scale", grip_scale, 0, 2, exclusive=True),
        "cameraLatencyMs": _number("camera_latency_ms", camera_latency_ms, 0, 300),
        "cameraPixelNoise": _number("camera_pixel_noise", camera_pixel_noise, 0, 40),
    }
    script = root / "scripts" / "active-comparison.mjs"
    if not script.is_file():
        raise SandboxAdapterError(f"沙盒运行器不存在：{script}")
    bundled_node = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node"
    node = node_executable or shutil.which("node") or (
        str(bundled_node) if bundled_node.is_file() else None
    )
    if not node:
        raise SandboxAdapterError("找不到 Node.js；请设置 PATH 或传入 node_executable")
    try:
        completed = subprocess.run(
            [node, str(script), json.dumps(request, separators=(",", ":"))],
            cwd=root, env=os.environ.copy(), capture_output=True, text=True,
            check=True, timeout=timeout_s,
        )
        report = json.loads(completed.stdout)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        raise SandboxAdapterError(f"浏览器沙盒调用失败：{detail}") from exc

    runs = report.get("runs") if isinstance(report, dict) else None
    if (not isinstance(report, dict)
            or report.get("basis") != "simulation_only"
            or report.get("real_vehicle_validation") is not False
            or report.get("pid_mapping_allowed") is not False
            or not isinstance(runs, list)
            or len(runs) != len(SCENARIOS)
            or tuple(item.get("scenario") for item in runs if isinstance(item, dict)) != SCENARIOS):
        raise SandboxAdapterError("浏览器结果的证据边界或场景数量无效")
    for item in runs:
        run = item.get("run")
        config = run.get("config") if isinstance(run, dict) else None
        if (not isinstance(run, dict) or run.get("status") not in ("completed", "failed")
                or not isinstance(run.get("metrics"), dict)
                or not isinstance(run.get("samples"), list)
                or not run["samples"]
                or not isinstance(config, dict)
                or config.get("track") != track
                or config.get("seed") != seed):
            raise SandboxAdapterError(f"场景结果不完整：{item.get('scenario')}")
    baseline = runs[0]["run"]["config"]
    expected = [
        {},
        {"vehicle": {"servoDelayMs": request["servoDelayMs"]}},
        {"bridge": {"disturbances": {"vehicle": {"gripScale": request["gripScale"]}}}},
        {"camera": {"latencyMs": request["cameraLatencyMs"]},
         "bridge": {"disturbances": {"sensor": {"camera": {
             "pixelNoise": request["cameraPixelNoise"]}}}}},
    ]

    def apply_patch(config: dict[str, Any], changes: dict[str, Any]) -> None:
        for key, value in changes.items():
            if isinstance(value, dict):
                apply_patch(config[key], value)
            else:
                config[key] = value

    for item, patch_value in zip(runs, expected):
        patched = json.loads(json.dumps(baseline))
        apply_patch(patched, patch_value)
        if item["run"]["config"] != patched or item.get("patch") != patch_value:
            raise SandboxAdapterError(f"非预期配置或 PID 差异：{item['scenario']}")
    if baseline.get("bridge", {}).get("mode") != "educational" or baseline.get("lab") != "track":
        raise SandboxAdapterError("基线不是教学循迹模式")

    baseline_metrics = runs[0]["run"]["metrics"]
    report["comparison"] = [
        {
            "scenario": item["scenario"],
            "vs": "baseline",
            "status": item["run"]["status"],
            "metric_delta": {
                key: value - baseline_metrics[key]
                for key, value in item["run"]["metrics"].items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
                and isinstance(baseline_metrics.get(key), (int, float))
                and math.isfinite(value) and math.isfinite(baseline_metrics[key])
            },
        }
        for item in runs[1:]
    ]

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, prefix=".sandbox-",
            suffix=".json", delete=False,
        ) as stream:
            temporary = stream.name
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.link(temporary, destination)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="主动调用本地浏览器物理沙盒")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--track", choices=TRACKS, default="oval")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--servo-delay-ms", type=float, default=60)
    parser.add_argument("--grip-scale", type=float, default=0.7)
    parser.add_argument("--camera-latency-ms", type=float, default=60)
    parser.add_argument("--camera-pixel-noise", type=float, default=8)
    parser.add_argument("--node", dest="node_executable")
    args = parser.parse_args()
    if args.output is None:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        args.output = DEFAULT_SANDBOX_ROOT / "qa-artifacts" / f"active-comparison-{timestamp}.json"
    report = run_comparison(**vars(args))
    print(json.dumps({
        "output": str(args.output.resolve()),
        "basis": report["basis"],
        "runs": [{ "scenario": item["scenario"], "status": item["run"]["status"],
                   "metrics": item["run"]["metrics"] } for item in report["runs"]],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
