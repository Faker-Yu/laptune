# 车端遥测与日志协议设计

版本：`smart-car-offline/telemetry-v1`
状态：离线设计，未修改固件，未进行真实无线吞吐或 RAM 测试。

本文是 T002 的详细协议。它必须与当前仓库中已经存在的学校固件协议区分：

- `docs/07-protocol.md` 描述当前固件已经发送的 `T/I` 和命令格式。
- 本文描述如何把当前数据规范化，以及未来为了 AI 调参需要增加哪些日志字段。
- 本文不是固件改动说明，也不授权当前阶段接车、烧录、ARM 或发送无线命令。

`smart-car-offline/telemetry-v1` 是本设计文档的版本，不替换统一实验协议的
`schema_version=smart-car-offline/v1`。下文嵌套字段为待集成的扩展设计，
不是当前工作台已支持的导入格式；公共字段以
[统一实验协议](experiment-protocol.md)为准。未来适配器必须显式映射，
不能直接将本文示例作为现有软件验收样例。

## 1. 设计目标

车端日志的目标不是记录“看起来完整”的波形，而是让离线 Agent 能够回答：

1. 这一轮实验使用了哪一个固件、参数、车辆和赛道？
2. 某个样本到底在什么时候由车端采集，什么时候被电脑收到？
3. 编码器、视觉、IMU、控制器和执行器的值是否来自同一个时间轴？
4. 当前异常是数据缺失、视觉失效、执行器饱和，还是控制参数导致？
5. 这次实验是否可以与下一次实验公平比较？

日志设计遵循以下优先级：

```text
控制保护和 STOP
> 控制周期确定性
> 关键故障状态
> 时间戳和序号
> 诊断字段
> 图像和高带宽原始数据
```

任何日志功能都不能阻塞 10 ms 控制 tick、改变 PWM 限幅、延长断链租约或覆盖故障停车。

## 2. 当前仓库事实

| 项目 | 当前事实 | 证据和边界 |
|---|---|---|
| 速度/输出控制周期 | PIT CH0 每 10 ms 调用一次 `app_control_tick` | `school-demo/demo/user/src/isr.c`、`app_control.c`；实际抖动仍需硬件测量 |
| 编码器数据 | ISR 读取并清空左右编码器，传给控制 tick | 是每个 10 ms 窗口的有符号增量，不是累计计数 |
| 左右符号 | 左通道软件取负，右通道保持原符号 | 符号只说明当前工程约定，不代表其他接线 |
| 车轮速度单位 | 当前原始控制量为 `counts/10ms` | 不能直接写成 `m/s`；每圈计数、轮径和传动比尚未完全实测 |
| PWM | `T` 发送原始 PWM 占空比计数；协议文档记为满量程 10000 | 当前教学/调试构建 `MOTOR_PWM_LIMIT=500`，不能把 500 写成 5% 的实测车速 |
| 视觉 | 188×120；默认第 90 行；T 中发送处理帧数、中线、有效位、Otsu 阈值 | 当前 `T` 不发送左右边界、原图或视觉延迟 |
| 视觉控制 | 当前固件是中线误差到舵机命令的比例控制 | 不是 IMU 融合，也不是视觉—角速度串级 |
| IMU | `I` 行发送三轴加速度和三轴角速度 | 当前单位是 `g` 和 `deg/s`，必须在导入时保留原单位；无效时字段值写 0 但不能解释成静止 |
| 无线遥测周期 | `T/I` 目标约每 100 ms 一次 | 受主循环、RTS、控制回复和图像发送影响，不能替代 100 Hz 控制日志 |
| 无线发送分片 | 每次轮询最多写 30 字节 | 发送队列和图像会造成实际到达时间抖动 |
| 车端断链保护 | 心跳超过 500 ms 触发锁定停车 | 这是车端安全条件，日志不能改变该条件 |
| 丢线/超时保护 | 连续 5 帧无效线、图像超过 200 ms 等进入故障状态 | 具体状态码见 `docs/07-protocol.md`，离线解析必须保留原始状态码 |
| 序号 | 当前 `T/I` 没有独立包序号 | 可用设备时间发现部分重复或间隔，但不能可靠区分所有丢包 |
| 实验绑定 | 当前无线行本身不携带 `run_id`、参数版本和车辆版本 | 未来由会话握手或实验目录元数据绑定，不能靠文件名猜 |

