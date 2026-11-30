import { clamp } from './pid';
import type {
  ActuatorDisturbanceConfig,
  EncoderMeasurement,
  ExperimentConfig,
  FirmwareUnitMapping,
  ParameterRecord,
  RunResult,
  Sample,
  SimulationPredictionDeclaration,
  SimulationMode,
  SensorDisturbanceConfig,
  VehicleDisturbanceConfig,
  VehicleProfile,
  ExperimentExport,
} from './types';

export const DEFAULT_FIRMWARE_MAPPING: FirmwareUnitMapping = {
  version: 1,
  controlPeriodMs: 10,
  encoder: {
    countsPerRevolution: null,
    countUnit: 'count/10ms',
    positiveForward: true,
  },
  motor: {
    normalizedMin: 0,
    normalizedMax: 1,
    pwmMin: 0,
    pwmMax: 10000,
    pwmUnit: 'duty/10000',
  },
  steering: {
    commandUnit: 'servo-command',
    commandMin: 0,
    neutral: 90,
    commandMax: 180,
    negativeAngleDeg: null,
    positiveAngleDeg: null,
  },
};

export const PARAMETER_UNITS: Record<string, string> = {
  mass: 'kg', wheelbase: 'm', tread: 'm', wheelRadius: 'm',
  motorTau: 's', motorForce: 'N', servoTau: 's', servoDelayMs: 'ms',
  maxSteerDeg: 'deg', grip: 'dimensionless',
  'camera.height': 'm', 'camera.pitchDeg': 'deg', 'camera.fovDeg': 'deg',
  'camera.row': 'pixel', 'camera.latencyMs': 'ms', 'camera.noise': 'gray-level',
  'imu.bias': 'rad/s', 'imu.noise': 'rad/s', 'imu.latencyMs': 'ms',
};

export const DEFAULT_ACTUATOR_DISTURBANCES: ActuatorDisturbanceConfig = {
  motor: {
    deadZone: 0,
    leftGain: 1,
    rightGain: 1,
    responseScale: 1,
    commandDelayMs: 0,
    outputNoise: 0,
  },
  steering: {
    deadZoneDeg: 0,
    gain: 1,
    backlashDeg: 0,
    commandDelayMs: 0,
    outputNoiseDeg: 0,
  },
};

export const DEFAULT_SENSOR_DISTURBANCES: SensorDisturbanceConfig = {
  encoder: {
    quantization: true,
    dropoutProbability: 0,
    scaleBias: 0,
  },
  camera: {
    dropoutProbability: 0,
    pixelNoise: 0,
  },
  imu: {
    dropoutProbability: 0,
    bias: 0,
    noise: 0,
    latencyMs: 0,
  },
};

export const DEFAULT_VEHICLE_DISTURBANCES: VehicleDisturbanceConfig = {
  gripScale: 1,
  slipRatio: 0,
  lateralSlipDeg: 0,
};

const source = (sourceRef: string): Omit<ParameterRecord, 'unit'> => ({
  source: 'assumption',
  sourceRef,
  confidence: 'low',
  uncertainty: null,
  uncertaintyKind: 'absolute',
});

export const DEFAULT_VEHICLE_PROFILE: VehicleProfile = {
  version: 1,
  id: 'teaching-default-v1',
  label: '教学默认车辆参数',
  calibrationStatus: 'uncalibrated',
  parameters: {
    mass: { ...source('camera-car-sandbox default'), unit: 'kg' },
    wheelbase: { ...source('camera-car-sandbox default'), unit: 'm' },
    tread: { ...source('camera-car-sandbox default'), unit: 'm' },
    wheelRadius: { ...source('camera-car-sandbox default'), unit: 'm' },
    motorTau: { ...source('camera-car-sandbox default'), unit: 's' },
    motorForce: { ...source('camera-car-sandbox default'), unit: 'N' },
    servoTau: { ...source('camera-car-sandbox default'), unit: 's' },
    servoDelayMs: { ...source('camera-car-sandbox default'), unit: 'ms' },
    maxSteerDeg: { ...source('camera-car-sandbox default'), unit: 'deg' },
    grip: { ...source('camera-car-sandbox default'), unit: 'dimensionless' },
    ...Object.fromEntries(Object.entries(PARAMETER_UNITS)
      .filter(([key]) => key.includes('.'))
      .map(([key, unit]) => [key, { ...source('camera-car-sandbox default'), unit }])),
  },
};

