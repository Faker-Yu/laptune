import { firefox, webkit } from 'playwright';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

const engine = process.env.QA_BROWSER ?? 'webkit';
const browserType = { firefox, webkit }[engine];
if (!browserType) throw new Error('QA_BROWSER must be webkit or firefox');

const browser = await browserType.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', error => errors.push(error.message));
page.on('console', message => {
  if (message.type() === 'error') errors.push(message.text());
});
const report = {
  at: new Date().toISOString(),
  engine,
  version: await browser.version(),
  scope: 'Speed step, oval and S-bend baseline, disabled vision, desktop/mobile rendering',
  errors,
  runs: [],
  checks: [],
};

try {
  await mkdir('qa-artifacts', { recursive: true });
  await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5173', { waitUntil: 'networkidle' });
  await page.waitForFunction(() => !!window.__sandbox, { timeout: 30000 });
  report.renderer = await page.evaluate(() => {
    const gl = window.__sandbox.sim.view.renderer.getContext();
    const extension = gl.getExtension('WEBGL_debug_renderer_info');
    return extension ? gl.getParameter(extension.UNMASKED_RENDERER_WEBGL) : 'unknown';
  });
  for (const patch of [{ lab: 'speed-step' }, { track: 'oval' }, { track: 's-bend' }, { camera: { enabled: false } }]) {
    const run = await page.evaluate(async patch => {
      const config = structuredClone(window.__sandbox.defaultConfig);
      for (const [key, value] of Object.entries(patch)) {
        if (value && typeof value === 'object') Object.assign(config[key], value);
        else config[key] = value;
      }
      const result = await window.__sandbox.run(config);
      return { config: result.config, status: result.status, reason: result.reason, metrics: result.metrics };
    }, patch);
    report.runs.push(run);
    console.log('CROSS-BROWSER RUN', JSON.stringify(run));
  }

  const step = report.runs[0];
  report.checks.push({
    name: 'speed-step-acceptance',
    pass: step.status === 'completed' && step.metrics.overshootPercent <= 15
      && step.metrics.steadyErrorPercent <= 5
      && step.metrics.settlingTime !== null && step.metrics.settlingTime <= 2,
  });
  for (const track of ['oval', 's-bend']) {
    const run = report.runs.find(run => run.config.lab === 'track' && run.config.track === track && run.config.camera.enabled);
    report.checks.push({ name: `${track}-baseline`, pass: run.status === 'completed' && run.metrics.rmsError <= 0.065 });
  }
  const disabled = report.runs.at(-1);
  report.checks.push({ name: 'disabled-vision-fails', pass: disabled.status === 'failed' && disabled.reason.includes('丢线') });

  const chromiumReport = JSON.parse(await readFile('qa-artifacts/browser-report.json', 'utf8'));
  report.comparison = report.runs.slice(0, 3).map(run => {
    const baseline = chromiumReport.runs.find(other => other.config.lab === run.config.lab && other.config.track === run.config.track);
    return {
      lab: run.config.lab,
      track: run.config.track,
      sameStatus: baseline?.status === run.status,
      rmsDifference: baseline ? run.metrics.rmsError - baseline.metrics.rmsError : null,
      speedOvershootDifference: baseline ? run.metrics.overshootPercent - baseline.metrics.overshootPercent : null,
    };
  });
  await page.getByRole('button', { name: '复位实验', exact: true }).click();
  await page.waitForTimeout(200);
  await page.screenshot({ path: `qa-artifacts/${engine}-desktop.png`, fullPage: true });
  const camera = await page.evaluate(() => ({
    valid: window.__sandbox.sim.sensor.lineValid,
    confidence: window.__sandbox.sim.sensor.confidence,
  }));
  report.checks.push({ name: 'camera-renders-valid-lines', pass: camera.valid && camera.confidence > 0, camera });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(200);
  await page.screenshot({ path: `qa-artifacts/${engine}-mobile.png`, fullPage: true });
  report.checks.push({
    name: 'mobile-no-overflow',
    pass: await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
  });
} catch (error) {
  errors.push(error.message);
} finally {
  await writeFile(`qa-artifacts/${engine}-report.json`, JSON.stringify(report, null, 2));
  await browser.close();
}
console.log('CROSS-BROWSER CHECKS', JSON.stringify(report.checks));
if (errors.length || report.checks.length !== 6 || report.checks.some(check => !check.pass)) process.exitCode = 1;
