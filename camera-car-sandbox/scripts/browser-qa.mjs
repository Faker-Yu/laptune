import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';

const browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE, args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`, '--enable-webgl', '--ignore-gpu-blocklist'] });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
await mkdir('qa-artifacts', { recursive: true });
await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5173', { waitUntil: 'networkidle' });
await page.waitForFunction(() => !!window.__sandbox, { timeout: 30000 });
console.log('INITIAL', await page.evaluate(() => {
  const { sim } = window.__sandbox;
  return { sensor: sim.sensor, chassis: sim.body.translation(), contact: [0, 1, 2, 3].map(i => sim.vehicle.wheelIsInContact(i)) };
}));
await page.screenshot({ path: 'qa-artifacts/desktop-initial.png', fullPage: true });
const diagnose = process.argv.includes('--diagnose');
const report = { at: new Date().toISOString(), browser: await browser.version(), errors, runs: [], checks: [] };
report.renderer = await page.evaluate(() => {
  const gl = window.__sandbox.sim.view.renderer.getContext(), ext = gl.getExtension('WEBGL_debug_renderer_info');
  return ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : 'unknown';
});
const run = async (patch) => page.evaluate(async patch => {
  const c = structuredClone(window.__sandbox.defaultConfig);
  for (const [k, v] of Object.entries(patch)) {
    if (v && typeof v === 'object') Object.assign(c[k], v); else c[k] = v;
  }
  const r = await window.__sandbox.run(c);
  return { config: r.config, status: r.status, reason: r.reason, metrics: r.metrics, last: r.samples.at(-1), first: r.samples.slice(0, 10), plateau: r.samples.filter(s => s.time >= 2 && s.time <= 2.2) };
}, patch);
for (const patch of [{ lab: 'speed-step' }, { track: 'oval' }, { track: 's-bend' }]) {
  const result = await run(patch);
  console.log('RUN', JSON.stringify({ track: result.config.track, lab: result.config.lab, status: result.status, reason: result.reason, metrics: result.metrics }));
  report.runs.push(result);
}
await page.screenshot({ path: 'qa-artifacts/desktop-after-run.png', fullPage: true });
if (!diagnose) {
  for (const track of ['oval', 's-bend']) {
    for (let i = 1; i < 5; i++) {
      const r = await run({ track, seed: 42 });
      report.runs.push(r);
      console.log('REPEAT', track, i, r.status, r.metrics.rmsError);
    }
  }
  for (const camera of [{ enabled: false }, { occluded: true }, { showBorders: false }]) {
    const r = await run({ camera });
    report.checks.push({ name: 'vision-isolation', camera, pass: r.status === 'failed' && r.reason.includes('丢线'), result: r });
    console.log('ISOLATION', camera, r.status, r.reason);
  }
  const step = report.runs.find(r => r.config.lab === 'speed-step');
  report.checks.push({ name: 'speed-step-acceptance', pass: step.metrics.overshootPercent <= 15 && step.metrics.steadyErrorPercent <= 5 && step.metrics.settlingTime !== null && step.metrics.settlingTime <= 2, metrics: step.metrics });
  for (const track of ['oval', 's-bend']) {
    const runs = report.runs.filter(r => r.config.lab === 'track' && r.config.track === track);
    report.checks.push({ name: `${track}-five-runs`, pass: runs.length === 5 && runs.every(r => r.status === 'completed' && r.metrics.rmsError <= 0.065) });
    const errors = runs.map(r => r.metrics.rmsError);
    const drift = (Math.max(...errors) - Math.min(...errors)) / Math.max(1e-8, errors[0]);
    report.checks.push({ name: `${track}-repeatability`, pass: drift <= 0.01, relativeDrift: drift });
  }
  await page.getByRole('button', { name: '复位实验', exact: true }).click();
  await page.getByLabel('正式对照试验').check();
  await page.getByRole('button', { name: '运行仿真', exact: true }).click();
  await page.waitForTimeout(450);
  report.checks.push({ name: 'formal-lock-running', pass: await page.getByLabel('Kp数值', { exact: true }).first().isDisabled() });
  await page.getByRole('button', { name: '暂停仿真', exact: true }).click();
  report.checks.push({ name: 'formal-lock-paused', pass: await page.getByLabel('Kp数值', { exact: true }).first().isDisabled() });
  await page.getByRole('button', { name: '复位实验', exact: true }).click();
  report.checks.push({ name: 'formal-unlock-reset', pass: !(await page.getByLabel('Kp数值', { exact: true }).first().isDisabled()) });
  await page.getByLabel('正式对照试验').uncheck();
  const configDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: '导出配置 JSON', exact: true }).click();
  report.checks.push({ name: 'config-export', pass: (await configDownload).suggestedFilename() === 'experiment.json' });
  await page.locator('input[type=file]').setInputFiles({ name: 'bad.json', mimeType: 'application/json', buffer: Buffer.from('{"version":1}') });
  await page.waitForTimeout(150);
  report.checks.push({ name: 'invalid-import-feedback', pass: (await page.getByRole('status').innerText()).includes('导入失败') });
  const pixels = await page.evaluate(() => {
    const gl = window.__sandbox.sim.view.renderer.getContext();
    const p = new Uint8Array(gl.drawingBufferWidth * gl.drawingBufferHeight * 4);
    gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, p);
    let white = 0, green = 0;
    for (let i = 0; i < p.length; i += 4) {
      if (p[i] > 190 && p[i + 1] > 190 && p[i + 2] > 190) white++;
      if (p[i + 1] > p[i] * 1.5 && p[i + 1] > p[i + 2] * 1.1 && p[i + 1] > 70) green++;
    }
    return { white, green };
  });
  report.checks.push({ name: 'scene-has-road-and-car', pass: pixels.white > 1000 && pixels.green > 3, pixels });
  await page.getByRole('button', { name: '俯视', exact: true }).click();
  await page.waitForTimeout(200);
  await page.screenshot({ path: 'qa-artifacts/desktop-top.png', fullPage: true });
  await page.getByRole('button', { name: '3D', exact: true }).click();
}
await page.setViewportSize({ width: 390, height: 844 });
await page.evaluate(() => { window.__sandbox.sim.reset(window.__sandbox.defaultConfig); });
await page.waitForTimeout(300);
await page.screenshot({ path: 'qa-artifacts/mobile.png', fullPage: true });
report.checks.push({ name: 'mobile-no-overflow', pass: await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth) });
await writeFile('qa-artifacts/browser-report.json', JSON.stringify(report, null, 2));
console.log('ERRORS', errors);
await browser.close();
if (!diagnose && (report.checks.some(c => !c.pass) || errors.length)) process.exitCode = 1;
