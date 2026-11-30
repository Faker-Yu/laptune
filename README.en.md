# LapTune

[简体中文](README.md) · [Interactive sandbox](https://a0984076234-byte.github.io/laptune/) · [Release](https://github.com/a0984076234-byte/laptune/releases/tag/v0.1.0)

LapTune is an offline experiment lab for learning and evaluating camera-guided race-car tuning. It combines a telemetry workbench, an optional evidence-driven Codex diagnosis workflow, a deterministic parameter optimizer, and a Three.js/Rapier sandbox.

A public example follows a wheel-speed PI proposal from a straight-track search to 15 paired synthetic reruns on held-out tracks and seeds. Speed tracking improved in all 15 pairs. Lateral error increased in all 15, so the proposed gains were rejected. The report includes the observations, acceptance criteria, and original parameter snapshot. [Public case report](docs/demo-report.md)

Run from the repository root with Python 3.9 or newer.

```sh
export PYTHONPATH=experiment-studio
python3 demo/reproduce.py artifacts/laptune-demo
python3 -m smart_car_studio.server --experiments-root artifacts/laptune-demo/experiments
```

Open `http://127.0.0.1:8765` to inspect the experiments. Start with [Quick start](README.md#本地跑完整实验) or the [verification notes](docs/verification.md). The Codex path requires a separate authenticated model session. The release is scoped to offline and simulation work. Vehicle calibration and on-track validation are future work.

Contributions with reproducible fault cases, metrics, and simulation scenarios are welcome. The project uses the [MIT license](LICENSE). [Third-party notices](THIRD_PARTY_NOTICES.md)
