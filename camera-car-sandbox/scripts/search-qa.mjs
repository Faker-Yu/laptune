import { chromium } from 'playwright';
import { writeFile } from 'node:fs/promises';

const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
page.on('console', m => { if (m.text().startsWith('SEARCH')) console.log(m.text()); });
await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5173');
await page.waitForFunction(() => window.__sandbox);
await page.getByLabel('Kp数值', { exact: true }).nth(1).fill('0.02');
await page.getByLabel('Kd数值', { exact: true }).nth(1).fill('0');
await page.getByRole('button', { name: '调优', exact: true }).click();
const result = await page.evaluate(async () => {
  const lab = window.__sandbox;
  const original = structuredClone(lab.sim.config);
  const summarizeRun = r => ({ status: r.status, reason: r.reason, config: r.config, metrics: r.metrics });
  let previous = '';
  const timer = setInterval(() => {
    const text = document.querySelector('.search-progress')?.textContent ?? '';
    if (text !== previous) { console.log(`SEARCH ${text}`); previous = text; }
  }, 3000);
  const started = performance.now();
  let state;
  try { state = await lab.search(original); }
  finally { clearInterval(timer); }
  const restored = JSON.stringify(lab.sim.config) === JSON.stringify(original);
  const baseline = [];
  for (const track of ['oval', 's-bend', 'hairpin']) for (const seed of [101, 202, 303, 404, 505]) {
    const c = structuredClone(original); c.track = track; c.seed = seed;
    lab.sim.reset(c); lab.sim.scheduleDisturbances(seed);
    while (!lab.sim.result) {
      for (let i = 0; i < 60 && !lab.sim.result; i++) lab.sim.step();
      await new Promise(resolve => setTimeout(resolve, 0));
    }
    baseline.push(summarizeRun(lab.sim.result));
  }
  lab.sim.reset(original);
  return {
    seconds: (performance.now() - started) / 1000, original, restored,
    done: state.done, total: state.total,
    counts: {
      speed: state.candidates.filter(c => c.phase === 'speed').length,
      steering: state.candidates.filter(c => c.phase === 'steering').length,
      failed: state.candidates.filter(c => c.result.status === 'failed').length,
      validation: state.candidates.reduce((n, c) => n + (c.validation?.length ?? 0), 0),
    },
    best: state.currentBest ? {
      config: state.currentBest.config,
      validation: state.currentBest.validation?.map(summarizeRun),
    } : null,
    candidates: state.candidates.map(c => ({
      phase: c.phase, config: c.config, result: summarizeRun(c.result),
      validation: c.validation?.map(summarizeRun),
    })),
    baseline,
  };
});
console.log('FULL SEARCH', JSON.stringify({ seconds: result.seconds, counts: result.counts, restored: result.restored }));
await page.screenshot({ path: 'qa-artifacts/search-complete.png', fullPage: true });
const baselineCompleted = result.baseline.filter(r => r.status === 'completed').length;
const candidateCompleted = result.best?.validation?.filter(r => r.status === 'completed').length ?? 0;
const checks = [
  { name: 'all-trials-preserved', pass: result.counts.speed === 24 && result.counts.steering === 32 && result.counts.validation === 45 && result.done === 101 },
  { name: 'failed-trials-preserved', pass: result.counts.failed > 0 },
  { name: 'original-config-restored', pass: result.restored },
  { name: 'independent-validation-improves-completion', pass: candidateCompleted > baselineCompleted, baselineCompleted, candidateCompleted, total: 15 },
];
await page.getByRole('button', { name: '开始搜索', exact: true }).click();
await page.getByRole('button', { name: '取消搜索', exact: true }).waitFor();
await page.waitForTimeout(200);
await page.getByRole('button', { name: '取消搜索', exact: true }).click();
await page.getByText('已取消 · 原参数已恢复', { exact: true }).waitFor({ timeout: 15000 });
checks.push({ name: 'cancel-restores-original', pass: await page.evaluate(original => JSON.stringify(window.__sandbox.sim.config) === JSON.stringify(original), result.original) });
await writeFile('qa-artifacts/search-report.json', JSON.stringify({ ...result, checks, errors }, null, 2));
console.log('CHECKS', checks);
await browser.close();
if (errors.length || checks.some(c => !c.pass)) process.exitCode = 1;
