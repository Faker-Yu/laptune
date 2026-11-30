import { DEFAULT_ACTUATOR_DISTURBANCES, DEFAULT_FIRMWARE_MAPPING, DEFAULT_SENSOR_DISTURBANCES, DEFAULT_VEHICLE_DISTURBANCES, DEFAULT_VEHICLE_PROFILE, PARAMETER_UNITS } from './bridge';
import type { ExperimentConfig, PIDConfig } from './types';

const pid = (kp: number, ki: number, kd: number, integralLimit = 1): PIDConfig => ({
  kp, ki, kd, integralLimit, derivativeTau: 0.04, antiWindup: true,
});

export const DEFAULT_CONFIG: ExperimentConfig = {
  version: 1,
  track: 'oval', seed: 42, formal: false, lab: 'track', controller: 'direct',
  targetSpeed: 0.8,
  speed: pid(1.2, 2, 0, 0.8),
  steering: pid(1.2, 0, 0.10, 0.3),
  inner: pid(0.6, 0.5, 0.01, 0.4),
  position: pid(2, 0, 0, 0.5),
  vehicle: {
    mass: 1, wheelbase: 0.25, tread: 0.16, wheelRadius: 0.032,
    motorTau: 0.10, motorForce: 2, servoTau: 0.08, servoDelayMs: 0,
    maxSteerDeg: 25, grip: 2,
  },
  camera: {
    height: 0.32, pitchDeg: 10, fovDeg: 95, row: 90, latencyMs: 0,
    noise: 0, enabled: true, occluded: false, showBorders: true,
  },
  imu: { noise: 0, bias: 0, latencyMs: 0 },
  positionTarget: 1,
  bridge: {
    mode: 'educational',
    vehicleProfile: DEFAULT_VEHICLE_PROFILE,
    firmwareMapping: DEFAULT_FIRMWARE_MAPPING,
    disturbances: {
      actuator: DEFAULT_ACTUATOR_DISTURBANCES,
      vehicle: DEFAULT_VEHICLE_DISTURBANCES,
      sensor: DEFAULT_SENSOR_DISTURBANCES,
    },
  },
};

export const cloneConfig = (config: ExperimentConfig): ExperimentConfig => structuredClone(config);

export const PRESETS = [
  { id: 'baseline', name: '稳定循迹', caption: '0.8 m/s · 转向 PD', config: {} },
  { id: 'speed-p', name: '01 / 速度 P', caption: '观察稳态误差', config: { lab: 'speed-step', speed: { kp: 0.7, ki: 0 } } },
  { id: 'speed-pi', name: '02 / 速度 PI', caption: '阶跃与积分补偿', config: { lab: 'speed-step' } },
  { id: 'windup', name: '03 / 积分饱和', caption: '比较抗饱和开关', config: { lab: 'speed-step', speed: { kp: 0.3, ki: 8, antiWindup: false } } },
  { id: 'steer-p', name: '04 / 转向 P', caption: '观察过冲与摆动', config: { steering: { kp: 1.3, kd: 0 } } },
  { id: 'lookahead', name: '05 / 前瞻与速度', caption: 'S 弯 · 观察行 65', config: { track: 's-bend', camera: { row: 65 } } },
  { id: 'delay', name: '06 / 延迟与噪声', caption: '视觉延迟 60 ms', config: { camera: { latencyMs: 60, noise: 8 } } },
  { id: 'position', name: '07 / 位置 → 速度', caption: '独立电机台架', config: { lab: 'motor-position' } },
  { id: 'yaw-inner', name: '08a / 角速度内环', caption: '0 → 0.5 rad/s 阶跃', config: { lab: 'yaw-step', controller: 'yaw-cascade', inner: { kp: 0.8, ki: 1.5, kd: 0.01 } } },
  { id: 'yaw', name: '08b / 视觉 → 角速度', caption: 'IMU 内环', config: { controller: 'yaw-cascade', steering: { kp: 3.8, kd: 0.4 }, inner: { kp: 0.8, ki: 1.5, kd: 0.01 } } },
  { id: 'angle-inner', name: '09a / 舵角内环', caption: '0 → 10° 阶跃', config: { lab: 'angle-step', controller: 'angle-cascade', inner: { kp: 12, ki: 2, kd: 0.1 } } },
  { id: 'angle', name: '09b / 视觉 → 舵角', caption: '转向执行器内环', config: { controller: 'angle-cascade', inner: { kp: 12, ki: 2, kd: 0.1 } } },
] as const;

