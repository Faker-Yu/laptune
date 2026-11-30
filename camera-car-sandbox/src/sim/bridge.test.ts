import { beforeAll, describe, expect, it } from 'vitest';
import { cloneConfig, DEFAULT_CONFIG, parseConfig } from './config';
import { applyCalibrationBundle } from './calibration';
import {
  applyMotorDisturbance, applySteeringDisturbance, encoderCountsPerPeriodToSpeed,
  buildExperimentExport, buildSimulationReplay, compareSimulationSensitivity, compareSimulationToObservations,
  firmwareCommandToSteeringAngleDeg, quantizeEncoderMeasurement,
  speedToEncoderCountsPerPeriod,
} from './bridge';
import { initializePhysics, Simulation } from './engine';
import type { SceneView } from './scene';
import type { ExperimentConfig, RunResult, Sample } from './types';

function offlineRun(): RunResult {
  return {
    version: 1, id: 'simulation-1', createdAt: '2026-10-14T00:00:00Z',
    config: cloneConfig(DEFAULT_CONFIG), status: 'completed', reason: 'synthetic fixture',
    metrics: { rmsError: 0.2, maxError: 0.4, saturationPercent: 10 },
    samples: [
      { time: 0.02, speed: 1, yawRate: 0.1 },
      { time: 0.04, speed: 2, yawRate: 0.3 },
    ] as Sample[],
  } as RunResult;
}

describe('Offline replay and comparison interface', () => {
  it('exports one explicit offline experiment package without aliasing samples', () => {
    const exported = buildExperimentExport(offlineRun());
    expect(exported.exportType).toBe('offline-simulation-experiment');
    expect(exported.prediction.executionBoundary).toBe('offline-sandbox-only');
    expect(exported.prediction.modeLabel).toBe('EducationalMode');
    exported.replay.samples[0].speed = 99;
    expect(exported.run.samples[0].speed).toBe(1);
  });

  it('selects a deterministic window without mutating stored results', () => {
    const run = offlineRun();
    const replay = buildSimulationReplay(run, { start: 0.03, end: 0.05 });
    expect(replay.samples.map(s => s.time)).toEqual([0.04]);
    expect(replay.timeRange).toEqual({ start: 0.04, end: 0.04 });
    expect(replay.prediction.realVehicleValidated).toBe(false);
    replay.samples[0].speed = 99;
    expect(run.samples[1].speed).toBe(2);
    expect(buildSimulationReplay(run, { start: 1, end: 2 }).timeRange.start).toBeNull();
    run.samples[1].time = 0.02;
    expect(() => buildSimulationReplay(run)).toThrow(/递增/);
  });

  it('reports coverage and per-field errors only for aligned SI observations', () => {
    const run = offlineRun();
    const observed = {
      runId: 'constructed-1', sourceRef: 'test fixture', sourceType: 'constructed' as const,
      clockDomain: 'experiment_aligned' as const, speedUnit: 'm/s' as const, yawRateUnit: 'rad/s' as const,
      samples: [
        { time: 0.021, speedMps: 0.8, yawRateRadPerSec: null },
        { time: 0.039, speedMps: 1.8, yawRateRadPerSec: 0.1 },
        { time: 1, speedMps: 1, yawRateRadPerSec: 1 },
      ],
    };
    const report = compareSimulationToObservations(run, observed, 0.005);
    expect(report.status).toBe('simulation_only');
    expect(report.matchedCount).toBe(2);
    expect(report.coverage).toBeCloseTo(2 / 3);
    expect(report.speedMps).toMatchObject({ matched: 2, bias: expect.closeTo(0.2), rmse: expect.closeTo(0.2) });
    expect(report.yawRateRadPerSec).toMatchObject({ matched: 1, bias: expect.closeTo(0.2) });
    expect(report.realVehicleValidated).toBe(false);
    expect(compareSimulationToObservations(run, null).speedMps.rmse).toBeNull();
    expect(compareSimulationToObservations(run, { ...observed, sourceType: 'real_log' }).status).toBe('real_vehicle_pending');
    expect(() => compareSimulationToObservations(run, { ...observed, clockDomain: 'mcu' as never })).toThrow(/时间轴/);
    expect(() => compareSimulationToObservations(run, { ...observed, speedUnit: 'count\/10ms' as never })).toThrow(/SI/);
    expect(() => compareSimulationToObservations(run, {
      ...observed, samples: [{ time: 0.02, speedMps: NaN, yawRateRadPerSec: null }],
    })).toThrow(/有限/);
    run.samples[0].speed = Infinity;
    expect(() => compareSimulationToObservations(run, observed)).toThrow(/仿真速度/);
  });

  it('requires comparable simulation context for sensitivity deltas', () => {
    const baseline = offlineRun(), candidate = offlineRun();
    candidate.id = 'candidate';
    candidate.metrics.rmsError = 0.15;
    expect(compareSimulationSensitivity(baseline, candidate, 'rmsError')).toMatchObject({
      status: 'simulation_only', delta: expect.closeTo(-0.05), realVehicleValidated: false,
    });
    candidate.config.vehicle.mass = 1.1;
    expect(() => compareSimulationSensitivity(baseline, candidate, 'rmsError')).toThrow(/相同赛道/);
    candidate.config.vehicle.mass = 1;
    candidate.status = 'cancelled';
    expect(() => compareSimulationSensitivity(baseline, candidate, 'rmsError')).toThrow(/取消/);
  });
});

