import type { PIDConfig, PIDTerms } from './types';

export const clamp = (x: number, lo: number, hi: number): number => Math.max(lo, Math.min(hi, x));

export class PID {
  integral = 0;
  derivative = 0;
  lastError: number | null = null;
  reset(): void { this.integral = 0; this.derivative = 0; this.lastError = null; }

  update(error: number, dt: number, cfg: PIDConfig, min: number, max: number): PIDTerms {
    if (!Number.isFinite(error) || !(dt > 0)) throw new Error('PID 输入或时间无效');
    const rawDerivative = this.lastError === null ? 0 : (error - this.lastError) / dt;
    this.derivative += dt / (cfg.derivativeTau + dt) * (rawDerivative - this.derivative);
    const nextIntegral = cfg.antiWindup
      ? clamp(this.integral + error * dt, -cfg.integralLimit, cfg.integralLimit)
      : this.integral + error * dt;
    const p = cfg.kp * error, d = cfg.kd * this.derivative;
    const proposed = p + cfg.ki * nextIntegral + d;
    const pushingSaturation = (proposed > max && error > 0) || (proposed < min && error < 0);
    if (!cfg.antiWindup || !pushingSaturation) this.integral = nextIntegral;
    const i = cfg.ki * this.integral;
    const output = clamp(p + i + d, min, max);
    this.lastError = error;
    return { p, i, d, output, saturated: Math.abs(output - (p + i + d)) > 1e-7 };
  }
}

export const emptyTerms = (): PIDTerms => ({ p: 0, i: 0, d: 0, output: 0, saturated: false });

export function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state += 0x6D2B79F5;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
