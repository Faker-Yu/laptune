# Smart Car Experiment Studio

Mac-only offline analysis workspace for the camera-group smart car project.

This package does not connect to a vehicle, flash firmware, arm outputs, or
control a car. It consumes exported experiment folders, synthetic data, and
later calibrated vehicle profiles.

## Quick start

```sh
# From the LapTune repository root
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli --help
PYTHONPATH=experiment-studio python3 -m smart_car_studio.server --port 8765 \
  --experiments-root experiment-studio/examples
```

Open `http://127.0.0.1:8765`. The browser console is served by the same
standard-library HTTP server; it reads the configured experiment root from
`/api/health` and can scan, replay, compare, and inspect archived Agent
sessions.

The implementation uses Python's standard library in the first offline
version. Optional OpenCV support is detected at runtime for video decoding;
CSV/JSON trajectory inputs work without third-party packages.

## Commands

```sh
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli generate /tmp/smart-car-run \
  --track-id combined --duration 12 --period 0.1 --seed 17
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli validate experiment-studio/examples/run-0001
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli metrics experiment-studio/examples/run-0001
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli run-offline-e2e /tmp/smart-car-e2e \
  --track-id combined --duration 12 --period 0.1 --seed 17
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli optimize /tmp/smart-car-e2e
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli compare /tmp/smart-car-e2e experiment-studio/examples/run-0001
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli export-report /tmp/smart-car-e2e
PYTHONPATH=experiment-studio python3 -m smart_car_studio.cli trajectory points.jsonl trajectory.csv
```

Other available commands are `analyze`, `propose`, `orchestrate`, `marker-track`,
`sandbox-replay`, and `cases`. The output is evidence for Codex Agent review,
not an automatic approval to change real-car parameters.

`run-offline-e2e` executes the complete synthetic path:

```text
virtual run → marker/trajectory data → quality gate → metrics
→ three-layer Agent plan → fixed-structure optimizer
→ candidate review → archived next experiment and reports
```

The generated directory contains `agent-session.json`,
`offline-pipeline.json`, and, when the quality gate permits the search,
`optimizer-result.json`. The pipeline records `ground_truth_used=false`;
hidden `ground-truth.json` is used only by test evaluators and is not an Agent
input.

The HTTP API exposes the same offline operations:

```text
POST /api/generate
POST /api/validate
POST /api/analyze
POST /api/orchestrate
POST /api/optimizer
POST /api/sandbox/replay
GET  /api/health
GET  /api/runs
GET  /api/agent/session
GET  /api/knowledge
GET  /api/compare
```

All routes inherit `offline_only=true`,
`real_vehicle_action_allowed=false`, `network_access=disabled`, and
`human_review_required=true`.

## T014 俯拍轨迹处理

T014 是独立的离线俯拍轨迹处理模块，不连接车辆、不烧录固件，也不依赖
大型视觉模型。人工点击得到的点可以保存为 JSON、JSONL 或 CSV，再由标准库
完成时间归一化、像素到世界坐标投影、航向、速度、赛段和异常帧输出。

```sh
# 在 LapTune 仓库根目录执行
PYTHONPATH=experiment-studio python3 -m smart_car_studio.trajectory_cli diagnostics
PYTHONPATH=experiment-studio python3 -m smart_car_studio.trajectory_cli points \
  clicks.json trajectory.json
PYTHONPATH=experiment-studio python3 -m smart_car_studio.trajectory_cli points \
  clicks.csv trajectory.csv --max-speed 2.0 --max-time-gap 0.2
PYTHONPATH=experiment-studio python3 -m smart_car_studio.trajectory_cli probe-video overhead.mp4
PYTHONPATH=experiment-studio python3 -m smart_car_studio.trajectory_cli detect-video \
  overhead.mp4 trajectory.json --color-min 150,0,0 --color-max 255,140,140
```

`trajectory.json` 包含 `trajectory`、`anomalies` 和 `diagnostics`。输出 CSV
旁边会生成同名的 `.anomalies.json`。视频元信息探测和逐帧处理需要
`opencv-python`；Pillow 只用于可选图片读取，NumPy 由 OpenCV 传统检测
路径使用。缺少依赖时命令会明确报告安装提示，人工点轨迹和纯 Python 颜色
连通域检测仍可用。
