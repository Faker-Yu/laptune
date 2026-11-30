import { describe, expect, it } from 'vitest';
import { DEFAULT_CONFIG, cloneConfig, parseConfig } from './config';
import {
  DEFAULT_FIRMWARE_MAPPING,
  createPredictionDeclaration,
  DEFAULT_VEHICLE_DISTURBANCES,
  firmwareCommandToSteeringAngleDeg,
  firmwareCommandToNormalizedSteering,
  normalizedMotorToPwm,
  normalizedSteeringToFirmwareCommand,
  quantizeEncoderMeasurement,
  steeringAngleDegToFirmwareCommand,
  speedToEncoderCountsPerPeriod,
} from './bridge';
import { applyCalibrationBundle } from './calibration';
import { PID, seededRandom } from './pid';
import { extractLines, IMAGE_HEIGHT, IMAGE_WIDTH, otsu } from './vision';
import { compareCandidates, compareTrack } from './search';
import { Track, TRACK_NAMES } from './tracks';
import type { Candidate, RunResult } from './types';

describe('PID', () => {
  it('integrates in seconds independently of sample count', () => {
    const config = { ...DEFAULT_CONFIG.speed, kp: 0, ki: 1, antiWindup: false };
    const a = new PID(), b = new PID();
    for (let i = 0; i < 100; i++) a.update(0.5, 0.01, config, -10, 10);
    for (let i = 0; i < 50; i++) b.update(0.5, 0.02, config, -10, 10);
    expect(a.integral).toBeCloseTo(0.5, 8); expect(b.integral).toBeCloseTo(a.integral, 8);
  });
  it('does not wind up against saturation and releases immediately', () => {
    const config = { ...DEFAULT_CONFIG.speed, kp: 1, ki: 3 };
    const p = new PID();
    for (let i = 0; i < 500; i++) p.update(5, 0.01, config, 0, 1);
    expect(p.integral).toBe(0);
    expect(p.update(-1, 0.01, config, 0, 1).output).toBe(0);
  });
  it('has no derivative kick at initialization, filters changes', () => {
    const p = new PID();
    expect(p.update(1, 0.01, DEFAULT_CONFIG.steering, -10, 10).d).toBe(0);
    const terms = p.update(2, 0.01, DEFAULT_CONFIG.steering, -10, 10);
    expect(terms.d).toBeGreaterThan(0); expect(terms.d).toBeLessThan(10);
    expect(() => p.update(0, 0, DEFAULT_CONFIG.speed, 0, 1)).toThrow();
  });
});
describe('Image-only vision', () => {
  const frame = () => {
    const a = new Uint8Array(IMAGE_WIDTH * IMAGE_HEIGHT).fill(70);
    for (let y = 0; y < IMAGE_HEIGHT; y++) {
      for (let x = 39; x <= 151; x++) a[y * IMAGE_WIDTH + x] = x < 42 || x > 148 ? 0 : 240;
    }
    return a;
  };
  it('detects boundaries and a shifted white corridor', () => {
    const v = extractLines(frame(), 90);
    expect(v.valid).toBe(true); expect(v.left[90]).toBe(41); expect(v.right[90]).toBe(149);
    expect(v.error).toBeCloseTo(1 / 94);
  });
  it('uses the right image border when only the left boundary is visible', () => {
    const gray = frame();
    for (let y = 0; y < IMAGE_HEIGHT; y++) {
      for (let x = 149; x < IMAGE_WIDTH; x++) gray[y * IMAGE_WIDTH + x] = 240;
    }
    const v = extractLines(gray, 90);
    expect(v.valid).toBe(true);
    expect(v.left[90]).toBe(41); expect(v.right[90]).toBe(187);
    expect(v.mid[90]).toBe(114); expect(v.error).toBeCloseTo(20 / 94);
    expect(v.confidence).toBe(1);
  });
  it('uses the left image border when only the right boundary is visible', () => {
    const gray = frame();
    for (let y = 0; y < IMAGE_HEIGHT; y++) {
      for (let x = 0; x <= 41; x++) gray[y * IMAGE_WIDTH + x] = 240;
    }
    const v = extractLines(gray, 90);
    expect(v.valid).toBe(true);
    expect(v.left[90]).toBe(0); expect(v.right[90]).toBe(149);
    expect(v.mid[90]).toBe(74.5); expect(v.error).toBeCloseTo(-19.5 / 94);
    expect(v.confidence).toBe(1);
  });
  it('fails on occlusion, uniform brightness and absent boundaries', () => {
    expect(extractLines(new Uint8Array(188 * 120), 90).valid).toBe(false);
    expect(extractLines(new Uint8Array(188 * 120).fill(240), 90).valid).toBe(false);
    expect(otsu(frame())).toBeGreaterThanOrEqual(0);
    const noPaint = frame();
    for (let i = 0; i < noPaint.length; i++) if (noPaint[i] === 0) noPaint[i] = 70;
    expect(extractLines(noPaint, 90).valid).toBe(false);
  });
  it('falls back to a nearby visible row when the selected row is all road', () => {
    const gray = frame();
    for (let x = 0; x < IMAGE_WIDTH; x++) gray[90 * IMAGE_WIDTH + x] = 240;
    const v = extractLines(gray, 90);
    expect(v.valid).toBe(true);
    expect(v.error).toBeCloseTo(1 / 94);
  });
});
describe('Reproducibility and configuration', () => {
  it('reproduces the random stream', () => {
    const a = seededRandom(42), b = seededRandom(42);
    expect(Array.from({ length: 20 }, a)).toEqual(Array.from({ length: 20 }, b));
  });
  it('rejects incomplete or unsafe imported physics parameters', () => {
    expect(parseConfig(DEFAULT_CONFIG)).toEqual(DEFAULT_CONFIG);
    expect(() => parseConfig({ version: 1 })).toThrow();
    const c = cloneConfig(DEFAULT_CONFIG); c.vehicle.mass = -1;
    expect(() => parseConfig(c)).toThrow();
    c.vehicle.mass = 1; c.camera.noise = NaN;
    expect(() => parseConfig(c)).toThrow();
  });
  it('backfills bridge defaults for version 1 legacy configurations', () => {
    const legacy = cloneConfig(DEFAULT_CONFIG) as unknown as Record<string, unknown>;
    delete legacy.bridge;
    const parsed = parseConfig(legacy);
    expect(parsed.bridge.mode).toBe('educational');
    expect(parsed.bridge.vehicleProfile.calibrationStatus).toBe('uncalibrated');
  });
  it('ranks failed runs below completion even with tiny error', () => {
    const make = (status: string, rmsError: number) => ({ status, metrics: { rmsError, completion: 0.5, steerVariation: 0, elapsed: 10 } } as RunResult);
    expect(compareTrack(make('completed', 0.1), make('failed', 0))).toBeLessThan(0);
  });
  it('shows fully validated candidates ahead of unvalidated training winners', () => {
    const r = { status: 'completed', metrics: { rmsError: 0.1, completion: 1, steerVariation: 1, elapsed: 10 } } as RunResult;
    const validated = { result: r, validation: Array.from({ length: 15 }, () => r) } as Candidate;
    const unvalidated = { result: { ...r, metrics: { ...r.metrics, rmsError: 0 } } } as Candidate;
    expect(compareCandidates(validated, unvalidated)).toBeLessThan(0);
  });
});

