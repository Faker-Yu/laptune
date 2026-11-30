# 循迹实验室

React、TypeScript、Three.js 与 Rapier 3D 的摄像头组智能车教学沙盒。

## 运行

```sh
pnpm install
pnpm dev
```

默认端口为 5173，已被占用时 Vite 自动选择可用端口。以终端实际输出为准。

推荐 Node.js 24 和 pnpm 11。开发服务监听本机地址。

## 验证

```sh
pnpm build
pnpm test
LAB_URL=http://127.0.0.1:5174 pnpm qa
QA_BROWSER=webkit LAB_URL=http://127.0.0.1:5174 pnpm qa:cross-browser
```

浏览器测试需要 Playwright Chromium；可运行 `pnpm exec playwright install chromium`，或通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定本机已有兼容 Chromium。截图和机器可读结果写入 `qa-artifacts/`。

跨浏览器检查需先运行 `pnpm exec playwright install webkit`，也可安装 Firefox 后设置 `QA_BROWSER=firefox`。该检查覆盖速度阶跃、椭圆与 S 弯基线、关闭视觉以及桌面和移动布局；Playwright WebKit 的结果不等同于完整 Safari 发行版验证。

## 学习资料

- [实验说明](public/docs/实验说明.md)
- [模型假设](public/docs/模型假设.md)
- [验收报告](public/docs/验收报告.md)

独立的 `sim` 模块定义物理、传感器、控制器、结果与搜索；`ui` 模块和 React 不参与控制决策。`window.__sandbox` 仅在 Vite 开发模式暴露，用于浏览器验收。生产构建不暴露测试接口。

该教学模型的实车标定尚待验证，仿真 PID 参数仅供教学实验。

双环实验已在首版沙盒中开放：位置→速度台架、角速度内环与舵角内环阶跃，以及视觉→角速度和视觉→舵角串级循迹。先完成对应内环阶跃，再比较串级循迹。

## T008：沙盒与实车模型桥接边界

`ExperimentConfig.bridge` 提供一个离线桥接接口，但不连接车辆：

- `mode = educational`：使用 SI 单位和教学假设，适合学习控制规律；
- `mode = firmware-equivalent`：保留物理仿真仍在 SI 单位中运行，同时显式映射控制周期、编码器 `count/10ms`、电机 PWM 量程和舵机命令量程，并可注入量化、死区、延迟、左右不一致和丢帧；
- `vehicleProfile`：记录车辆参数的来源、置信度、单位和不确定度。默认 profile 是 `uncalibrated`，不是实车标定结果；
- `firmwareMapping`：需要未来标定结果填入编码器每圈计数、舵机命令与角度关系等字段。缺少每圈计数时，编码器换算明确返回不可用，而不是猜一个数；
- `disturbances`：区分执行器扰动和传感器扰动，所有默认值为零；
- `Simulation.prediction`：明确当前结果只能用于离线仿真预测，不能证明数字孪生或实车验证。

桥接接口只做单位、采样与扰动建模，不做无线接收、烧录、ARM、STOP 或车辆控制。实车数据到位后，应先更新 `VehicleProfile` 和 `FirmwareUnitMapping`，再用留出日志检查仿真预测误差；在此之前不得把沙盒参数直接迁移到固件。

### 离线回放与比较接口

`src/sim/bridge.ts` 导出三个纯函数，均不连接设备：

- `buildSimulationReplay(run, window?)`：读取已保存 `RunResult.samples`，检查秒时间严格递增，返回独立副本、来源 `simulation`、时间范围和未验证声明。它不是重新运行物理引擎；浏览器历史记录可能只保留降采样样本。
- `compareSimulationToObservations(run, observations, toleranceSeconds?)`：输入可为 `null`（没有观测时报告待实车验证），或带 `runId`、`sourceRef`、`sourceType` 的预处理观测。观测必须已对齐到同一实验时间轴，速度 `m/s`、横摆角速度 `rad/s`；缺测字段用 `null`，不可直接传原始 MCU 时间、`count/10ms` 或未核对轴方向的陀螺仪数据。按最近邻在容差内配对，不插值；输出观测帧覆盖率以及各字段配对数量、仿真减观测的偏差、MAE 和 RMSE。默认容差 0.01 秒是接口示例而非已标定时差，须根据采样/对齐误差另行设定。`realVehicleValidated` 恒为 `false`。
- `compareSimulationSensitivity(baseline, candidate, metric)`：只比较相同赛道、实验模式、控制结构、随机种子、车体/相机/IMU、桥接模型和工况的非取消结果，可选 `rmsError`、`maxError`、`saturationPercent`。返回候选减基线的数值，不是归因证明；调用方仍需记录改动参数和独立重复实验。

以上是沙盒数据接口，不导入工作台 CSV、不替代工作台的 `build_replay`，也不自动读取或验证真实车辆数据。未来对比需要先人工核对车辆/赛道/固件快照、时间与单位映射及数据来源，再用独立留出数据评价差距。当前无真实标定/实测记录，任何差距报告均不得标注为实车验证通过。
