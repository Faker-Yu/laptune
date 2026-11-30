# LapTune 公开实验数据

运行 `PYTHONPATH=experiment-studio python3 demo/reproduce.py artifacts/laptune-demo` 可以重新生成这套数据。请从 LapTune 源码仓库的根目录执行。

- `experiments/baseline/` 包含用于搜索的合成直道基线、同种子 A/B 参考和候选记录。
- `experiments/time-reversal/` 是用于检查时间轴质量门的故意损坏样例。
- `retest/` 包含三种赛道、五个新种子的 30 次公开运行。
- `report.json` 包含 15 组配对指标、停止条件和回滚配置位置。各运行目录仅包含公开模拟观测。

数据依据为确定性 Python 合成车辆。详细解读、快速开始和源码见 [LapTune 项目首页](https://github.com/a0984076234-byte/laptune)。