describe('Complex teaching tracks', () => {
  it('creates named roundabout and intersection routes with valid geometry', () => {
    const roundabout = new Track('roundabout');
    const intersection = new Track('intersection');
    expect(TRACK_NAMES.roundabout).toContain('环岛');
    expect(TRACK_NAMES.intersection).toContain('十字');
    expect(roundabout.points.length).toBeGreaterThan(400);
    expect(roundabout.length).toBeGreaterThan(20);
    expect(roundabout.closed).toBe(false);
    expect(roundabout.milestones.loopStart).toBeDefined();
    expect(roundabout.milestones.loopEnd).toBeDefined();
    expect(intersection.points[0].z).toBeLessThan(intersection.points.at(-1)!.z);
    expect(intersection.auxiliaryPaths).toHaveLength(1);
    expect(intersection.length).toBeGreaterThan(10);
  });

  it('exposes ordered roundabout stages and only finishes after the loop', () => {
    const track = new Track('roundabout');
    const loopStart = track.distances[track.milestones.loopStart!];
    const loopEnd = track.distances[track.milestones.loopEnd!];
    expect(track.stageAt(0)).toBe('approach');
    expect(track.stageAt(loopStart + 0.01)).toBe('roundabout');
    expect(track.stageAt(loopEnd + 0.01)).toBe('exit');
    expect(track.stageAt(track.length)).toBe('finished');
  });

  it('keeps the visual corridor continuous when multiple dark pairs exist', () => {
    const gray = new Uint8Array(IMAGE_WIDTH * IMAGE_HEIGHT).fill(70);
    for (let y = 12; y < IMAGE_HEIGHT; y++) {
      for (const [start, end] of [[20, 22], [60, 62], [125, 127], [165, 167]]) {
        for (let x = start; x <= end; x++) gray[y * IMAGE_WIDTH + x] = 0;
      }
      for (let x = 63; x < 125; x++) gray[y * IMAGE_WIDTH + x] = 240;
    }
    const v = extractLines(gray, 90, 92);
    expect(v.valid).toBe(true);
    expect(v.left[90]).toBe(62);
    expect(v.right[90]).toBe(125);
    expect(v.mid[90]).toBe(93.5);
  });
});

