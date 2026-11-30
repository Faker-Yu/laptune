# 主动仿真对照

在 `car` 仓库根目录执行（需要本目录的 Node 依赖和 Playwright Chromium；
也可设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向本机 Chromium）：

```sh
PYTHONPATH=experiment-studio python3 -m smart_car_studio.sandbox_adapter \
  --track oval --seed 42
```

Python 接口：`smart_car_studio.sandbox_adapter.run_comparison(output, *,
track="oval", seed=42, servo_delay_ms=60, grip_scale=0.7,
camera_latency_ms=60, camera_pixel_noise=8, node_executable=None)`。
它启动本机临时 Vite 服务和 Node Playwright Chromium，在浏览器中依次调用
`window.__sandbox.run`。四组均使用浏览器原生默认 PID 与同一赛道/种子：
baseline、舵机延迟、抓地力比例、相机延迟及像素噪声。完整 `config`、
`metrics`、`samples`、状态、原因、浏览器版本及源码 SHA-256 写入 JSON。
`comparison` 记录相对基线的数值差。默认归档为沙盒 `qa-artifacts/` 内带 UTC
时间戳的 JSON；显式 `--output` 也只能在沙盒目录且不能覆盖已有文件。
失败时不写归档；运行结束关闭浏览器和本地服务。抓地力比例变化可能在
当前赛道与速度下没有可观测指标差异，不能将其解读为实车抓地力不重要。

`basis=simulation_only`，仅供扰动敏感性分析。工作台左右轮 PID 的定义、
量纲和采样周期不能直接映射成此沙盒候选；该接口不接受或优化 PID，也不连接实车。
