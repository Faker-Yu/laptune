import { PARAMETER_UNITS } from './bridge';
import { parseConfig } from './config';
import type { CalibrationBundle, ExperimentConfig } from './types';

// Import measured values atomically. This does not fit a model or certify a vehicle.
export function applyCalibrationBundle(config: ExperimentConfig, bundle: CalibrationBundle): ExperimentConfig {
  if (!bundle || bundle.version !== 1 || typeof bundle.id !== 'string' || !bundle.id.trim()
    || !bundle.parameters || typeof bundle.parameters !== 'object' || Array.isArray(bundle.parameters)
    || !Object.keys(bundle.parameters).length) throw new Error('校准包需要版本、ID 和参数');
  const next = parseConfig(config);
  for (const [key, entry] of Object.entries(bundle.parameters)) {
    if (!Object.hasOwn(PARAMETER_UNITS, key) || !entry || entry.unit !== PARAMETER_UNITS[key]
      || typeof entry.value !== 'number' || !Number.isFinite(entry.value)
      || !['calibration', 'measurement', 'fit'].includes(entry.source)
      || typeof entry.sourceRef !== 'string' || !entry.sourceRef.trim()
      || !['low', 'medium', 'high'].includes(entry.confidence)
      || !['absolute', 'relative'].includes(entry.uncertaintyKind)
      || (entry.uncertainty !== null && (typeof entry.uncertainty !== 'number'
        || !Number.isFinite(entry.uncertainty) || entry.uncertainty < 0))) {
      throw new Error(`校准参数、单位或来源无效：${key}`);
    }
    const { value, ...record } = entry;
    const [group, field] = key.includes('.') ? key.split('.') : ['vehicle', key];
    (next[group as 'vehicle' | 'camera' | 'imu'] as unknown as Record<string, unknown>)[field] = value;
    next.bridge.vehicleProfile.parameters[key] = structuredClone(record);
  }
  next.bridge.vehicleProfile.id = bundle.id;
  next.bridge.vehicleProfile.calibrationStatus = 'partially-calibrated';
  if (bundle.firmwareMapping) next.bridge.firmwareMapping = structuredClone(bundle.firmwareMapping);
  return parseConfig(next);
}