export function createPredictionDeclaration(
  mode: SimulationMode,
  profile: VehicleProfile,
): SimulationPredictionDeclaration {
  const calibrated = profile.calibrationStatus === 'calibrated' || profile.calibrationStatus === 'partially-calibrated';
  const status = calibrated ? 'calibrated-structure-pending-holdout' : 'educational-assumption';
  const modeText = mode === 'educational'
    ? 'EducationalMode：使用 SI 单位和简化车辆模型。'
    : 'FirmwareEquivalentMode：执行单位、周期与量化适配；仍运行教学 PID，不等于真实固件执行或数字孪生。';
  return {
    version: 1,
    mode,
    modeLabel: mode === 'educational' ? 'EducationalMode' : 'FirmwareEquivalentMode',
    executionBoundary: 'offline-sandbox-only',
    status,
    statement: `${modeText} 当前参数状态为 ${profile.calibrationStatus}；结果只能作为离线仿真预测，不能作为实车验证结论。`,
    allowedUses: [
      '比较控制结构和参数变化在同一仿真条件下的趋势',
      '生成待实车验证的候选实验和敏感性分析',
      '检查单位、采样周期、限幅和扰动配置是否明确',
    ],
    prohibitedClaims: [
      '不得声称已经完成数字孪生',
      '不得把仿真最优参数直接写入实车',
      '不得把仿真完赛或稳定性当作实车验证',
      '不得由该接口执行无线调参、烧录或车辆控制',
    ],
    limitations: [
      '引擎固定物理步长 5 ms、速度/内环 10 ms、视觉/外环 20 ms；不模拟任意固件调度',
      'PID 仍使用秒、m/s 和 rad；不转换固件 PID 增益或视觉像素比例系数',
      'PWM 和舵机默认命令范围为接口示例，必须核对实际固件；没有标定的角度映射返回 null',
      '轮速来自射线轮转动，不能验证真实轮胎空转或真实侧滑',
      '参数来源标签由调用方提供，校准标签不代表拟合成功或留出验证通过',
    ],
    realVehicleValidated: false,
  };
}

export function buildExperimentExport(run: RunResult): ExperimentExport {
  const replay = buildSimulationReplay(run);
  return {
    version: 1,
    exportType: 'offline-simulation-experiment',
    sourceType: 'simulation',
    clockDomain: 'simulation',
    prediction: structuredClone(replay.prediction),
    run: structuredClone(run),
    replay: {
      sampleCount: replay.sampleCount,
      timeRange: structuredClone(replay.timeRange),
      samples: structuredClone(replay.samples),
    },
  };
}

export function normalizedMotorToPwm(output: number, mapping: FirmwareUnitMapping): number {
  const normalized = clamp(output, mapping.motor.normalizedMin, mapping.motor.normalizedMax);
  const fraction = (normalized - mapping.motor.normalizedMin)
    / (mapping.motor.normalizedMax - mapping.motor.normalizedMin);
  return Math.round(mapping.motor.pwmMin + fraction * (mapping.motor.pwmMax - mapping.motor.pwmMin));
}

export function pwmToNormalizedMotor(pwm: number, mapping: FirmwareUnitMapping): number {
  const fraction = (clamp(pwm, mapping.motor.pwmMin, mapping.motor.pwmMax) - mapping.motor.pwmMin)
    / (mapping.motor.pwmMax - mapping.motor.pwmMin);
  return mapping.motor.normalizedMin + fraction
    * (mapping.motor.normalizedMax - mapping.motor.normalizedMin);
}

export function normalizedSteeringToFirmwareCommand(
  normalized: number,
  mapping: FirmwareUnitMapping,
): number {
  const value = clamp(normalized, -1, 1);
  return value >= 0
    ? mapping.steering.neutral + value * (mapping.steering.commandMax - mapping.steering.neutral)
    : mapping.steering.neutral + value * (mapping.steering.neutral - mapping.steering.commandMin);
}

export function firmwareCommandToNormalizedSteering(
  command: number,
  mapping: FirmwareUnitMapping,
): number {
  if (command >= mapping.steering.neutral) {
    return clamp(
      (command - mapping.steering.neutral)
      / (mapping.steering.commandMax - mapping.steering.neutral),
      0,
      1,
    );
  }
  return clamp(
    (command - mapping.steering.neutral)
    / (mapping.steering.neutral - mapping.steering.commandMin),
    -1,
    0,
  );
}

