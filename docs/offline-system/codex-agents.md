# Codex 离线分析

在仓库根目录运行 Codex，提供本地实验目录，例如“分析这一轮实验：`artifacts/laptune-demo/experiments/baseline`”。项目 `AGENTS.md` 指定主流程。四个角色定义在 `.codex/agents/`，调参约定在 `skills/smart-car-tuning/`。使用支持自定义角色的 Codex 版本、信任当前项目，并配置可用的模型账号。

质量门通过后，主会话依次派发俯拍观察和车载诊断。确认固定结构参数问题、批准范围且通过程序检查后，才执行优化器和候选审查。最终执行安全复核并生成 `codex-report.md`。资料不足或角色失败时，报告显示实际阶段和失败原因。运行和材料均保存到实验目录。

可通过独立会话查看事件归档。将公开数据目录放到仓库之外，给审计程序指定一个全新的输出目录。

```sh
export PYTHONPATH=experiment-studio
trial="$(mktemp -d)"
cp -R artifacts/laptune-demo/experiments/baseline "$trial/input"
python3 experiment-studio/qa/codex_cli_runner.py \
  --case "$trial/input" --output "$trial/audit" --execute
```

省略 `--execute` 时只准备输入。真正的模型会话需要联网，也可能消耗账户额度。`analysis-report.json` 等程序规则报告与 `codex-report.md` 模型报告独立记录。

在 Codex CLI `0.171.0-alpha.13.2` 上，实测 `exec --json` 可能省略自定义角色的启动事件。审计脚本缺少事件时会标记未验证。复核时可用 `events.jsonl` 首条 `thread.started` 的会话编号，在本机 Codex 会话日志里配对检查 `spawn_agent` 调用、返回值与各层归档的时间顺序。会话日志可能含实验内容，公开报告只需记录核验结论。

本地安装了沙盒和 Playwright Chromium 后，可用 `python3 -m smart_car_studio.cli codex-sandbox <实验目录>` 运行 Rapier 原生扰动趋势。适配器自动定位仓库内的沙盒。左右轮 PI 候选与 Rapier 控制器的数值对应仍待标定。
