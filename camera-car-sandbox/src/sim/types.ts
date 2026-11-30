export type TrackId = 'straight' | 'oval' | 's-bend' | 'hairpin' | 'roundabout' | 'intersection';
export type ControllerMode = 'direct' | 'yaw-cascade' | 'angle-cascade';
export type LabMode = 'track' | 'speed-step' | 'motor-position' | 'yaw-step' | 'angle-step';
export type Status = 'ready' | 'running' | 'paused' | 'completed' | 'failed';
export type SimulationMode = 'educational' | 'firmware-equivalent';
export type ParameterSource = 'assumption' | 'calibration' | 'measurement' | 'fit' | 'literature' | 'user';
export type CalibrationStatus = 'uncalibrated' | 'partially-calibrated' | 'calibrated';

export interface PIDConfig {
  kp: number;
  ki: number;
  kd: number;
  integralLimit: number;
  derivativeTau: number;
  antiWindup: boolean;
}

export interface ParameterRecord {
  source: ParameterSource;
  sourceRef: string;
  confidence: 'low' | 'medium' | 'high';
  uncertainty: number | null;
  uncertaintyKind: 'absolute' | 'relative';
  unit: string;
}

export interface VehicleProfile {
  version: 1;
  id: string;
  label: string;
  calibrationStatus: CalibrationStatus;
  parameters: Record<string, ParameterRecord>;
}

export interface CalibrationBundle {
  version: 1;
  id: string;
  parameters: Record<string, ParameterRecord & { value: number }>;
  firmwareMapping?: FirmwareUnitMapping;
}

export interface FirmwareUnitMapping {
  version: 1;
  controlPeriodMs: number;
  encoder: {
    countsPerRevolution: number | null;
    countUnit: string;
    positiveForward: boolean;
  };
  motor: {
    normalizedMin: number;
    normalizedMax: number;
    pwmMin: number;
    pwmMax: number;
    pwmUnit: string;
  };
  steering: {
    commandUnit: string;
    commandMin: number;
    neutral: number;
    commandMax: number;
    negativeAngleDeg: number | null;
    positiveAngleDeg: number | null;
  };
}

export interface ActuatorDisturbanceConfig {
  motor: {
    deadZone: number;
    leftGain: number;
    rightGain: number;
    responseScale: number;
    commandDelayMs: number;
    outputNoise: number;
  };
  steering: {
    deadZoneDeg: number;
    gain: number;
    backlashDeg: number;
    commandDelayMs: number;
    outputNoiseDeg: number;
  };
}

export interface VehicleDisturbanceConfig {
  gripScale: number;
  slipRatio: number;
  lateralSlipDeg: number;
}

export interface SensorDisturbanceConfig {
  encoder: {
    quantization: boolean;
    dropoutProbability: number;
    scaleBias: number;
  };
  camera: {
    dropoutProbability: number;
    pixelNoise: number;
  };
  imu: {
    dropoutProbability: number;
    bias: number;
    noise: number;
    latencyMs: number;
  };
}

export interface SimulationPredictionDeclaration {
  version: 1;
  mode: SimulationMode;
  modeLabel: 'EducationalMode' | 'FirmwareEquivalentMode';
  executionBoundary: 'offline-sandbox-only';
  status: 'educational-assumption' | 'calibrated-structure-pending-holdout';
  statement: string;
  allowedUses: string[];
  prohibitedClaims: string[];
  limitations: string[];
  realVehicleValidated: false;
}

export interface ExperimentExport {
  version: 1;
  exportType: 'offline-simulation-experiment';
  sourceType: 'simulation';
  clockDomain: 'simulation';
  prediction: SimulationPredictionDeclaration;
  run: RunResult;
  replay: {
    sampleCount: number;
    timeRange: { start: number | null; end: number | null };
    samples: Sample[];
  };
}

export interface SimulationBridgeConfig {
  mode: SimulationMode;
  vehicleProfile: VehicleProfile;
  firmwareMapping: FirmwareUnitMapping;
  disturbances: {
    actuator: ActuatorDisturbanceConfig;
    vehicle: VehicleDisturbanceConfig;
    sensor: SensorDisturbanceConfig;
  };
}

export interface EncoderMeasurement {
  speedMps: number | null;
  counts: number | null;
  remainder: number;
  dropped: boolean;
}

export interface ExperimentConfig {
  version: 1;
  track: TrackId;
  seed: number;
  formal: boolean;
  lab: LabMode;
  controller: ControllerMode;
  targetSpeed: number;
  speed: PIDConfig;
  steering: PIDConfig;
  inner: PIDConfig;
  position: PIDConfig;
  vehicle: {
    mass: number;
    wheelbase: number;
    tread: number;
    wheelRadius: number;
    motorTau: number;
    motorForce: number;
    servoTau: number;
    servoDelayMs: number;
    maxSteerDeg: number;
    grip: number;
  };
  camera: {
    height: number;
    pitchDeg: number;
    fovDeg: number;
    row: number;
    latencyMs: number;
    noise: number;
    enabled: boolean;
    occluded: boolean;
    showBorders: boolean;
  };
  imu: { noise: number; bias: number; latencyMs: number };
  positionTarget: number;
  bridge: SimulationBridgeConfig;
}

export interface PIDTerms {
  p: number;
  i: number;
  d: number;
  output: number;
  saturated: boolean;
}

export interface SensorFrame {
  version: 1;
  time: number;
  speedLeft: number;
  speedRight: number;
  yawRate: number;
  steeringAngle: number;
  visualError: number;
  lineValid: boolean;
  confidence: number;
  threshold: number;
}

export interface ControlOutput {
  version: 1;
  time: number;
  left: PIDTerms;
  right: PIDTerms;
  outer: PIDTerms;
  inner: PIDTerms;
  steering: number;
  targetYawRate: number;
  targetAngle: number;
}

export interface Sample {
  time: number;
  speed: number;
  speedLeft: number;
  speedRight: number;
  targetSpeed: number;
  targetSpeedLeft: number;
  targetSpeedRight: number;
  visualError: number;
  lateralError: number;
  steeringDeg: number;
  targetSteeringDeg: number;
  yawRate: number;
  targetYawRate: number;
  motor: number;
  speedP: number;
  speedI: number;
  speedD: number;
  steerP: number;
  steerI: number;
  steerD: number;
  innerP: number;
  innerI: number;
  innerD: number;
  innerError: number;
  outerError: number;
  position: number;
  targetPosition: number;
  lineValid: boolean;
  saturated: boolean;
}

export interface RunResult {
  version: 1;
  id: string;
  createdAt: string;
  config: ExperimentConfig;
  status: 'completed' | 'failed' | 'cancelled';
  reason: string;
  prediction?: SimulationPredictionDeclaration;
  metrics: {
    elapsed: number;
    completion: number;
    rmsError: number;
    maxError: number;
    lostSeconds: number;
    steerVariation: number;
    saturationPercent: number;
    overshootPercent: number;
    steadyErrorPercent: number;
    settlingTime: number | null;
    positionError: number | null;
    positionOvershootPercent: number | null;
    innerOvershootPercent: number | null;
    innerSettlingTime: number | null;
  };
  samples: Sample[];
}

export interface Candidate {
  id: string;
  phase: 'speed' | 'steering' | 'validation';
  config: ExperimentConfig;
  result: RunResult;
  validation?: RunResult[];
}

export interface SearchState {
  active: boolean;
  phase: string;
  done: number;
  total: number;
  candidates: Candidate[];
  currentBest: Candidate | null;
  cancelled: boolean;
}