以上内容是“仓库代码/文档事实”或明确的当前限制。没有真实硬件测试的项目不得写成已经验证的吞吐、延迟、丢包率或 RAM 余量。

## 3. 当前线上协议的原始字段

### 3.1 `T` 行

当前格式：

```text
T,device_ms,frames,left_count_10ms,right_count_10ms,
  left_pwm,right_pwm,mid,valid,threshold,state
```

共有 11 个逗号分隔字段，包括类型字段。字段定义如下：

| 索引 | 名称 | 当前单位/类型 | 语义 | 缺陷 |
|---:|---|---|---|---|
| 0 | `type` | ASCII `T` | 遥测类型 | 可用于解析，不是序号 |
| 1 | `device_ms` | `uint32`，ms | MCU 的 `app_ms`，控制 tick 每次加 10 | 没有独立采样序号；回绕需按无符号差处理 |
| 2 | `frames` | `uint32`，帧数 | 已处理摄像头帧累计数 | 不是该 `T` 时间窗内的新增帧数 |
| 3 | `left_count_10ms` | `int16`，counts/10ms | 最近一个控制窗口的左编码器增量 | 不是累计计数，也不是 m/s |
| 4 | `right_count_10ms` | `int16`，counts/10ms | 最近一个控制窗口的右编码器增量 | 同上 |
| 5 | `left_pwm` | `uint16`，PWM duty count | 当前左电机输出值 | 当前字段没有“是否已受限”的原因 |
| 6 | `right_pwm` | `uint16`，PWM duty count | 当前右电机输出值 | 不能等同于实际电机电压/转矩 |
| 7 | `mid` | `uint8`，pixel | 处理行中线位置 | 默认图像宽 188，中心约为 94 |
| 8 | `valid` | `0/1` | 当前视觉行是否有效 | 无效时 `mid` 仍可能有数值，必须看 valid |
| 9 | `threshold` | `uint8`，灰度等级 | Otsu 阈值 | 不能据此还原完整图像 |
| 10 | `state` | 枚举整数 | 控制/故障状态 | 必须按固件版本映射，不能把所有非零都叫成功 |

当前 `T` 行不包含以下字段：

- 目标速度；
- 速度 PID 的 P/I/D 分量；
- PID 积分状态；
- PID 原始输出、限幅前输出和限幅原因；
- 舵机命令或舵机实际角度；
- 车端视觉帧时间、左右边界和检测置信度；
- 丢包计数、队列溢出计数和包序号。

因此当前 `T` 只能用于低频初步诊断和安全状态回放，不能用于完整的 PID 因果分析。

### 3.2 `I` 行

当前格式：

```text
I,device_ms,valid,calibration_mark,
  ax_g,ay_g,az_g,gx_dps,gy_dps,gz_dps
```

| 索引 | 名称 | 当前单位/类型 | 语义 |
|---:|---|---|---|
| 0 | `type` | ASCII `I` | IMU 遥测类型 |
| 1 | `device_ms` | ms | IMU 样本时间 `imu_data.ms` |
| 2 | `valid` | `0/1` | 当前 IMU 数据是否在有效年龄内且读取成功 |
| 3 | `calibration_mark` | `0/1/2/3` | 未校准/成功/校准中/本次拒绝 |
| 4-6 | `ax_g, ay_g, az_g` | `g` | `imu_service.c` 将传感器计数除以量程因子后的加速度，未去重力 |
| 7-9 | `gx_dps, gy_dps, gz_dps` | `deg/s` | 传感器计数换算后减去内部 `bias` 的角速度，非原始寄存器计数 |

当 IMU 无效或超过允许年龄时，固件把数值写为 0，同时把 `valid` 置 0。导入器必须把无效数值转换成缺失值或保留“invalid”状态，禁止将其作为真实零值参与均值、积分或偏置估计。

