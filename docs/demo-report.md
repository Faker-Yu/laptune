# 公开案例 · 速度误差更小，横向误差更大

本案例是用确定性 Python 合成车辆重跑后人工整理的解读。机器可读结果由 `demo/reproduce.py` 生成。图像沙盒和模型分析使用各自的入口与报告。

## 观察

搜索基线为约 3 秒的合成直道实验。先用 `experiments/baseline/overhead/trajectory.csv` 的 `time`、`world_x`、`world_y` 和航向查看走线，再用对应的 `marker-detections.csv` 检查检测质量。俯拍层只能描述轨迹，无法判定轮速增益。赛道和种子变化后，以配对实验各自的轨迹和参考线计算横向误差。弯道经验库第 3 节给出了视觉、执行链与控制参数的替代解释及适用条件。[弯道与 S 弯调试经验](../knowledge/experience/cornering.md)

## 分析

`experiments/baseline/telemetry.csv` 的 `speed` 与 `target_speed` 显示了速度跟踪偏差。该公开案例预先构造了偏低的轮速 PI，以同种子合成 A/B 参考 `parameter-comparison.json` 支持固定结构搜索。真实跑车中，同样的速度偏差也可能来自死区、滑移或编码器缩放，需用独立车速或执行反馈排除。采样周期和单位必须与控制解释相符。[离散控制理论，第 2、6 节](../knowledge/theory/discrete-control.md)

## 解决

`experiments/baseline/optimizer-result.json` 的 `ranked_candidates` 记录搜索和参数范围。选中的候选为 `local-0-024`，只更改四个左右轮 PI 增益。对照在椭圆、S 弯和紧弯各使用五个新种子 `901–905`。每一对保持同模型、同赛道、同种子和同目标速度。详见 `report.json` 的 `pairs`。

| 复测条件 | 速度误差 RMS | 横向误差 RMS | 判定 |
| --- | ---: | ---: | --- |
| 椭圆 901，基线 | 0.699 m/s | 4.98 cm | 对照 |
| 椭圆 901，候选 | 0.669 m/s | 7.59 cm | 横向偏差增大 |
| 全部 15 对 | 15 对下降 | 15 对增大 | 拒绝候选 |

- **下一轮**：保持转向和车辆模型不变，把这 15 组已查看的配对划入开发集，按各组基线的横向误差限制左右轮 PI 搜索，再用此前未使用的赛道配置与种子独立复测。预期是保留部分速度收益，同时维持横向误差。
- **停止条件**：任一新配对数据质量失败、任一运行未完成，或独立复测时横向误差恶化，停止接受候选。
- **回滚**：重新使用 `experiments/baseline/parameters.json`，其内容是本轮搜索前的快照。

以上选择遵循同条件配对与多指标验收。实验预算和环境变化会影响结论的外推范围。[优化理论，第 1、6 节](../knowledge/theory/optimization.md) · [竞赛实验管理经验，第 5 节](../knowledge/experience/competition-practice.md)

故障样例 `experiments/time-reversal/telemetry.csv` 的第六条数据行时间倒退。`report.json` 的 `quality_gate_example` 记录了阻断和原因。两类实验均可从仓库重跑，也可直接下载发布包。[复现步骤](../README.md#本地跑完整实验)