export function firmwareCommandToSteeringAngleDeg(command: number, mapping: FirmwareUnitMapping): number | null {
  const { negativeAngleDeg, positiveAngleDeg } = mapping.steering;
  if (negativeAngleDeg === null || positiveAngleDeg === null) return null;
  const normalized = firmwareCommandToNormalizedSteering(command, mapping);
  return normalized >= 0 ? normalized * positiveAngleDeg : -normalized * negativeAngleDeg;
}

export function steeringAngleDegToFirmwareCommand(angle: number, mapping: FirmwareUnitMapping): number | null {
  const { negativeAngleDeg, positiveAngleDeg } = mapping.steering;
  if (negativeAngleDeg === null || positiveAngleDeg === null) return null;
  return normalizedSteeringToFirmwareCommand(
    angle >= 0 ? angle / positiveAngleDeg : -angle / negativeAngleDeg, mapping,
  );
}

export function speedToEncoderCountsPerPeriod(
  speedMps: number,
  wheelRadiusM: number,
  mapping: FirmwareUnitMapping,
): number | null {
  const countsPerRevolution = mapping.encoder.countsPerRevolution;
  if (!(countsPerRevolution && countsPerRevolution > 0) || !(wheelRadiusM > 0)) return null;
  return speedMps / (2 * Math.PI * wheelRadiusM) * countsPerRevolution
    * (mapping.controlPeriodMs / 1000)
    * (mapping.encoder.positiveForward ? 1 : -1);
}

export function encoderCountsPerPeriodToSpeed(
  counts: number,
  wheelRadiusM: number,
  mapping: FirmwareUnitMapping,
): number | null {
  const countsPerRevolution = mapping.encoder.countsPerRevolution;
  if (!(countsPerRevolution && countsPerRevolution > 0) || !(wheelRadiusM > 0)) return null;
  return counts / countsPerRevolution * (2 * Math.PI * wheelRadiusM)
    / (mapping.controlPeriodMs / 1000)
    * (mapping.encoder.positiveForward ? 1 : -1);
}

export function quantizeEncoderMeasurement(
  speedMps: number,
  wheelRadiusM: number,
  mapping: FirmwareUnitMapping,
  disturbance: SensorDisturbanceConfig['encoder'],
  random: () => number,
  remainder = 0,
): EncoderMeasurement {
  if (disturbance.dropoutProbability > 0 && random() < disturbance.dropoutProbability) {
    return { speedMps: null, counts: null, remainder, dropped: true };
  }
  const biasedSpeed = speedMps * (1 + disturbance.scaleBias);
  const expectedCounts = speedToEncoderCountsPerPeriod(biasedSpeed, wheelRadiusM, mapping);
  if (!disturbance.quantization || expectedCounts === null) {
    return { speedMps: biasedSpeed, counts: null, remainder, dropped: false };
  }
  const total = expectedCounts + remainder;
  const counts = Math.round(total);
  const nextRemainder = total - counts;
  return {
    speedMps: encoderCountsPerPeriodToSpeed(counts, wheelRadiusM, mapping),
    counts,
    remainder: nextRemainder,
    dropped: false,
  };
}

export function applyMotorDisturbance(
  output: number,
  side: 'left' | 'right',
  config: ActuatorDisturbanceConfig['motor'],
  random: () => number,
): number {
  const deadZone = config.deadZone;
  const magnitude = Math.abs(output);
  if (magnitude <= deadZone) return 0;
  const normalized = (magnitude - deadZone) / (1 - deadZone);
  const gain = side === 'left' ? config.leftGain : config.rightGain;
  const noisy = normalized * gain + (config.outputNoise ? (random() * 2 - 1) * config.outputNoise : 0);
  return Math.sign(output) * clamp(noisy, 0, 1);
}

export function applySteeringDisturbance(
  command: number,
  maxSteerRad: number,
  config: ActuatorDisturbanceConfig['steering'],
  random: () => number,
  previousOutput = 0,
): number {
  const maxDeg = maxSteerRad * 180 / Math.PI;
  const commandDeg = command * 180 / Math.PI;
  const deadZone = Math.max(0, config.deadZoneDeg);
  const magnitude = Math.abs(commandDeg);
  const target = Math.sign(commandDeg) * Math.max(0, magnitude - deadZone) * config.gain;
  // A play operator holds position inside the backlash gap, including reversal.
  const halfGap = config.backlashDeg / 2;
  const adjustedDeg = clamp(previousOutput * 180 / Math.PI, target - halfGap, target + halfGap)
    + (config.outputNoiseDeg ? (random() * 2 - 1) * config.outputNoiseDeg : 0);
  return clamp(adjustedDeg / maxDeg, -1, 1) * maxSteerRad;
}