## 4. 规范化 `TelemetryFrame`

以下定义待实现的规范化对象；它可以由当前 `T/I` 映射得到，但映射不到的字段必须为 `null`，不能补 0。它不表示当前工作台已实现该适配器。

### 4.1 通用字段

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "TelemetryFrame",
  "created_at": "2026-10-14T00:00:00Z",
  "run_id": "run-2026-0001",
  "source": "real_log",
  "frame_seq": null,
  "packet_type": "T",
  "device_time_ms": 100,
  "device_time_s": 0.1,
  "t_s": 0.1,
  "timestamp_utc": null,
  "host_receive_time_ns": null,
  "clock_domain": "mcu",
  "validity": "valid",
  "missing_fields": ["frame_seq", "host_receive_time_ns", "dropped_since_previous"],
  "dropped_since_previous": null
}
```

字段规则：

| 字段 | 必填 | 规则 |
|---|---|---|
| `run_id` | 是 | 来自实验目录，不由单条无线行推断 |
| `source` | 是 | `simulation`、`constructed`、`public_video`、`real_log` 等 |
| `frame_seq` | 未来应有 | 当前 `T/I` 没有，导入时必须为 `null` 并记录限制 |
| `device_time_ms` | 当前 T/I 必须有 | 保留线上设备时间；T 是主循环取快照时间，I 是读取开始的软件时间，两者均不是高精度硬件采样时间 |
| `host_receive_time_ns` | 真实导入建议有 | 电脑收到完整行的单调时钟；不是采样时间 |
| `clock_domain` | 是 | 至少区分 `mcu`、`host_monotonic`、`video`、`simulation` |
| `validity` | 是 | `valid`、`invalid`、`stale`、`missing`、`not_supported`、`corrupt` |
| `dropped_since_previous` | 真实协议应有 | 没有包序号时必须为 `null`，不能假定为 0 |

示例中的 `t_s` 使用 MCU 本次启动的秒时间，与 `clock_domain=mcu` 配对；
它不是从实验开始计时，也不表示已与视频对齐。`device_time_ms` 保留原 uint32，
`device_time_s` 是原值除以 1000；回绕确认后，`t_s` 可在同一 boot 内展开，
并记录展开规则。对齐后的实验时间另存派生结果，不覆盖原始时钟。
`created_at` 是规范化记录生成时间，`timestamp_utc` 只有可靠映射时才填写，
二者均不能代替采样时间。此扩展的 `source` 对应 manifest 的 `source_type`，
适配器必须校验一致，不能生成互相矛盾的数据来源。

### 4.2 控制、编码器和视觉字段

```json
{
  "encoder": {
    "left_delta": {"value": -2, "unit": "count/10ms", "valid": true},
    "right_delta": {"value": 3, "unit": "count/10ms", "valid": true},
    "left_cumulative": null,
    "right_cumulative": null
  },
  "speed": {
    "target_raw": null,
    "target_raw_unit": "count/10ms",
    "left_measured_raw": -2,
    "right_measured_raw": 3,
    "left_mps": null,
    "right_mps": null
  },
  "motor": {
    "left_pwm": {"value": 0, "unit": "duty_count", "valid": true},
    "right_pwm": {"value": 0, "unit": "duty_count", "valid": true},
    "duty_full_scale": 10000,
    "hard_limit": 500,
    "ramp_limited": null
  },
  "steering": {
    "command": null,
    "command_unit": null,
    "actual_angle": null,
    "actual_angle_unit": null
  },
  "vision": {
    "processed_frame_count": 10,
    "row_px": 90,
    "mid_px": 94,
    "left_edge_px": null,
    "right_edge_px": null,
    "threshold": 120,
    "valid": true,
    "confidence": null
  }
}
```

重要区分：

- `left_delta/right_delta` 是当前 T 的 10 ms 编码器增量，不能重命名成 `wheel_speed_mps`。
- `left_mps/right_mps` 只有在每圈计数、轮径、传动比、采样窗口和符号都经过标定后才能生成。
- 当前 `speed.target` 是固件内部参数，代码直接与 `counts/10ms` 比较；即使界面把它称作速度，也不能直接写成 `m/s`。
- 当前 `left_pwm/right_pwm` 是请求/写入的 PWM duty count，不是电机轴转速、实际电流或车辆纵向力。
- 舵机命令和舵机实际角度必须分开。没有角度传感器或外部几何估计时，`actual_angle` 必须为 `null`。
- 视觉 `mid_px` 是像素量，不能冒充米制横向误差。

### 4.3 PID 与饱和字段

这些字段是 AI 调参所需的未来高频日志字段，当前 `T/I` 不能映射：

```json
{
  "pid": {
    "left": {
      "target": null,
      "measurement": -2,
      "error": null,
      "p": null,
      "i": null,
      "d": null,
      "integral_state": null,
      "raw_output": null,
      "limited_output": null,
      "dt_s": null,
      "nominal_dt_s": 0.01,
      "controller_dt_s": 0.01
    },
    "right": {
      "target": null,
      "measurement": 3,
      "error": null,
      "p": null,
      "i": null,
      "d": null,
      "integral_state": null,
      "raw_output": null,
      "limited_output": null,
      "dt_s": null,
      "nominal_dt_s": 0.01,
      "controller_dt_s": 0.01
    }
  },
  "saturation": {
    "left": null,
    "right": null,
    "steering": null,
    "reason": null
  }
}
```

未来字段的语义必须固定：

- `p/i/d` 是本次控制 tick 计算出的分量，不是参数 `Kp/Ki/Kd`。
- `integral_state` 是控制器内部积分状态，不是本次 `I` 分量。
- `pid.*.raw_output` 是 PID 自身限幅前的 P+I+D。
- `pid.*.limited_output` 是 PID 自身限幅后值，不包含电机硬限幅、缓升或故障强制关断。
- `saturation.reason` 至少区分 `none`、`controller_limit`、`motor_limit`、`steering_limit`、`ramp_limit`、`fault_stop`、`unknown`。
- `dt_s` 必须来自真实控制 tick 时间；不能使用无线发送间隔代替。

当前代码内部已有 `out_p/out_i/out_d/integrator`，但无线未导出；不是尚未实现 PID。
`PidLocCtrl` 的积分递推是 `S += error` 后截断至 `±imax`，再计算
`I = Ki * 0.01 * S`，`D = Kd / 0.01 * (error-last_error)`。
因此 `integral_state` 的单位是误差单位 `counts/10ms` 的离散累加，
不是已经乘秒的积分。P/I/D 输出单位是 `duty_count`；
Kp、Ki、Kd 的对应单位分别为 `duty_count/E`、
`duty_count/(E*s)`、`duty_count*s/E`，其中 E 表示 `counts/10ms`。
记录公式/版本才能跨实验比较，不能默默改成另一种 PID。

未来扩展必须分别记录 P+I+D、PID 自身限幅后值、电机硬限幅后值、
缓升后写入值和故障强制零输出；各限幅标志可同时成立，不能用一个原因覆盖其他原因。
当前 `pid.out` 已经过 PID 限幅，不能将其作为无限幅的 `raw_output`。
未来另记录 `motor.*.hard_limited_output`、`motor.*.ramp_limited_output`
和 `motor.*.applied_output`，单位均为 `duty_count`；最后一项表示最终写入
PWM 的命令，不是执行器测量值。各阶段使用独立限幅标志；
`saturation.reason` 仅作摘要，不能作为完整原因列表。
舵机命令的原始单位应标 `servo_command_unit`，其脉宽映射为
`pulse_ms=0.5+command/90`，这不证明实测舵角。命令、写入占空比和实测角度各自记录。

若只能增加很少字段，优先级是：

```text
sample_seq + device_time
> target/error
> raw_output/limited_output
> saturation reason
> P/I/D 分量
> integral_state
```

没有 `sample_seq` 和 `dt_s`，高频日志容易被误读；没有 raw/limited 区分，无法判断“调大 PID”还是“执行器已经到顶”。

### 4.4 IMU 字段

规范化层保留原始单位和转换后的标准单位，不覆盖原始值：

```json
{
  "imu": {
    "wire_values": {
      "acc": {"x": 0.0, "y": 0.0, "z": 1.0, "unit": "g"},
      "gyro": {"x": 0.01, "y": -0.01, "z": 0.0, "unit": "deg/s"}
    },
    "standard": {
      "acc": {"x": 0.0, "y": 0.0, "z": 9.80665, "unit": "m/s^2"},
      "gyro": {"x": 0.000175, "y": -0.000175, "z": 0.0, "unit": "rad/s"}
    },
    "valid": true,
    "calibration_mark": 1,
    "bias": null,
    "axis_mapping_version": null,
    "filter_version": null
  }
}
```

转换规则必须记录在 `FirmwareSnapshot` 或 `VehicleProfile` 中。当前 IMU 轴安装方向、温漂、滤波延迟和具体标定参数尚未由真实实验确认。不能把 `gyro_z` 自动叫作车体横摆角速度，也不能用加速度双积分代替俯拍轨迹。

`wire_values` 表示收到的 I 行值，不是原始寄存器值；未来独立增加
`sensor_raw_counts`、`gyro_uncorrected` 和 `bias` 后才能还原校正前数据。
不得对当前 I 行再无条件扣一次零偏。

## 5. 序号、时间和实验绑定

### 5.1 三类时间必须同时保留

| 时间 | 作用 | 是否可替代设备时间 |
|---|---|---|
| `device_time_ms` | 保留原协议设备时间及其时间语义 | 不能由主机时间替代 |
| `host_receive_time_ns` | 电脑收到完整行的时间 | 不能作为车辆采样时间 |
| `video_time_s` | 俯拍视频帧时间 | 不能直接当 MCU 时间 |

对齐记录至少包含：

```json
{
  "alignment": {
    "method": "unresolved",
    "device_to_host": null,
    "device_to_video": null,
    "estimated_error_s": null,
    "anchors": [],
    "inserted_samples": 0,
    "dropped_samples": 0
  }
}
```

当前只有 MCU `ms` 和上位机收到事件时间，尚无可靠的车端—俯拍硬件同步。因此在没有人工锚点或共同事件前，禁止声称“命令先于轨迹变化”。

`app_ms` 在 `app_control_tick` 内固定加 10，不能检测 tick 被延迟或遗漏。
T 在主循环快照中混合最近的编码器/PWM 与最近处理的视觉信息；
T 的时间不是所有字段共同的采样时刻，视觉年龄无法仅从 T 恢复。
未来增加 `time_semantics`、各流采样时间、实际硬件计时的 `dt_s`；
当前仅可填名义 `nominal_dt_s=0.01` 和公式输入 `controller_dt_s=0.01`。
不得用软件毫秒差声称已经量到了真实控制抖动。

### 5.2 序号规则

未来高频日志应至少使用：

- `boot_id`：每次 MCU 启动或复位变化；
- `stream_id`：`control`、`imu`、`vision`、`event`；
- `sample_seq`：同一 `stream_id` 内单调递增；
- `device_time_ms`：实际设备时间；
- `record_seq`：若多个字段打包在一个记录中，记录整体序号。

当前协议只有 `boot_id` 出现在 `HELLO` 握手，`T/I` 没有包序号。导入器只能标记：

```text
sequence_status = unavailable
```

不能根据两条 `T` 的时间差直接声称中间没有丢包。

未来 `sample_seq` 建议为 uint32，在采样时分配，队列丢弃也不回收序号；
传输批次另用 `record_seq`，重传保留原样本序号。
以 `(boot_id, stream_id, sample_seq)` 去重。相同 boot 下以模 2^32 差值
判断序号回绕，只有已确认顺序且间隔小于半个计数范围时才能推算缺口。
boot 改变必须新建时钟分段；缺 boot、长间隔或回退存在歧义时标 `unresolved`，
不能擅自将重启当回绕。现有 T 的 `frames` 仅是处理图像计数，不替代上述序号。

统一协议的 `frame_seq` 对当前 T/I 保持 `null`；未来单样本帧映射
`sample_seq`，批量包展开为每样本一条记录，保留 `record_seq` 作为传输元数据。
已知主动降采样须记录采样策略，不能把计划省略的样本计为传输丢失。
序号缺口只能证明记录未到达归档，不能独自区分车端队列丢弃、无线丢包
和主机解析丢弃；归因需要对应计数器，缺失时标为原因未知。

### 5.3 实验绑定

真实实验开始前，未来上位机应创建并保存：

```json
{
  "run_id": "run-2026-0001",
  "parent_run_id": null,
  "boot_id": "0123456789abcdef",
  "firmware_version": "build-id",
  "telemetry_schema_version": "smart-car-offline/telemetry-v1",
  "parameter_version": "params-0007",
  "vehicle_profile_version": "vehicle-0002",
  "track_id": "s-curve",
  "scenario_id": "baseline-0p8mps",
  "battery_snapshot": null,
  "operator": "human",
  "start_host_time": "2026-10-14T00:00:00Z",
  "stop_reason": null
}
```

`run_id` 必须写进原始日志的旁车元数据或会话目录；如果车端协议暂时不能携带它，至少要保存“会话开始事件、boot、参数回读、首个 T、结束事件”的完整顺序。

`parameter_version` 是归档版本，还需独立保存 MCU 的 `parameter_revision`、
参数值哈希和确认来源。当前 T 不带 revision，绑定只能由同一 boot 的已确认
参数快照和会话事件建立；中途改参、复位或绑定不明必须分段或结束本轮，
不能用最后一次参数回读覆盖整轮。示例的 `baseline-0p8mps` 只是场景名称，
不是给当前固件写入 0.8 m/s 的能力声明。

## 6. 缺失值和质量规则

### 6.1 缺失状态

禁止使用 `0` 同时表示“测得为零”和“没有数据”。推荐使用：

| 状态 | 含义 |
|---|---|
| `valid` | 有效测量，数值可参与对应指标 |
| `invalid` | 有数据但设备报告无效，例如当前 I 的 `valid=0` |
| `stale` | 有旧值，但超过允许年龄 |
| `missing` | 该字段/包未收到 |
| `dropped` | 根据序号确认中间记录丢失 |
| `not_supported` | 当前固件没有此字段 |
| `corrupt` | 行、CRC、长度或解析失败 |
| `interpolated` | 仅用于展示或对齐，不能冒充原始采样 |

### 6.2 最低质量检查

工作台导入时应检查：

1. 设备时间是否单调，回绕是否按版本规则处理；
2. `T/I` 行字段数、数值范围、有限性和枚举是否合法；
3. `valid=0` 的 IMU 数值是否被标记为无效；
4. `T` 的编码器值是否被错误转换成 m/s；
5. 是否存在重复设备时间、长间隔、异常回退和主机时间倒退；
6. 是否有 `boot_id` 或会话边界改变；
7. 是否出现队列过载、图像中断、控制回复插入和日志截断；
8. 关键数据覆盖率是否足够计算目标指标；
9. 参数、固件和车辆快照是否绑定到本次 `run_id`；
10. 失败、取消、超时和缺测是否保留，而不是过滤掉。

对于当前低频 `T/I`，至少报告：

```text
telemetry_coverage = null  # 当前无序号，无法证明控制样本覆盖率
duplicate_device_time_count
long_gap_count
invalid_imu_fraction
host_receive_delay_available
sequence_available = false
high_frequency_control_log = false
```

可另外报告收到记录数、观察时长和到达间隔；若按目标 100 ms 估算覆盖率，
必须标为估计并记录假设，不能当完整 100 Hz 采样率。

## 7. 带宽、RAM 和记录策略

### 7.1 当前无线链路限制

当前文档配置为 115200、8N1。按每字节 10 bit 计算，UART 理论字节速率上限为
11520 B/s；这是串口线速上限，不是无线有效吞吐。实际还受 RTS、轮询、行头、
ASCII 数字长度、控制回复和图像分片影响。

已有图像负载的量级：

| 数据 | 原始负载 | ASCII HEX 前的量级判断 |
|---|---:|---|
| 94×60 二值 | 720 B/帧 | 可短时诊断，但仍会挤占 T/I |
| 94×60 灰度 | 5640 B/帧 | 不应与高频日志并发连续发送 |
| 188×120 灰度 | 22560 B/帧 | 必须视为低频离线取样，不能当实时图传 |

由于当前图像使用 ASCII HEX 分块，线上的字节数约为原始负载的两倍再加协议开销。以上只用于容量判断，不是实测帧率或延迟承诺。

结论：

- 当前 `T/I` 约 10 Hz 适合状态观察，不适合还原 10 ms PID 波形。
- 实验时必须把“遥测采集”和“图像请求”分成模式；不能在关键动态实验中持续请求 FULL 灰度。
- 俯拍视频应本地独立录制，不能通过车载无线回传每一帧。
- 未来若增加高频日志，优先使用定长二进制批量帧、字段掩码和主机落盘；不要把完整 JSON 或 printf 放进 10 ms tick。

### 7.2 RAM 预算方法

当前固件只做有界发送队列和单帧图像分片，不应假定有足够 RAM 保存整圈高频日志。设计阶段采用公式估算：

```text
每秒日志量 = 每条记录字节数 × 采样频率
环形缓冲 RAM = 每秒日志量 × 保留秒数 + 元数据和保护余量
```

示例仅用于规划，不是当前实测：

| 方案 | 记录大小 | 频率 | 10 秒数据量 | 60 秒数据量 |
|---|---:|---:|---:|---:|
| 定长二进制关键字段 | 64 B | 100 Hz | 64 kB | 384 kB |
| 紧凑二进制扩展字段 | 96 B | 100 Hz | 96 kB | 576 kB |
| ASCII 行文本 | 160 B | 100 Hz | 160 kB | 960 kB |

这还没有计入系统栈、图像缓冲、SDK、队列、DMA 和对齐开销。未做链接文件和运行时测量前，不得宣称某个方案能放进当前 RAM。

表中 kB 为十进制。64/96/160 B 仅是预算情景，不是上文字段的实际序列化长度。
例如 96 B × 100 Hz 已达 9600 B/s，尚未加包头和其他流；
160 B × 100 Hz 达 16000 B/s，已超过 UART 线速上限。
60 秒、96 B/100 Hz 的记录至少需 576000 B，按 UART 理想上限导出也需 50 秒，
实际更长；因此“跑完后全部回传”依赖已验证容量的车端存储，当前并未实现。
不保证每帧摄像头图像可保存或回传，必须独立计算图像率和存储预算。

推荐记录分层：

1. **车端实时层**：只记录/发送定长关键字段和故障事件，绝不阻塞控制；
2. **电脑接收层**：原始行只读保存，立即加主机接收时间和解析状态；
3. **俯拍层**：独立相机本地保存视频，结束后抽帧和轨迹；
4. **派生层**：指标、对齐、诊断和 Agent 输出另存，不覆盖原始数据。

### 7.3 过载和丢弃规则

当记录队列满、RTS 忙或主机处理不过来时：

- 控制 tick 继续运行；
- `STOP`、断链租约和故障状态继续优先；
- 丢弃低优先级图像或派生显示，不静默删除关键事件；
- 增加 `queue_overflow_count`、`dropped_record_count` 和 `last_overflow_time`；
- 在 `RunManifest` 中标记 `data_quality=partial` 或 `low_confidence`；
- 不自动重传旧图像或无限堆积日志；
- 任何重采样/插值都必须写在派生文件，不修改原始记录。

## 8. 安全边界

遥测和日志模块必须保留以下边界：

- 电机 PWM 硬限幅；
- PWM 缓升/执行器限幅；
- 人工 `STOP`；
- 断链超过 500 ms 的停车租约；
- 摄像头丢线、图像超时、编码器异常、超速和配置故障锁定；
- 参数提交的版本、范围、有限值和原子确认；
- 人工 ARM，不能由日志或 Agent 自动解除；
- 原始日志只读，参数快照和失败记录不可覆盖；
- 日志失败不能绕过既有输出关闭路径；未来要求完整日志的正式实验若记录失效，
  应交由控制状态机执行受控停止，不能由日志线程直接操作 PWM；
- 无线 STOP 回复未到达不能被解释为已经停车，必须以车端状态或现场观察为准。

当前 Mac 离线系统只消费这些字段和约束的文档定义，不执行任何真实安全动作。

## 9. 面向 AI 调参的最小可用日志

### 当前阶段：只能使用已有字段

在不修改固件的前提下，Agent 可以做：

- 运行/停止/故障状态回放；
- 左右编码器增量的相对比较；
- PWM 与编码器增量的低频关联；
- 视觉中线、有效位、阈值和帧计数检查；
- IMU 有效性、粗略角速度趋势和校准状态检查；
- 数据间隔、缺失和图像传输干扰诊断。

Agent 不应声称已经完成：

- 速度 PID P/I/D 归因；
- 积分饱和诊断；
- 实际舵角反馈分析；
- 10 ms 延迟和相位裕度分析；
- 车体真实速度或真实横向误差辨识。

### 未来第一版高频日志建议

在真实车辆实验前，车端/上位机协议设计至少应增加：

1. `boot_id + stream_id + sample_seq + device_time_ms`；
2. 左右目标、测量、误差、P/I/D、积分状态；
3. 左右 raw output、limited output、限幅原因；
4. 舵机命令、舵机回读或明确的“无实际角度反馈”标志；
5. 视觉帧序号、采集时间、处理时间、左右边界、中线和有效状态；
6. IMU 原始值、校正值、偏置版本、轴映射和滤波版本；
7. 事件记录：启动、参数应用、ARM、STOP、故障、断链、图像丢失、队列溢出；
8. 实验绑定：`run_id`、参数版本、固件版本、车辆 profile 和赛道 ID。

这是一份需求清单，不代表当前固件已经支持这些字段。

## 10. 离线导入目录建议

原始数据和规范化数据分开保存：

```text
run-2026-0001/
  manifest.json
  firmware.json
  parameters.json
  vehicle-profile.json
  raw/
    wireless-20261014T120000.log
    session-events.jsonl
  normalized/
    telemetry.csv
    imu.csv
    vision.csv
    quality.json
  overhead/
    source-video-path.txt
    trajectory.csv
  derived/
    metrics.json
    diagnosis.json
    next-experiment.json