export function applyPreset(id: string): ExperimentConfig {
  const c = cloneConfig(DEFAULT_CONFIG);
  const p = PRESETS.find(item => item.id === id);
  if (!p) return c;
  const changes = p.config as Partial<ExperimentConfig>;
  for (const key of Object.keys(changes) as (keyof ExperimentConfig)[]) {
    const value = changes[key];
    if (value && typeof value === 'object') Object.assign(c[key] as object, value);
    else (c as unknown as Record<string, unknown>)[key] = value;
  }
  return c;
}

export function parseConfig(value: unknown): ExperimentConfig {
  if (!value || typeof value !== 'object' || (value as ExperimentConfig).version !== 1) throw new Error('需要 version = 1 的实验配置');
  const input = value as Partial<ExperimentConfig>;
  const required = ['track', 'seed', 'formal', 'lab', 'controller', 'targetSpeed', 'speed', 'steering', 'inner', 'position', 'vehicle', 'camera', 'imu', 'positionTarget'];
  if (required.some(key => !(key in input))) throw new Error('缺少基础实验配置');
  const merge = (base: unknown, override: unknown, path = ''): unknown => {
    if (!base || typeof base !== 'object' || Array.isArray(base)) return override === undefined ? base : override;
    if (override === undefined && path.startsWith('bridge')) return structuredClone(base);
    if (!override || typeof override !== 'object' || Array.isArray(override)) throw new Error(`配置对象无效：${path}`);
    const result: Record<string, unknown> = structuredClone(base as Record<string, unknown>);
    for (const key of Object.keys(result)) {
      if (!(key in override) && !path.startsWith('bridge') && key !== 'bridge') throw new Error(`缺少配置：${path}.${key}`);
    }
    for (const [key, value] of Object.entries(override as Record<string, unknown>)) {
      if (!Object.hasOwn(result, key)) throw new Error(`未知配置：${path}.${key}`);
      result[key] = merge(result[key], value, path ? `${path}.${key}` : key);
    }
    return result;
  };
  const c = merge(DEFAULT_CONFIG, input) as ExperimentConfig;
  if (!['straight', 'oval', 's-bend', 'hairpin', 'roundabout', 'intersection'].includes(c.track)
      || !['track', 'speed-step', 'motor-position', 'yaw-step', 'angle-step'].includes(c.lab)
      || !['direct', 'yaw-cascade', 'angle-cascade'].includes(c.controller)
      || !['educational', 'firmware-equivalent'].includes(c.bridge.mode)) throw new Error('赛道或控制模式无效');
  // A full schema is required so malformed imports cannot leak NaN into physics.
  const defaults = DEFAULT_CONFIG as unknown as Record<string, unknown>;
  const validate = (v: Record<string, unknown>, d: Record<string, unknown>): void => {
    for (const key of Object.keys(d)) {
      if (d[key] === null) {
        if (v[key] !== null && (typeof v[key] !== 'number' || !Number.isFinite(v[key]))) {
          throw new Error(`配置无效：${key}`);
        }
      } else if (typeof d[key] === 'object') {
        if (!v[key] || typeof v[key] !== 'object') throw new Error(`缺少配置：${key}`);
        validate(v[key] as Record<string, unknown>, d[key] as Record<string, unknown>);
      } else if (typeof d[key] === 'number') {
        if (typeof v[key] !== 'number' || !Number.isFinite(v[key])) throw new Error(`数值无效：${key}`);
      } else if (typeof v[key] !== typeof d[key]) throw new Error(`类型无效：${key}`);
    }
  };
  validate(c as unknown as Record<string, unknown>, defaults);
  if ((c.lab === 'yaw-step' && c.controller !== 'yaw-cascade') || (c.lab === 'angle-step' && c.controller !== 'angle-cascade')) throw new Error('内环阶跃实验与控制结构不匹配');
  if (c.targetSpeed < 0.1 || c.targetSpeed > 3 || !Number.isInteger(c.seed)
      || c.vehicle.mass < 0.3 || c.vehicle.mass > 5
      || c.vehicle.wheelbase < 0.1 || c.vehicle.wheelbase > 0.6
      || c.vehicle.tread < 0.08 || c.vehicle.tread > 0.4
      || c.vehicle.wheelRadius < 0.015 || c.vehicle.wheelRadius > 0.1
      || c.vehicle.motorTau < 0.005 || c.vehicle.motorTau > 1
      || c.vehicle.servoTau < 0.005 || c.vehicle.servoTau > 1
      || c.vehicle.motorForce < 0.1 || c.vehicle.motorForce > 10
      || c.vehicle.grip < 0.1 || c.vehicle.grip > 5
      || c.vehicle.maxSteerDeg < 1 || c.vehicle.maxSteerDeg > 45
      || c.camera.row < 15 || c.camera.row > 110
      || c.camera.height < 0.08 || c.camera.height > 0.5
      || c.camera.pitchDeg < 10 || c.camera.pitchDeg > 65
      || c.camera.fovDeg < 35 || c.camera.fovDeg > 100
      || c.positionTarget < 0.1 || c.positionTarget > 5) throw new Error('配置数值超出教学模型范围');
  for (const p of [c.speed, c.steering, c.inner, c.position]) {
    if (p.kp < 0 || p.ki < 0 || p.kd < 0 || p.kp > 50 || p.ki > 50 || p.kd > 5
        || p.integralLimit < 0 || p.integralLimit > 10 || p.derivativeTau < 0 || p.derivativeTau > 1) throw new Error('PID 参数超出范围');
  }
  for (const delay of [c.camera.latencyMs, c.imu.latencyMs, c.vehicle.servoDelayMs]) {
    if (delay < 0 || delay > 300) throw new Error('延迟需在 0～300 ms');
  }
  if (c.camera.noise < 0 || c.camera.noise > 40 || c.imu.noise < 0 || c.imu.noise > 1 || Math.abs(c.imu.bias) > 1) throw new Error('传感器噪声超出范围');
  const bridge = c.bridge;
  const profile = bridge.vehicleProfile;
  if (profile.version !== 1 || bridge.firmwareMapping.version !== 1
      || !profile.id.trim() || !profile.label.trim()
      || !['uncalibrated', 'partially-calibrated', 'calibrated'].includes(profile.calibrationStatus)) {
    throw new Error('车辆参数版本或校准状态无效');
  }
  for (const [key, record] of Object.entries(profile.parameters)) {
    if (!['assumption', 'calibration', 'measurement', 'fit', 'literature', 'user'].includes(record.source)
      || !['low', 'medium', 'high'].includes(record.confidence)
      || !['absolute', 'relative'].includes(record.uncertaintyKind)
      || !record.sourceRef.trim() || record.unit !== PARAMETER_UNITS[key]
      || (record.uncertainty !== null && (!Number.isFinite(record.uncertainty) || record.uncertainty < 0))) {
      throw new Error(`车辆参数来源、单位或不确定度无效：${key}`);
    }
  }
  const mapping = bridge.firmwareMapping;
  if (mapping.encoder.countUnit !== `count/${mapping.controlPeriodMs}ms`) throw new Error('编码器计数单位与周期不一致');
  if (bridge.mode === 'firmware-equivalent'
      && (mapping.controlPeriodMs !== 10 || mapping.encoder.countsPerRevolution === null
        || mapping.motor.normalizedMin !== 0 || mapping.motor.normalizedMax !== 1
        || c.lab === 'motor-position')) {
    throw new Error('固件适配运行需要 10 ms 周期、编码器每轮计数和 0～1 电机范围；暂不支持双向电机台架');
  }
  const { negativeAngleDeg, positiveAngleDeg } = mapping.steering;
  if ((negativeAngleDeg !== null && (negativeAngleDeg >= 0 || negativeAngleDeg < -90))
    || (positiveAngleDeg !== null && (positiveAngleDeg <= 0 || positiveAngleDeg > 90))
    || !Number.isInteger(mapping.motor.pwmMin) || !Number.isInteger(mapping.motor.pwmMax)) {
    throw new Error('舵角必须为负/正有符号角度，PWM 端点必须为整数');
  }
  if (bridge.firmwareMapping.controlPeriodMs <= 0 || bridge.firmwareMapping.controlPeriodMs > 100
      || bridge.firmwareMapping.motor.normalizedMin >= bridge.firmwareMapping.motor.normalizedMax
      || bridge.firmwareMapping.motor.pwmMin >= bridge.firmwareMapping.motor.pwmMax
      || bridge.firmwareMapping.steering.commandMin >= bridge.firmwareMapping.steering.neutral
      || bridge.firmwareMapping.steering.neutral >= bridge.firmwareMapping.steering.commandMax
      || (bridge.firmwareMapping.encoder.countsPerRevolution !== null
        && (bridge.firmwareMapping.encoder.countsPerRevolution <= 0 || bridge.firmwareMapping.encoder.countsPerRevolution > 1e7))) {
    throw new Error('固件单位映射范围无效');
  }
  const actuator = bridge.disturbances.actuator;
  const vehicleDisturbance = bridge.disturbances.vehicle;
  const sensor = bridge.disturbances.sensor;
  if (actuator.motor.deadZone < 0 || actuator.motor.deadZone >= 1
      || actuator.motor.leftGain <= 0 || actuator.motor.rightGain <= 0
      || actuator.motor.responseScale <= 0 || actuator.motor.commandDelayMs < 0 || actuator.motor.commandDelayMs > 300
      || actuator.motor.outputNoise < 0 || actuator.motor.outputNoise > 1
      || actuator.steering.deadZoneDeg < 0 || actuator.steering.deadZoneDeg > 45
      || actuator.steering.gain <= 0 || actuator.steering.backlashDeg < 0 || actuator.steering.backlashDeg > 45
      || actuator.steering.commandDelayMs < 0 || actuator.steering.commandDelayMs > 300
      || actuator.steering.outputNoiseDeg < 0 || actuator.steering.outputNoiseDeg > 45
      || vehicleDisturbance.gripScale <= 0 || vehicleDisturbance.gripScale > 2
      || vehicleDisturbance.slipRatio < 0 || vehicleDisturbance.slipRatio > 1
      || vehicleDisturbance.lateralSlipDeg < 0 || vehicleDisturbance.lateralSlipDeg > 30
      || sensor.encoder.dropoutProbability < 0 || sensor.encoder.dropoutProbability > 1
      || sensor.encoder.scaleBias < -1 || sensor.encoder.scaleBias > 1
      || sensor.camera.dropoutProbability < 0 || sensor.camera.dropoutProbability > 1
      || sensor.camera.pixelNoise < 0 || sensor.camera.pixelNoise > 40
      || sensor.imu.dropoutProbability < 0 || sensor.imu.dropoutProbability > 1
      || sensor.imu.noise < 0 || sensor.imu.noise > 1 || Math.abs(sensor.imu.bias) > 1
      || sensor.imu.latencyMs < 0 || sensor.imu.latencyMs > 300) {
    throw new Error('桥接扰动范围无效');
  }
  return cloneConfig(c);
}