export function isFirmwareEquivalent(config: ExperimentConfig): boolean {
  return config.bridge.mode === 'firmware-equivalent';
}

export interface SimulationReplay {
  version: 1;
  runId: string;
  sourceType: 'simulation';
  clockDomain: 'simulation';
  sampleCount: number;
  timeRange: { start: number | null; end: number | null };
  prediction: SimulationPredictionDeclaration;
  samples: Sample[];
}

function checkSamples(samples: readonly { time: number }[]): void {
  let previous = -Infinity;
  for (const sample of samples) {
    if (!sample || !Number.isFinite(sample.time) || sample.time <= previous) {
      throw new Error('回放时间必须是严格递增的有限秒数');
    }
    previous = sample.time;
  }
}

export function buildSimulationReplay(
  run: RunResult,
  window: { start: number; end: number } | null = null,
): SimulationReplay {
  if (!run || run.version !== 1 || !run.id || !run.config || !Array.isArray(run.samples)) {
    throw new Error('需要完整的沙盒运行结果');
  }
  checkSamples(run.samples);
  if (window && (!Number.isFinite(window.start) || !Number.isFinite(window.end) || window.start > window.end)) {
    throw new Error('回放时间窗口无效');
  }
  const samples = run.samples.filter(s => !window || (s.time >= window.start && s.time <= window.end))
    .map(s => structuredClone(s));
  return {
    version: 1, runId: run.id, sourceType: 'simulation', clockDomain: 'simulation',
    sampleCount: samples.length,
    timeRange: { start: samples[0]?.time ?? null, end: samples.at(-1)?.time ?? null },
    prediction: createPredictionDeclaration(run.config.bridge.mode, run.config.bridge.vehicleProfile),
    samples,
  };
}

export interface AlignedObservation {
  time: number;
  speedMps: number | null;
  yawRateRadPerSec: number | null;
}

export interface ObservationSeries {
  runId: string;
  sourceType: 'synthetic' | 'constructed' | 'real_log';
  sourceRef: string;
  clockDomain: 'experiment_aligned';
  speedUnit: 'm/s';
  yawRateUnit: 'rad/s';
  samples: AlignedObservation[];
}

export interface GapMetric {
  matched: number;
  bias: number | null;
  mae: number | null;
  rmse: number | null;
}

export interface SimulationGapReport {
  version: 1;
  simulationRunId: string;
  observationRunId: string | null;
  sourceType: ObservationSeries['sourceType'] | null;
  sourceRef: string | null;
  status: 'simulation_only' | 'real_vehicle_pending';
  realVehicleValidated: false;
  timeToleranceSeconds: number;
  observedCount: number;
  matchedCount: number;
  coverage: number | null;
  speedMps: GapMetric;
  yawRateRadPerSec: GapMetric;
  limitations: string[];
}

function summarizeGap(errors: number[]): GapMetric {
  const n = errors.length;
  return {
    matched: n,
    bias: n ? errors.reduce((a, b) => a + b, 0) / n : null,
    mae: n ? errors.reduce((a, b) => a + Math.abs(b), 0) / n : null,
    rmse: n ? Math.sqrt(errors.reduce((a, b) => a + b * b, 0) / n) : null,
  };
}