```

原始无线文本必须保留；规范化 CSV 不能替代它。若数据来自仿真或人工构造案例，`source` 必须明确写成 `simulation` 或 `constructed`，不能伪装成 `real_log`。

以上是可选扩展布局。与统一协议对接时仍保留其根目录 `telemetry.csv`、
`imu.csv`、`vision.csv`、`metrics.json` 等约定，或由经过验证的适配器显式映射。
不要求当前工作台直接读取上述嵌套布局，也不在本任务中修改其路径处理代码。

## 11. 仍需真实实验确认的项目

下列问题不能由当前仓库离线代码回答：

- 逐飞 V2.4 无线模块在当前安装、距离和赛道环境下的实际吞吐、延迟和丢包率；
- T/I 与图像并发时的有效周期和队列溢出行为；
- MCU 运行时剩余 RAM、栈余量和图像缓冲占用；
- 车端 `app_ms` 与真实控制 tick 的抖动；
- 编码器每圈计数、轮径、传动比和负载下速度换算；
- IMU 的实际轴向、偏置、噪声、温漂和滤波延迟；
- 舵机命令到实际舵角的关系、回差和延迟；
- 主机接收时间与俯拍视频时间的同步误差。

这些项目应在未来标定和实车试验中填写到 `VehicleProfile`、`FirmwareSnapshot` 和 `RunManifest`，不能在离线阶段用假设值补齐。
