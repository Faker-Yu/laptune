# 统一协议总览

本目录定义离线实验、指标、诊断、优化和交接使用的最小协议。协议用于文件、程序和 Codex 窗口之间的交接；聊天消息不能替代协议字段。

## 1. 协议版本

当前版本：`smart-car-offline/v1`

每个顶层 JSON 必须包含：

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "RunManifest",
  "created_at": "2026-10-14T00:00:00Z"
}
```

兼容规则：

- 增加可选字段不改变小版本兼容性。
- 修改字段含义、单位、枚举或必填性必须升级版本。
- 删除字段或改变单位必须提供迁移说明。
- 未知字段读取方应保留，不应静默删除。
- 不确定值使用 `null`，不能用 `0` 伪装为有效测量。

## 2. 核心对象

| 对象 | 文件/用途 |
|---|---|
| `RunManifest` | 一次实验的身份、来源、时间、停止原因和质量 |
| `VehicleProfile` | 车辆几何、执行器、传感器和模型参数 |
| `ParameterSnapshot` | 本次运行实际使用的控制参数 |
| `FirmwareSnapshot` | 固件版本、控制结构和构建信息 |
| `TelemetryFrame` | 车载控制、轮速和输出时序数据 |
| `VisionFrame` | 车载视觉输入、边线、中线和像素误差 |
| `IMUFrame` | 加速度、角速度、姿态估计和质量 |
| `OverheadFrame` | 俯拍车辆位置、航向、置信度和赛段 |
| `MetricSummary` | 可复现的实验指标和分段指标 |
| `DiagnosisReport` | Agent 诊断、证据、替代假设和缺失数据 |
| `ExperimentPlan` | 下一轮实验目标、变量、约束和停止条件 |
| `OptimizerProposal` | 优化器候选、预测、约束和不确定性 |

## 3. 单位和时间约定

- 时间统一使用秒；文件时间戳使用 ISO 8601 UTC。
- 速度单位默认 `m/s`；若是固件原始单位，必须写明 `unit` 和换算关系。
- 角度默认弧度；展示层可转换为度。
- 角速度默认 `rad/s`。
- 图像坐标原点、轴方向和像素单位必须在 `VisionFrame` 或 `OverheadFrame` 中声明。
- 所有序列必须包含采样时间；不能仅依赖行号推断时间。
- 设备时钟、主机时钟和视频时间必须分别记录来源。

## 4. 实验目录

推荐结构：

```text
experiments/
  run-2026-0001/
    manifest.json
    parameters.json
    vehicle-profile.json
    firmware.json
    telemetry.csv
    vision.csv
    imu.csv
    overhead/
      trajectory.csv
      calibration.json
    video/
    metrics.json
    diagnosis.json
    next-experiment.json
    optimizer/
      request.json
      proposals.json
```

大视频和原始日志可以位于本地实验盘；GitHub 只保存小型样例、元数据、指标和复现脚本。

## 5. 质量原则

任何下游模块都必须能够区分：

- 没有数据；
- 数据存在但不完整；
- 数据完整但低置信度；
- 数据完整且通过校验；
- 数据来自仿真、构造案例还是未来实车。

失败实验、取消实验、超时实验和数据损坏实验都要保留 manifest 和停止原因。

## 6. 相关协议

- [experiment-protocol.md](experiment-protocol.md)
- [telemetry-log-protocol.md](telemetry-log-protocol.md)：车端原始 `T/I`、规范化遥测、时间/序号、资源与安全边界
- [agent-output-protocol.md](agent-output-protocol.md)
