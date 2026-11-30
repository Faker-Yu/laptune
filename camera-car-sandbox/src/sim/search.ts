import { cloneConfig } from './config';
import { seededRandom, clamp } from './pid';
import type { Simulation } from './engine';
import type { Candidate, ExperimentConfig, RunResult, SearchState } from './types';

export const yieldToBrowser = (): Promise<void> => new Promise(resolve => setTimeout(resolve, 0));
const SEARCH_TRACKS = ['oval', 's-bend', 'hairpin'] as const;

export async function runExperiment(sim: Simulation, config: ExperimentConfig, cancelled: () => boolean = () => false, repaint = false): Promise<RunResult> {
  sim.reset(config); sim.start();
  while (sim.status === 'running') {
    if (cancelled()) return sim.finish(false, '用户取消', true);
    const start = performance.now();
    while (sim.status === 'running' && performance.now() - start < 12) sim.step();
    if (repaint) sim.view.draw();
    await yieldToBrowser();
  }
  return sim.result!;
}

export function compareSpeed(a: RunResult, b: RunResult): number {
  if (a.status !== b.status) return a.status === 'completed' ? -1 : 1;
  const penalty = (r: RunResult) => r.metrics.steadyErrorPercent + r.metrics.overshootPercent * 0.8 + (r.metrics.settlingTime ?? 8) * 4;
  return penalty(a) - penalty(b);
}

export function compareTrack(a: RunResult, b: RunResult): number {
  if (a.status !== b.status) return a.status === 'completed' ? -1 : 1;
  if (a.status !== 'completed' && Math.abs(a.metrics.completion - b.metrics.completion) > 0.01) return b.metrics.completion - a.metrics.completion;
  return a.metrics.rmsError - b.metrics.rmsError || a.metrics.steerVariation - b.metrics.steerVariation || a.metrics.elapsed - b.metrics.elapsed;
}

export function compareCandidates(a: Candidate, b: Candidate): number {
  const fullyValidated = (c: Candidate) => c.validation?.length === 15 && c.validation.every(r => r.status !== 'cancelled');
  if (fullyValidated(a) !== fullyValidated(b)) return fullyValidated(a) ? -1 : 1;
  if (fullyValidated(a) && fullyValidated(b)) {
    const summary = (c: Candidate) => {
      const runs = c.validation!;
      const n = runs.length;
      return [runs.filter(r => r.status === 'completed').length / n,
        runs.reduce((s, r) => s + r.metrics.rmsError, 0) / n,
        runs.reduce((s, r) => s + r.metrics.steerVariation, 0) / n,
        runs.reduce((s, r) => s + r.metrics.elapsed, 0) / n];
    };
    const aa = summary(a), bb = summary(b);
    return bb[0] - aa[0] || aa[1] - bb[1] || aa[2] - bb[2] || aa[3] - bb[3];
  }
  return compareTrack(a.result, b.result);
}

export async function searchParameters(
  sim: Simulation,
  original: ExperimentConfig,
  onChange: (state: SearchState) => void,
  cancelled: () => boolean,
): Promise<SearchState> {
  const rng = seededRandom(original.seed);
  const state: SearchState = { active: true, phase: '速度 PI', done: 0, total: 101, candidates: [], currentBest: null, cancelled: false };
  const emit = () => onChange({ ...state, candidates: state.candidates.slice() });
  const base = cloneConfig(original);
  // Search only the first-stage independent loops; cascade gains use their own experiments.
  base.controller = 'direct'; base.formal = true;
  let speedBest: Candidate | null = null;
  let steerBest: Candidate | null = null;
  emit();
  try {
    for (let i = 0; i < 24 && !cancelled(); i++) {
      const c = cloneConfig(base); c.lab = 'speed-step';
      c.speed.kd = 0;
      if (i > 0) {
        if (i < 16 || !speedBest) {
          c.speed.kp = 0.2 + rng() * 2.3; c.speed.ki = 0.4 + rng() * 6;
        } else {
          c.speed.kp = clamp(speedBest.config.speed.kp * (0.7 + rng() * 0.6), 0.05, 4);
          c.speed.ki = clamp(speedBest.config.speed.ki * (0.7 + rng() * 0.6), 0.05, 10);
        }
        c.speed.kd = 0;
      }
      const result = await runExperiment(sim, c, cancelled);
      const candidate: Candidate = { id: result.id, phase: 'speed', config: c, result };
      state.candidates.push(candidate); state.done++;
      if (result.status !== 'cancelled' && (!speedBest || compareSpeed(result, speedBest.result) < 0)) speedBest = candidate;
      state.currentBest = speedBest; emit();
    }
    if (speedBest) base.speed = { ...speedBest.config.speed };
    state.phase = '转向 PD'; emit();
    for (let i = 0; i < 32 && !cancelled(); i++) {
      const c = cloneConfig(base);
      c.lab = 'track';
      c.track = SEARCH_TRACKS.includes(original.track as typeof SEARCH_TRACKS[number]) ? original.track : 'oval';
      c.steering.ki = 0;
      if (i > 0) {
        if (i < 22 || !steerBest) {
          c.steering.kp = 0.25 + rng() * 1.8; c.steering.kd = rng() * 0.28;
        } else {
          c.steering.kp = clamp(steerBest.config.steering.kp * (0.7 + rng() * 0.6), 0.1, 3);
          c.steering.kd = clamp(steerBest.config.steering.kd * (0.7 + rng() * 0.6) + 0.005 * rng(), 0, 0.4);
        }
        c.steering.ki = 0;
      }
      const result = await runExperiment(sim, c, cancelled);
      const candidate: Candidate = { id: result.id, phase: 'steering', config: c, result };
      state.candidates.push(candidate); state.done++;
      if (result.status !== 'cancelled' && (!steerBest || compareTrack(result, steerBest.result) < 0)) steerBest = candidate;
      state.currentBest = steerBest; emit();
    }
    state.phase = '独立赛道复测'; emit();
    const top = state.candidates.filter(c => c.phase === 'steering' && c.result.status !== 'cancelled').sort((a, b) => compareTrack(a.result, b.result)).slice(0, 3);
    for (const candidate of top) {
      candidate.validation = [];
      for (const track of SEARCH_TRACKS) for (const seed of [101, 202, 303, 404, 505]) {
        if (cancelled()) break;
        const c = cloneConfig(candidate.config); c.track = track; c.seed = seed;
        sim.reset(c); sim.scheduleDisturbances(seed); sim.start();
        while (sim.status === 'running') {
          if (cancelled()) { sim.finish(false, '用户取消', true); break; }
          const start = performance.now();
          while (sim.status === 'running' && performance.now() - start < 12) sim.step();
          await yieldToBrowser();
        }
        candidate.validation.push(sim.result!); state.done++; emit();
      }
      if (cancelled()) break;
    }
    const fullyValidated = top.filter(c => c.validation?.length === 15 && c.validation.every(r => r.status !== 'cancelled'));
    state.currentBest = fullyValidated.sort(compareCandidates)[0] ?? steerBest;
  } finally {
    state.cancelled = cancelled(); state.active = false;
    state.phase = state.cancelled ? '已取消 · 原参数已恢复' : '搜索完成 · 原参数已恢复';
    sim.reset(original); emit();
  }
  return state;
}