describe('Simulation and firmware bridge', () => {
  it('round-trips normalized motor and steering commands', () => {
    expect(normalizedMotorToPwm(0.5, DEFAULT_FIRMWARE_MAPPING)).toBe(5000);
    const command = normalizedSteeringToFirmwareCommand(0.25, DEFAULT_FIRMWARE_MAPPING);
    expect(command).toBe(112.5);
    expect(firmwareCommandToNormalizedSteering(command, DEFAULT_FIRMWARE_MAPPING)).toBeCloseTo(0.25);
  });

  it('requires calibration data before encoder unit conversion', () => {
    expect(speedToEncoderCountsPerPeriod(1, 0.032, DEFAULT_FIRMWARE_MAPPING)).toBeNull();
    const mapping = structuredClone(DEFAULT_FIRMWARE_MAPPING);
    mapping.encoder.countsPerRevolution = 360;
    const counts = speedToEncoderCountsPerPeriod(1, 0.032, mapping);
    expect(counts).toBeCloseTo(17.9, 1);
    const measurement = quantizeEncoderMeasurement(1, 0.032, mapping, {
      quantization: true,
      dropoutProbability: 0,
      scaleBias: 0,
    }, () => 0.5);
    expect(measurement.counts).toBe(18);
    expect(measurement.speedMps).toBeGreaterThan(0);
  });

  it('accepts calibrated nullable unit fields and applies a calibration bundle', () => {
    const profile = structuredClone(DEFAULT_CONFIG.bridge.vehicleProfile);
    profile.calibrationStatus = 'partially-calibrated';
    profile.parameters.wheelRadius.uncertainty = 0.0005;
    const mapping = structuredClone(DEFAULT_FIRMWARE_MAPPING);
    mapping.encoder.countsPerRevolution = 360;
    mapping.steering.negativeAngleDeg = -25;
    mapping.steering.positiveAngleDeg = 23;
    const calibrated = applyCalibrationBundle(DEFAULT_CONFIG, {
      version: 1,
      id: 'test-calibration-v1',
      parameters: {
        wheelRadius: { ...profile.parameters.wheelRadius, source: 'measurement', value: 0.0315 },
        motorTau: { ...profile.parameters.motorTau, source: 'fit', value: 0.12 },
      },
      firmwareMapping: mapping,
    });
    expect(parseConfig(calibrated).vehicle.wheelRadius).toBeCloseTo(0.0315);
    expect(firmwareCommandToSteeringAngleDeg(180, mapping)).toBeCloseTo(23);
    expect(steeringAngleDegToFirmwareCommand(-25, mapping)).toBeCloseTo(0);
    expect(calibrated.bridge.vehicleProfile.calibrationStatus).toBe('partially-calibrated');
  });

  it('keeps firmware-equivalent mode fail-closed until encoder calibration exists', () => {
    const config = cloneConfig(DEFAULT_CONFIG);
    config.bridge.mode = 'firmware-equivalent';
    expect(() => parseConfig(config)).toThrow(/编码器每轮计数/);
    config.bridge.firmwareMapping.encoder.countsPerRevolution = 360;
    const parsed = parseConfig(config);
    const prediction = createPredictionDeclaration(parsed.bridge.mode, parsed.bridge.vehicleProfile);
    expect(parsed.bridge.mode).toBe('firmware-equivalent');
    expect(prediction.realVehicleValidated).toBe(false);
    expect(prediction.statement).toContain('不能作为实车验证结论');
    expect(prediction.modeLabel).toBe('FirmwareEquivalentMode');
    expect(prediction.executionBoundary).toBe('offline-sandbox-only');
  });

  it('exposes explicit educational vehicle disturbance defaults', () => {
    expect(DEFAULT_CONFIG.bridge.disturbances.vehicle).toEqual(DEFAULT_VEHICLE_DISTURBANCES);
    const c = cloneConfig(DEFAULT_CONFIG);
    c.bridge.disturbances.vehicle.slipRatio = 0.25;
    c.bridge.disturbances.vehicle.gripScale = 0.7;
    expect(parseConfig(c).bridge.disturbances.vehicle).toMatchObject({ slipRatio: 0.25, gripScale: 0.7 });
    c.bridge.disturbances.vehicle.slipRatio = 1.1;
    expect(() => parseConfig(c)).toThrow(/桥接扰动/);
  });
});