describe('Bridge import boundaries', () => {
  it('rejects malformed nested objects, missing base fields and unknown properties', () => {
    for (const patch of [{ vehicle: null }, { speed: {} }, { bridge: [] }, { bridge: { typo: 1 } }]) {
      expect(() => parseConfig({ ...cloneConfig(DEFAULT_CONFIG), ...patch })).toThrow();
    }
  });

  it('rejects invalid metadata and nonfinite nullable calibration values', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    c.bridge.vehicleProfile.parameters.mass.uncertainty = -0.1;
    expect(() => parseConfig(c)).toThrow();
    c.bridge.vehicleProfile.parameters.mass.uncertainty = null;
    c.bridge.firmwareMapping.encoder.countsPerRevolution = NaN;
    expect(() => parseConfig(c)).toThrow();
    c.bridge.firmwareMapping.encoder.countsPerRevolution = 360;
    c.bridge.vehicleProfile.parameters.mass.unit = 'g';
    expect(() => parseConfig(c)).toThrow();
  });

  it('rejects a mismatched period label and unsupported engine scheduling', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    c.bridge.firmwareMapping.controlPeriodMs = 20;
    expect(() => parseConfig(c)).toThrow(/周期/);
    c.bridge.firmwareMapping.encoder.countUnit = 'count/20ms';
    expect(parseConfig(c).bridge.mode).toBe('educational');
    c.bridge.mode = 'firmware-equivalent';
    c.bridge.firmwareMapping.encoder.countsPerRevolution = 360;
    expect(() => parseConfig(c)).toThrow(/10 ms/);
  });

  it('imports camera and IMU values atomically without mutating the baseline', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    const entry = { ...c.bridge.vehicleProfile.parameters['camera.height'],
      value: 0.25, source: 'measurement' as const, sourceRef: 'synthetic-test-only' };
    const bundle = { version: 1 as const, id: 'synthetic', parameters: {
      'camera.height': entry,
      'imu.bias': { ...entry, unit: 'rad/s', value: 0.02 },
    } };
    const imported = applyCalibrationBundle(c, bundle);
    expect(imported.camera.height).toBe(0.25);
    expect(imported.imu.bias).toBe(0.02);
    expect(c).toEqual(DEFAULT_CONFIG);
    bundle.parameters['imu.bias'].unit = 'deg/s';
    expect(() => applyCalibrationBundle(c, bundle)).toThrow(/单位/);
    expect(c).toEqual(DEFAULT_CONFIG);
  });

  it('does not invent missing source or uncertainty metadata', () => {
    const entry = { ...DEFAULT_CONFIG.bridge.vehicleProfile.parameters.mass,
      value: 1.1, source: 'measurement' as const, sourceRef: '' };
    expect(() => applyCalibrationBundle(DEFAULT_CONFIG, {
      version: 1, id: 'synthetic', parameters: { mass: entry },
    })).toThrow();
  });
});

