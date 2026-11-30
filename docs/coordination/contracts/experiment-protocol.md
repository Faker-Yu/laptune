# 统一实验协议

本文定义 `smart-car-offline/v1` 的目标实验对象；这不是当前工作台的完整可执行 schema。
现有 `experiment-studio/smart_car_studio/schemas.py` 只校验实验目录的部分
manifest 字段和各 CSV 的 `time` 数值/非递减性，尚不校验本页的帧对象、单位、
来源枚举、缺测语义、哈希或日志频率。`t_s` 也不是现有 CSV 列名。

| 内容 | 当前本地实现 | 本协议新增/保留的设计 | 未来硬件验证 |
|---|---|---|---|
| `RunManifest` | `manifest.json` 有限字段校验；`timestamp` 必填，`data_quality` 必须是对象 | 来源、版本、原始文件哈希、时钟和频率元数据 | 会话/参数/车辆绑定 |
| `TelemetryFrame` | 根目录 `telemetry.csv` 的 `time` 可校验；指标消费 `speed`、`target_speed`、`saturated` | 原始 T 单位、采样语义、序号、缺测和派生映射 | 标定与 10 ms 日志 |
| `VisionFrame` | `vision.csv` 的 `time` 可校验；指标消费 `visual_error`、`line_valid` | 行/边线、来源时钟与置信度 | 帧级时间与标定 |
| `IMUFrame` | 可选 `imu.csv` 仅校验 `time`，指标未消费 | g/deg/s 原始值和标准单位、零偏/姿态来源 | 轴向/零偏/时延 |
| `OverheadFrame` | `overhead/trajectory.csv` 校验 `time`，指标消费 `lateral_error`；轨迹模块另有 JSON/CSV 处理 | 图像/世界坐标及低置信度缺测 | 真实场景检测、单应性与同步 |

离线样例是合成数据，不证明当前 T/I 已能转换为这些物理量。概念对象到
现有导入 CSV 的适配器尚未实现；下文的字段不得直接写入 CSV 后宣称已验收。

## 1. RunManifest

目标对象示例（其中 `timestamp`、各版本、赛道、场景、质量和停止原因
也满足当前 `validate_manifest` 的必填检查；其余字段目前不受该检查约束）：

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "RunManifest",
  "run_id": "run-2026-0001",
  "parent_run_id": null,
  "timestamp": "2026-10-14T00:00:00Z",
  "created_at": "2026-10-14T00:00:00Z",
  "source_type": "simulation",
  "track_id": "ellipse",
  "scenario_id": "baseline",
  "random_seed": 42,
  "operator": "offline",
  "firmware_version": "unknown-offline",
  "parameter_version": "params-0001",
  "vehicle_profile_version": "vehicle-0001",
  "data_quality": {"status": "complete", "time_alignment": "unresolved"},
  "stop_reason": "completed",
  "raw_retained": false,
  "artifacts": {
    "telemetry": "telemetry.csv",
    "vision": "vision.csv",
    "imu": null,
    "overhead": "overhead/trajectory.csv"
  },
  "raw_artifacts": []
}
```

枚举：

- `source_type`: `synthetic`、`simulation`、`constructed`、`public_video`、`real_log`
- `data_quality.status`（目标设计）: `complete`、`partial`、`low_confidence`、`invalid`；
  当前代码只检查 `data_quality` 是对象，不检查 `status` 值
- `stop_reason`: `completed`、`timeout`、`lost_line`、`off_track`、`saturation`、`data_error`、`cancelled`、`unknown`

`real_log` 在当前阶段只能作为未来导入类型，不能由当前系统主动采集。
`source_type`、`schema_version`、`record_type`、`created_at` 和 `artifacts`
目前都不由 `validate_manifest` 强制校验；`timestamp` 是当前实际必填的
归档时间，不等同于设备采样时间。目标协议要求保留 `created_at`，
不能用它替换 `timestamp`。当前还没有验证 `artifacts` 指向的文件与内容
哈希是否一致的导入实现。

## 2. VehicleProfile

以下仅是**假设参数**的数值形状示意，`camera_frequency_hz=50` 等
不是当前车端频率的实测值：

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "VehicleProfile",
  "vehicle_profile_version": "vehicle-0001",
  "source": "assumption",
  "uncertainty": "high",
  "geometry": {
    "wheelbase_m": 0.25,
    "track_width_m": 0.16,
    "wheel_radius_m": 0.032
  },
  "actuators": {
    "motor_deadzone": null,
    "steering_deadzone": null,
    "steering_delay_s": 0.08,
    "max_steering_rad": 0.436
  },
  "sensors": {
    "camera_width_px": 188,
    "camera_height_px": 120,
    "camera_frequency_hz": 50,
    "imu_available": false
  },
  "validity": {
    "speed_range_mps": [0.0, 1.0],
    "track_id": "generic"
  }
}
```

