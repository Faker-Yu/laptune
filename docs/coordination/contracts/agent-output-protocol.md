# Agent 输出协议

本文定义 Codex Agent 对一次或多次离线实验的标准输出。输出必须可审计、可回滚、可由程序解析。

## 1. 顶层结构

```json
{
  "schema_version": "smart-car-offline/v1",
  "record_type": "DiagnosisReport",
  "report_id": "diagnosis-2026-0001",
  "run_ids": ["run-2026-0001"],
  "created_at": "2026-10-14T00:00:00Z",
  "diagnosis_level": "sensor_control",
  "primary_hypothesis": {},
  "alternative_hypotheses": [],
  "evidence": [],
  "missing_data": [],
  "recommended_action": {},
  "optimizer_request": null,
  "candidate_parameters": [],
  "expected_change": [],
  "stop_conditions": [],
  "rollback_config": {},
  "confidence_basis": {},
  "references": [],
  "authority": {
    "real_vehicle_action_allowed": false,
    "requires_human_review": true
  }
}
```

所有字段必须存在；没有内容使用空数组、空对象或 `null`，不能省略导致含义不明。

当前运行时编排在 `decision` 对象中额外提供以下离线审计字段：

```json
{
  "references": [],
  "optimizer_review": {
    "status": "not_requested|awaiting_result|ready_for_review|no_acceptable_candidate",
    "accepted_candidates": [],
    "rejected_candidates": []
  },
  "sandbox_review": {
    "status": "unavailable|inconclusive|supportive|contradictory",
    "basis": "none|simulation_only",
    "decision_weight": "none|low|supporting_only",
    "real_vehicle_validation": false
  },
  "next_experiment": {
    "status": "offline_plan_only",
    "stop_conditions": [],
    "rollback_config": {},
    "human_review_required": true
  },
  "pipeline": [],
  "authority": {
    "real_vehicle_action_allowed": false,
    "requires_human_review": true,
    "offline_only": true
  }
}
```

这些字段用于记录编排结果，不改变顶层 `DiagnosisReport` 的离线权限边界。

## 2. 诊断层级

`diagnosis_level` 只能是：

- `data_quality`：文件、时间戳、来源或覆盖率问题。
- `trajectory`：仅根据俯拍轨迹观察到的现象。
- `sensor_control`：车载传感器、执行器和控制曲线联合诊断。
- `parameter_search`：控制结构固定，适合参数优化。
- `structure_candidate`：需要比较新的控制结构或算法。
- `blocked`：数据不足或安全边界阻止下一步。

## 3. 假设对象

```json
{
  "id": "H1",
  "statement": "出弯阶段存在舵机延迟或转向增益不足",
  "category": "actuator_or_parameter",
  "prior": "experience_and_theory",
  "supporting_evidence": [
    "overhead trajectory shows repeated corner-exit understeer",
    "steering command reaches limit before heading error decreases"
  ],
  "contradicting_evidence": [
    "time alignment is not yet fully resolved"
  ],
  "confidence": 0.55,
  "status": "to_be_tested"
}
```

每份报告至少包含一个主假设和一个替代假设，除非数据质量本身已经阻止诊断。

类别：

- `data`
- `hardware`
- `calibration`
- `vision`
- `implementation`
- `parameter`
- `control_structure`
- `unknown`

## 4. Evidence

证据必须指向具体实验、文件、字段或指标：

```json
{
  "source": "run-2026-0001/metrics.json",
  "observation": "弯中横向 RMS 高于直道 3.1 倍",
  "measurement": 3.1,
  "unit": "ratio",
  "quality": "offline_verified",
  "supports": ["H1"],
  "weakens": ["H2"]
}
```

不能使用“看起来”“经验上通常”作为唯一证据。经验或理论引用必须写入 `references`，并标明它是指导还是本车证据。

## 5. missing_data

每项必须说明：

- 缺少什么；
- 影响哪个判断；
- 是否可以用替代数据；
- 下一步如何补采；
- 在补齐前禁止做什么决定。

示例：