describe('Units and disturbance behavior', () => {
  it('round-trips reversed counts at a specified period', () => {
    const mapping = structuredClone(DEFAULT_CONFIG.bridge.firmwareMapping);
    mapping.encoder.countsPerRevolution = 720;
    mapping.encoder.positiveForward = false;
    mapping.controlPeriodMs = 20;
    mapping.encoder.countUnit = 'count/20ms';
    const counts = speedToEncoderCountsPerPeriod(0.8, 0.032, mapping)!;
    expect(counts).toBeLessThan(0);
    expect(encoderCountsPerPeriodToSpeed(counts, 0.032, mapping)).toBeCloseTo(0.8, 12);
    expect(firmwareCommandToSteeringAngleDeg(90, mapping)).toBeNull();
  });

  it('returns a missing measurement on dropout and bounds cumulative quantization error', () => {
    const mapping = structuredClone(DEFAULT_CONFIG.bridge.firmwareMapping);
    mapping.encoder.countsPerRevolution = 360;
    const sensor = structuredClone(DEFAULT_CONFIG.bridge.disturbances.sensor.encoder);
    expect(quantizeEncoderMeasurement(1, 0.032, mapping,
      { ...sensor, dropoutProbability: 1 }, () => 0.5).speedMps).toBeNull();
    let remainder = 0, total = 0;
    for (let i = 0; i < 100; i++) {
      const sample = quantizeEncoderMeasurement(1, 0.032, mapping, sensor, () => 0.5, remainder);
      remainder = sample.remainder;
      total += sample.counts!;
    }
    expect(Math.abs(total - 100 * speedToEncoderCountsPerPeriod(1, 0.032, mapping)!)).toBeLessThanOrEqual(0.5);
  });

  it('preserves zero-disturbance values and does not reverse forward torque under noise', () => {
    const config = structuredClone(DEFAULT_CONFIG.bridge.disturbances.actuator.motor);
    expect(applyMotorDisturbance(0.4, 'left', config, () => 0)).toBeCloseTo(0.4);
    config.deadZone = 0.99;
    expect(applyMotorDisturbance(0.98, 'left', config, () => 0)).toBe(0);
    config.deadZone = 0;
    config.outputNoise = 1;
    expect(applyMotorDisturbance(0.1, 'left', config, () => 0)).toBe(0);
  });

  it('holds the backlash output through a small reversal', () => {
    const config = { ...DEFAULT_CONFIG.bridge.disturbances.actuator.steering, backlashDeg: 4 };
    const rad = Math.PI / 180;
    const first = applySteeringDisturbance(10 * rad, 25 * rad, config, () => 0.5);
    expect(first / rad).toBeCloseTo(8);
    expect(applySteeringDisturbance(9 * rad, 25 * rad, config, () => 0.5, first) / rad).toBeCloseTo(8);
    expect(applySteeringDisturbance(5 * rad, 25 * rad, config, () => 0.5, first) / rad).toBeCloseTo(7);
  });
});

// Actual Rapier and control loops; only rendering is replaced. Not camera/browser QA.
function createSimulation(config: ExperimentConfig): Simulation {
  const view = {
    config, wheels: Array.from({ length: 4 }, () => ({ position: { y: 0 } })),
    setTrack() {}, buildCar() {}, updatePose() {}, updateBench() {}, draw() {}, dispose() {},
    readCamera: () => new Uint8Array(188 * 120 * 4),
  } as unknown as SceneView;
  return new Simulation(view, config);
}

describe('Rapier bridge integration (synthetic)', () => {
  beforeAll(async () => { await initializePhysics(); });

  it('enforces validation when directly constructing the engine', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    c.bridge.mode = 'firmware-equivalent';
    expect(() => createSimulation(c)).toThrow(/编码器/);
  });

  it('delays actual motor output and clears pending commands on reset', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    c.lab = 'speed-step';
    c.bridge.disturbances.actuator.motor.commandDelayMs = 100;
    const sim = createSimulation(c);
    try {
      for (let i = 0; i < 20; i++) sim.step();
      expect(sim.samples.every(s => s.motor === 0)).toBe(true);
      for (let i = 0; i < 8; i++) sim.step();
      expect(sim.samples.at(-1)!.motor).toBeGreaterThan(0);
      sim.reset(c);
      for (let i = 0; i < 20; i++) sim.step();
      expect(sim.samples.every(s => s.motor === 0)).toBe(true);
      const result = sim.finish(false, 'synthetic cancellation', true);
      expect(result.prediction?.realVehicleValidated).toBe(false);
      expect(result.status).toBe('cancelled');
    } finally { sim.dispose(); }
  });

  it('applies PWM quantization only in firmware-equivalent mode', () => {
    const c = cloneConfig(DEFAULT_CONFIG);
    c.lab = 'speed-step';
    c.speed = { ...c.speed, kp: 0.25, ki: 0, kd: 0 };
    c.bridge.firmwareMapping.motor.pwmMax = 2;
    c.bridge.firmwareMapping.encoder.countsPerRevolution = 360;
    const edu = createSimulation(c);
    c.bridge.mode = 'firmware-equivalent';
    const firmware = createSimulation(c);
    try {
      for (let i = 0; i < 20; i++) { edu.step(); firmware.step(); }
      expect(edu.samples.at(-1)!.motor).toBeGreaterThan(0.01);
      expect(firmware.samples.every(s => s.motor === 0)).toBe(true);
      const changed = cloneConfig(c);
      changed.bridge.disturbances.actuator.motor.commandDelayMs = 20;
      expect(() => firmware.updateConfig(changed)).toThrow(/复位/);
    } finally { edu.dispose(); firmware.dispose(); }
  });
});