目标协议要求每个参数记录来源：`measurement`、`identification`、
`assumption` 或 `unknown`；上例仅为数值形状示意，尚未提供逐项来源，
**不能**作为合格的真实 VehicleProfile。没有实车数据时，参数只能标记
`assumption` 或 `unknown`。当前工作台不校验这些来源。

## 3. ParameterSnapshot 与 FirmwareSnapshot

`ParameterSnapshot` 必须记录：

- 控制结构名称和版本。
- 速度环、转向环的周期，单位为秒。
- P/I/D、积分限幅、微分滤波、输出限幅。
- 目标速度、观察行、视觉阈值和其他影响结果的变量。
- 参数来源和本轮变化原因。

`FirmwareSnapshot` 必须记录：

- 固件版本或构建标识。
- 控制结构是否为位置式、增量式、PI、PD 或 PID。
- 原始单位和换算关系。
- 日志格式版本。
- 未知字段使用 `null`，不得猜测。

目前工作台只从 manifest 读取有限的参数快照字段，不按本节结构
校验独立的 `parameters.json` 或 `firmware.json`；不烧录、不修改固件。

## 4. 时序帧协议

### TelemetryFrame

车端原始遥测与未来高频日志的字段语义、单位、序号、资源约束和当前限制见
[telemetry-log-protocol.md](telemetry-log-protocol.md)。本节只定义导入后跨模块共享的最小形状。

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "TelemetryFrame",
  "run_id": "run-2026-0001",
  "frame_seq": null,
  "t_s": 1.240,
  "device_time_ms": 1240,
  "host_receive_time_ns": null,
  "timestamp_utc": null,
  "clock_domain": "simulation",
  "validity": "valid",
  "missing_fields": ["frame_seq", "host_receive_time_ns", "timestamp_utc"],
  "left_wheel_speed": {"value": 0.78, "unit": "m/s", "valid": true},
  "right_wheel_speed": {"value": 0.81, "unit": "m/s", "valid": true},
  "target_speed": {"value": 0.80, "unit": "m/s", "valid": true},
  "motor_output_left": {"value": 0.42, "unit": "normalized", "valid": true},
  "motor_output_right": {"value": 0.43, "unit": "normalized", "valid": true},
  "steering_command": {"value": 0.04, "unit": "rad", "valid": true},
  "saturated": false
}
```

此例**仅为合成/仿真帧**，`m/s`、`rad` 和 `normalized` 不能用当前学校
固件的 T 行直接填充；`saturated=false` 只在生成该仿真帧时有定义，
不能由实测 T 的 PWM 数字反推。`t_s` 在此为仿真起点后的秒数。

对于当前学校固件导入的数据，`left_wheel_speed` 和 `right_wheel_speed`
不能直接填充为 `m/s`：当前 `T` 只提供 `counts/10ms` 增量。无法完成真实单位
换算时，应使用原始字段和单位，例如 `left_encoder_delta` +
`count/10ms`，并将 `m/s` 字段设为 `null`。同理，当前 `T` 没有
P/I/D、积分状态、实际舵角和独立饱和原因，这些字段必须为空并写入
`missing_fields`，不能从低频 PWM 或参数快照伪造。当前 T 也不发送
`target_speed`、舵机命令、实际舵角及帧级时间；`device_time_ms` 是固定
10 ms 递增的软件时钟的主循环快照，不是硬件采样时间。T 的累计视觉帧数
不是无线包序号，`frame_seq` 应为 `null`。完整原始字段、状态和未来扩展见
[车端遥测协议](telemetry-log-protocol.md)。

### VisionFrame

至少包含：

- `t_s`
- `frame_id`
- `image_width_px`、`image_height_px`
- `row_px`
- 左右边线或边线状态
- 中线位置和像素误差
- 阈值/灰度处理状态
- `valid`、`confidence`
- 图像文件引用（若有），而不是把大图强行写入 CSV

当前 T 仅有累计处理帧数、中线、有效位和 Otsu 阈值；没有每帧
`frame_id`、左右边线、置信度、图像采集时刻或独立视觉流。若把同一 T
拆为 `VisionFrame`，应标为低频混合快照，`frame_id`、边线与置信度为
`null`，行号须标明来自固件配置而非线上包；不能把累计帧数当帧 ID。
`valid=0` 时中线数值不可作为有效观测。`visual_error` 的像素定义、
观察行、符号和置信度来源需在适配器里记录。

### IMUFrame

至少包含：

- `t_s`
- 三轴加速度，单位 `m/s^2`
- 三轴角速度，单位 `rad/s`
- 姿态估计及其来源
- 零偏估计、滤波状态和 `valid`

必须区分原始测量与估计量，不能把积分得到的航向当作无漂移真值。
当前 I 行是 `g` 和 `deg/s`，角速度已扣固件内部零偏，不是寄存器原始
计数；换算到 `m/s^2` 和 `rad/s` 时要同时保存线上单位、转换常数和
固件/轴映射版本。`valid=0` 的线上零值要记为无效/缺测，而非真实静止。
I 的设备时间是读数开始的软件时间，发送间隔不等于采样间隔；
姿态、零偏值与轴安装标定当前不可从 I 还原。

### OverheadFrame

```json
{
  "t_s": 1.240,
  "frame_id": 372,
  "image_x": 421.5,
  "image_y": 260.2,
  "world_x_m": 0.932,
  "world_y_m": 0.184,
  "heading_rad": 0.14,
  "velocity_estimate_mps": 0.79,
  "confidence": 0.96,
  "segment": "corner_entry",
  "detection_status": "detected",
  "occluded": false
}
```

`world_x_m`、`world_y_m`、`heading_rad` 无法可靠计算时必须为 `null`，并填写低置信度或失败状态。
该例是**已标定的目标形状**，不是当前示例 CSV 或真实检测结果。
`t_s` 属视频时间域，`image_x/y` 单位为 px；世界坐标和航向只有在有效
单应性、坐标系及方向定义下才可写入，速度还须有可靠的相邻帧时间。
当前 `trajectory.py` 在无标定时把像素坐标写入 `world_x/world_y`，
此输出不能解释为米；`trajectory_video.py` 有独立处理路径，二者不可
因字段同名而混用。`lateral_error` 须声明米制赛道参考线和计算方法。

## 5. MetricSummary

指标必须包含计算窗口、数据覆盖率和单位。例如：

```json
{
  "record_type": "MetricSummary",
  "run_id": "run-2026-0001",
  "completion": {"completed": true, "progress": 1.0},
  "tracking": {
    "lateral_rms_m": 0.012,
    "lateral_max_m": 0.041,
    "heading_error_rms_rad": 0.08
  },
  "speed": {
    "target_mps": 0.8,
    "steady_state_error_mps": 0.03,
    "overshoot_ratio": 0.08
  },
  "control": {
    "steering_total_variation_rad": 2.4,
    "saturation_fraction": 0.02
  },
  "data_quality": {
    "coverage": 0.98,
    "time_alignment_error_s": 0.004
  },
  "metric_status": "offline_verified"
}
```

没有足够数据计算的指标必须为 `null`，并在 `missing_data` 中说明原因。
上例是目标输出，不是现有 `compute_metrics` 的输出格式或质量保证；
当前实现对部分缺失输入返回 `0.0`，见第 8 节。

## 6. 时间对齐

每个数据源必须声明：

- `clock_domain`；
- 起始时间；
- 采样周期或实际时间戳；
- 对齐方法；
- 对齐误差估计；
- 是否发生丢帧、插值或重采样。

`t_s` 必须与 `clock_domain` 配对：MCU 启动后的秒数、主机单调时钟秒数、
视频起点秒数或仿真起点秒数分别保存，不能只因数值相近就跨流拼接。
原 `device_time_ms` 和主机接收时间另存；UTC 仅在可靠对应关系存在时填。
设备时间回绕/重启须分段处理。实验对齐后的秒数是派生列，不能覆盖源时间。
当前 `alignment.fit_affine` 仅实现成对锚点的仿射拟合，不提供自动同步、
误差门槛或跨流校验；其他方法是协议选项，不表示已实现。

允许的对齐方法：

- `identity`：同一时钟，未经变换。
- `offset`：仅估计固定偏移。
- `affine`：估计偏移和时钟比例。
- `manual_anchor`：人工选择锚点。
- `unresolved`：尚未解决，禁止据此作强因果结论。

## 7. 数据保存和版本规则

- 目标协议要求原始输入只读保存：`raw_artifacts` 的每项记录相对路径、
  `sha256`（64 位小写十六进制）、`size_bytes`、`capture_format` 和
  `hash_scope`。哈希针对**实际保存的完整原始文件字节**，不是 JSON
  重排、解码字段或归一化 CSV；按包追溯时另外记录完整线上包字节
  （含原始行结束符）的逐包 SHA-256/文件偏移与接收事件关联。
  文件哈希可证明归档字节未变，**不能**证明无线传输无丢失。
  未捕获原始字节时逐包哈希为 `null`、`raw_artifacts=[]`，并标记
  `raw_retained=false`，禁止对
  重建文本填所谓“原始包哈希”。当前工作台不生成/校验这些哈希。
- 派生文件的生成工具版本、输入文件哈希和转换/标定版本属于目标设计。
- 参数、车辆模型、固件快照和 Agent 输出必须与 `run_id` 绑定。
- 不覆盖历史 `metrics.json`、`diagnosis.json` 或候选结果；修订生成新版本。
- GitHub 提交小型样例和元数据，大文件使用本地路径或外部归档引用。

## 8. 当前导入映射与日志频率

现有工作台读取根目录 `manifest.json`、`telemetry.csv`、`vision.csv`、
可选 `imu.csv`、`overhead/trajectory.csv`；每个存在的 CSV 必须非空且含
有限、非递减的 `time`（单位秒，由导出者保证同一可比较时间基准）。
仅有任意一种时序 CSV 也可通过 `validate_run`；这不表示满足指标所需覆盖率。
当前代码**不校验**列单位、行间距、丢帧、`line_valid`/`saturated`
布尔值、哈希或跨流对齐，也不识别嵌套 `normalized/` 目录。

| CSV | 当前读取的具体字段 | 协议对象到现有列的前提 |
|---|---|---|
| `telemetry.csv` | `time`, `speed`, `target_speed`, `saturated` | 速度需已标定且同单位、同时间轴；原始 `count/10ms` 和 PWM 不可冒充 `speed` |
| `vision.csv` | `time`, `visual_error`, `line_valid` | 指定像素误差定义与有效状态；无效行不得静默写 0 |
| `imu.csv` | `time`（当前仅导入/回放，无指标消费） | 保留原始/换算单位与 `valid`，勿伪造航向 |
| `overhead/trajectory.csv` | `time`, `lateral_error`；归档摘要另读 `world_x/y`, `image_x/y`, `confidence`, `detection_status` | 米制误差须有标定和参考线；未经标定只能保留像素值 |

当前指标实现对缺少数值的列可能返回 `0.0`，对缺少有效位可能按 `false`
统计，**不能将这样的零视为有效测量或“零误差”**；分析前需人工检查
来源、单位、覆盖率及时间对齐。现有样例 `run-0001` 的 0.1 s 行距和
0.8 速度值为合成数据，不代表学校固件采样率或实测 m/s。

| 时序 | 当前仓库事实 | 协议记录与判定 |
|---|---|---|
| 控制 tick | 名义 10 ms / 100 Hz，`app_ms += 10` | 只作名义/公式周期；真实 tick 抖动未测 |
| T 与 I 线上发送 | 各自目标约 100 ms / 10 Hz；受主循环、RTS、回复与图像竞争，T 可被 `STATUS` 触发 | 分别记录 `nominal_period_s=0.1` 与收到的设备/主机间隔；不保证每 100 ms 恰有包 |
| IMU 内部轮询与视觉处理 | IMU 尝试间隔至少 10 ms；视觉累计帧数在 T 中 | 不等于逐样本 I 或视觉帧日志；真实频率从有效时间戳/帧信息另估 |
| 俯拍与导出 CSV | 取决于外部视频/合成源；本地样例间距 0.1 s | 单列 `time` 不能证明帧率；保存目标频率、有效间隔统计及缺口 |

目标元数据对每条流分别记录 `nominal_period_s`、`observed_count`、
`observed_interval_s` 的统计、起止时钟域、主动降采样策略与缺口状态；
没有独立序号时 `missing_sample_count=null`，不能以计划发送数推定丢包率。
日志写入/回放频率不等于传感器采样频率，也不能由 10 Hz T/I 推断
100 Hz PID 波形。上述统计及 `RunManifest` 绑定尚无工作台强制校验。