// Inputs must already share an experiment-aligned time axis; raw MCU ticks are not comparable.
export function compareSimulationToObservations(
  run: RunResult,
  observations: ObservationSeries | null,
  timeToleranceSeconds = 0.01,
): SimulationGapReport {
  const replay = buildSimulationReplay(run);
  if (replay.samples.some(s => !Number.isFinite(s.speed) || !Number.isFinite(s.yawRate))) {
    throw new Error('仿真速度或横摆角速度样本无效');
  }
  if (!Number.isFinite(timeToleranceSeconds) || timeToleranceSeconds < 0) {
    throw new Error('匹配时间容差无效');
  }
  if (observations) {
    if (!observations.runId?.trim() || !observations.sourceRef?.trim()
      || !['synthetic', 'constructed', 'real_log'].includes(observations.sourceType)
      || observations.clockDomain !== 'experiment_aligned'
      || observations.speedUnit !== 'm/s' || observations.yawRateUnit !== 'rad/s'
      || !Array.isArray(observations.samples)) throw new Error('实测来源、时间轴或 SI 单位不明确');
    checkSamples(observations.samples);
    for (const sample of observations.samples) {
      if ((sample.speedMps !== null && !Number.isFinite(sample.speedMps))
        || (sample.yawRateRadPerSec !== null && !Number.isFinite(sample.yawRateRadPerSec))) {
        throw new Error('观测值必须是有限 SI 数值或 null');
      }
    }
  }
  const speedErrors: number[] = [], yawErrors: number[] = [];
  let matched = 0, index = 0;
  for (const actual of observations?.samples ?? []) {
    while (index + 1 < replay.samples.length
      && replay.samples[index + 1].time <= actual.time) index++;
    const first = replay.samples[index], second = replay.samples[index + 1];
    const nearest = first && second && Math.abs(second.time - actual.time) < Math.abs(first.time - actual.time)
      ? second : first;
    if (!nearest || Math.abs(nearest.time - actual.time) > timeToleranceSeconds) continue;
    matched++;
    if (actual.speedMps !== null) speedErrors.push(nearest.speed - actual.speedMps);
    if (actual.yawRateRadPerSec !== null) {
      yawErrors.push(nearest.yawRate - actual.yawRateRadPerSec);
    }
  }
  const observedCount = observations?.samples.length ?? 0;
  return {
    version: 1, simulationRunId: replay.runId,
    observationRunId: observations?.runId ?? null,
    sourceType: observations?.sourceType ?? null, sourceRef: observations?.sourceRef ?? null,
    status: observations?.sourceType === 'real_log' || !observations ? 'real_vehicle_pending' : 'simulation_only',
    realVehicleValidated: false, timeToleranceSeconds, observedCount, matchedCount: matched,
    coverage: observedCount ? matched / observedCount : null,
    speedMps: summarizeGap(speedErrors), yawRateRadPerSec: summarizeGap(yawErrors),
    limitations: [
      '仅比较预先对齐到同一实验时间轴的 SI 数据；不读取原始日志或推断编码器/IMU 安装标定',
      '最近邻匹配不插值、不外推；覆盖率按观测帧计算，重复匹配同一仿真帧不构成独立证据',
      '尚需核对赛道、车辆、控制结构和采样条件，并用独立留出实车数据验证',
    ],
  };
}

export interface SensitivityComparison {
  version: 1;
  baselineRunId: string;
  candidateRunId: string;
  status: 'simulation_only';
  metric: 'rmsError' | 'maxError' | 'saturationPercent';
  baseline: number;
  candidate: number;
  delta: number;
  realVehicleValidated: false;
}

export function compareSimulationSensitivity(
  baseline: RunResult,
  candidate: RunResult,
  metric: SensitivityComparison['metric'],
): SensitivityComparison {
  buildSimulationReplay(baseline); buildSimulationReplay(candidate);
  const a = baseline.config, b = candidate.config;
  if (a.track !== b.track || a.lab !== b.lab || a.controller !== b.controller
    || a.seed !== b.seed || a.bridge.mode !== b.bridge.mode || a.targetSpeed !== b.targetSpeed
    || a.positionTarget !== b.positionTarget
    || JSON.stringify(a.vehicle) !== JSON.stringify(b.vehicle)
    || JSON.stringify(a.camera) !== JSON.stringify(b.camera)
    || JSON.stringify(a.imu) !== JSON.stringify(b.imu)
    || JSON.stringify(a.bridge.disturbances) !== JSON.stringify(b.bridge.disturbances)
    || JSON.stringify(a.bridge.vehicleProfile) !== JSON.stringify(b.bridge.vehicleProfile)
    || JSON.stringify(a.bridge.firmwareMapping) !== JSON.stringify(b.bridge.firmwareMapping)) {
    throw new Error('敏感性比较需要相同赛道、工况、模型和随机种子');
  }
  if (baseline.status !== candidate.status || baseline.status === 'cancelled') {
    throw new Error('敏感性比较需要相同且非取消的运行状态');
  }
  const baseValue = baseline.metrics[metric], candidateValue = candidate.metrics[metric];
  if (!Number.isFinite(baseValue) || !Number.isFinite(candidateValue)) throw new Error('敏感性指标无效');
  return {
    version: 1, baselineRunId: baseline.id, candidateRunId: candidate.id,
    status: 'simulation_only', metric, baseline: baseValue, candidate: candidateValue,
    delta: candidateValue - baseValue, realVehicleValidated: false,
  };
}