```json
{
  "field": "OverheadFrame.heading_rad",
  "reason": "俯拍视频只有车辆中心点，没有方向标记",
  "impact": "无法区分航向误差和横向偏差共同造成的入弯不足",
  "workaround": "只能保留轨迹层假设",
  "blocking_decision": "禁止直接修改转向 PID 结构"
}
```

## 6. recommended_action

```json
{
  "type": "run_disambiguation_experiment",
  "priority": "high",
  "objective": "区分视觉观察行过短与舵机响应不足",
  "scope": "offline_only",
  "variables": [
    {"name": "camera_row_px", "values": [80, 90, 100]},
    {"name": "steering_kp", "values": [0.8, 1.0, 1.2]}
  ],
  "keep_fixed": ["track_id", "speed_target", "vehicle_profile_version"],
  "reason": "先固定控制结构，只改变一个主要因素"
}
```

动作类型：

- `validate_data`
- `inspect_hardware_assumption`
- `run_replay`
- `run_simulation`
- `run_disambiguation_experiment`
- `request_optimizer`
- `compare_control_structure`
- `blocked_pending_data`

当前 `scope` 必须为 `offline_only`。未来真实实验必须另有人工授权字段，不能由此协议自动触发。

## 7. optimizer_request

仅当控制结构固定、数据质量足够且问题确实属于参数问题时才允许非空：

```json
{
  "enabled": true,
  "objective": "minimize tracking error under completion constraint",
  "fixed_structure": "steering_pd_v1",
  "parameters": [
    {"name": "kp", "range": [0.2, 1.5], "unit": "1"},
    {"name": "kd", "range": [0.0, 0.5], "unit": "s"}
  ],
  "constraints": [
    "parameter_delta_per_round <= 0.2",
    "saturation_fraction <= 0.2"
  ],
  "budget": 24,
  "seed": 42,
  "include_failed_runs": true,
  "requested_output": [
    "ranked_candidates",
    "predicted_metrics",
    "uncertainty",
    "constraint_violations"
  ]
}
```

优化器不负责判断是否要修硬件、重写算法或改变 PID 结构。`fixed_structure` 缺失时，不能调用参数优化。

## 8. candidate_parameters

每个候选必须包含：

- 参数完整快照，而不是只给变化量。
- 来源：`optimizer`、`agent_proposal`、`simulation` 或 `manual_baseline`。
- 预测指标和不确定性。
- 约束检查结果。
- 与当前基线的差异。
- 应用前置条件。
- 回滚版本。

运行时在候选进入 `accepted_candidates` 前，还必须满足：请求中的参数全部存在、没有未知参数、
每个值在请求范围内，并保留 `requires_human_review=true`。这里的 accepted 只表示“通过离线
格式和边界审查”，不是“可写入车辆”。

候选排序不得只按单一预测分数；至少说明完成、误差、饱和、稳定性和数据质量的权衡。

## 9. expected_change

```json
{
  "metric": "corner_exit_lateral_rms_m",
  "baseline": 0.041,
  "expected": 0.030,
  "tolerance": 0.010,
  "direction": "decrease",
  "basis": "simulation_only",
  "verification": "compare same track and seed"
}
```

每个预期必须写依据：

- `theory`
- `experience`
- `historical_correlation`
- `simulation_only`
- `unverified_hypothesis`

## 10. 停止和回滚

`stop_conditions` 至少包含：

- 数据完整率低于阈值；
- 视觉丢线或轨迹检测置信度过低；
- 输出持续饱和；
- 指标恶化超过允许范围；
- 候选违反参数边界；
- 结果无法重复；
- 模型与数据严重不一致。

`rollback_config` 必须包含：

```json
{
  "baseline_parameter_version": "params-0001",
  "baseline_vehicle_profile_version": "vehicle-0001",
  "restore_files": ["parameters.json"],
  "reason": "candidate is only offline and not yet accepted",
  "human_review_required": true
}
```

## 11. Agent 禁止行为

- 只看单条波形就给确定结论。
- 把优化器第一名直接当作下一步答案。
- 将沙盒最优参数当作实车最优参数。
- 同时修改多个控制层而没有对照。
- 把经验结论写成当前车辆规律。
- 在缺失时间对齐、轨迹置信度或关键传感器时强行调参。
- 生成会连接车辆、烧录、ARM 或自动控车的命令。
