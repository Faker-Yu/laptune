# LapTune · 智能车自动调参实验室

**一辆车跑完一圈，AI 能不能用这一圈的证据，设计出下一圈值得做的实验？**

LapTune 把赛道调试做成可回放、可复现的工程实验。它从俯拍轨迹、车载视觉、编码器和 IMU 日志出发，围绕异常提出假设，选择最小区分实验，再用受约束的搜索和独立复测决定候选参数能否保留。第一站是摄像头组竞赛智能车，长期目标是让小型机器人也能把调试经验沉淀为可共享的实验和证据。

[**在线玩沙盒**](https://a0984076234-byte.github.io/laptune/) · [**本地跑完整实验**](#本地跑完整实验) · [**查看调参报告**](docs/demo-report.md) · [English](README.en.md)

[![LapTune 沙盒实录。车辆在环岛行驶，右侧显示车载检测图，下方显示实时转向响应。](docs/assets/sandbox-desktop.png)](https://a0984076234-byte.github.io/laptune/)

<sub>浏览器实时运行截图。环岛为固定方向的教学场景。</sub>

## 速度跟得更准，车却跑偏了

我们用一段合成直道实验搜索左右车轮的 PI 增益，再把同一组候选放到椭圆、S 弯和紧弯上，用五个新种子逐对复测。

| 留出复测 | 结果 |
| --- | ---: |
| 可比较的基线与候选 | 15 / 15 |
| 候选速度误差下降 | 15 / 15 |
| 候选横向误差未增加 | 0 / 15 |
| 同时达到两项目标 | **0 / 15，候选被拒绝** |

例如在椭圆赛道种子 `901`，速度误差从 `0.699` 降至 `0.669 m/s`，横向误差却从 `4.98` 增至 `7.59 cm`。两组都完成了实验，只看完成状态会漏掉这次退化。报告逐项给出原始数据位置、判定依据、停止条件和原始参数快照。[阅读案例](docs/demo-report.md)

## 每一轮怎么走

```mermaid
flowchart LR
  A["合成实验或本地日志"] --> B["完整性与时间轴检查"]
  B --> C["观察层 · 只看俯拍"]
  C --> D["分析层 · 对齐车载数据"]
  D --> E["解决层 · 设计区分实验"]
  E -->|证据充分且获准| F["固定结构候选搜索"]
  E -->|证据不足或疑似其他原因| G["补数据或对照实验"]
  F --> H["候选审查与配对复测"]
  G --> I["复核、下一轮方案与回滚"]
  H --> I
```

| 模块 | 能做什么 |
| --- | --- |
| 实验工作台 | 回放轨迹和遥测，检查数据质量，比较历史实验，导出报告 |
| Codex Agent | 按观察、分析、解决和安全复核推进，分别记录模型判断、数据定位、理论和经验引用 |
| 确定性优化器 | 在获准的固定结构内搜索，保留失败候选，用预设指标和留出数据复测 |
| Three.js / Rapier 沙盒 | 通过实时渲染的车载图像闭环循迹，观察环岛、十字、舵机延迟、抓地力和串级控制 |

## 本地跑完整实验

Python 3.9+ 即可复现公开案例，无需安装 Python 第三方包或配置模型账户。

```sh
git clone https://github.com/a0984076234-byte/laptune.git
cd laptune
export PYTHONPATH=experiment-studio
python3 demo/reproduce.py artifacts/laptune-demo
python3 -m smart_car_studio.server --port 8765 \
  --experiments-root artifacts/laptune-demo/experiments
```

打开 [本机工作台](http://127.0.0.1:8765)，对比 `vx-4d0f` 的基线观察与 `vx-c771` 的时间倒退案例。逐对复测数据和结论在 `artifacts/laptune-demo/report.json` 与同级 `retest/`。每次运行指定一个新输出目录。

- 运行本地物理实验见[沙盒手册](camera-car-sandbox/README.md)。
- 配置了 Codex 的用户可运行可选的[三层模型分析](docs/offline-system/codex-agents.md)。模型服务需联网。
- [下载首版和公开案例](https://github.com/a0984076234-byte/laptune/releases/tag/v0.1.0) · [查看验收记录](docs/verification.md) · [浏览理论与经验来源](docs/research/tuning/README.md)

## 当前状态

`v0.1.0` 面向离线学习和合成实验。确定性流程、模型报告、合成参数复测和 Rapier 扰动趋势各有独立记录。未来优先验证实车标定、俯拍测量误差和跨赛道诊断，再研究实际调参收益。工作台当前只监听本机，实车通信和自动写参不在首版范围内。

欢迎贡献公开可重放的故障案例、评分指标和沙盒实验。项目采用 [MIT](LICENSE)，第三方组件和资料见[署名及许可](THIRD_PARTY_NOTICES.md)。
