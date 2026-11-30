import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer as createHttpServer } from 'node:http';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createServer } from 'vite';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const request = JSON.parse(process.argv[2] ?? '{}');
const { track, seed, servoDelayMs, gripScale, cameraLatencyMs, cameraPixelNoise } = request;
if (!['straight', 'oval', 's-bend', 'hairpin', 'roundabout', 'intersection'].includes(track)
    || !Number.isSafeInteger(seed)
    || !Number.isFinite(servoDelayMs) || servoDelayMs < 0 || servoDelayMs > 300
    || !Number.isFinite(gripScale) || gripScale <= 0 || gripScale > 2
    || !Number.isFinite(cameraLatencyMs) || cameraLatencyMs < 0 || cameraLatencyMs > 300
    || !Number.isFinite(cameraPixelNoise) || cameraPixelNoise < 0 || cameraPixelNoise > 40) {
  throw new Error('Invalid sandbox comparison request');
}

const scenarios = [
  { name: 'baseline', patch: {} },
  { name: 'actuator_delay', patch: { vehicle: { servoDelayMs } } },
  { name: 'low_grip', patch: { bridge: { disturbances: { vehicle: { gripScale } } } } },
  { name: 'camera_disturbance', patch: { camera: { latencyMs: cameraLatencyMs },
    bridge: { disturbances: { sensor: { camera: { pixelNoise: cameraPixelNoise } } } } } },
];
const files = ['package.json', 'src/App.tsx', 'src/sim/config.ts', 'src/sim/engine.ts',
  'src/sim/bridge.ts', 'src/sim/search.ts', 'src/sim/types.ts',
  'scripts/active-comparison.mjs'];
const hashes = Object.fromEntries(await Promise.all(files.map(async path => [
  path, createHash('sha256').update(await readFile(join(root, path))).digest('hex'),
])));

const vite = await createServer({
  root,
  logLevel: 'silent',
  server: { middlewareMode: true },
});
const http = createHttpServer(vite.middlewares);
let browser;
try {
  await new Promise((resolve, reject) => {
    http.once('error', reject);
    http.listen(0, '127.0.0.1', resolve);
  });
  const address = http.address();
  if (!address || typeof address === 'string') throw new Error('Vite did not bind a TCP port');
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
    args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`,
      '--enable-webgl', '--ignore-gpu-blocklist'],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const pageErrors = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  await page.goto(`http://127.0.0.1:${address.port}/`, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => !!window.__sandbox?.run, { timeout: 30000 });
  const runs = [];
  for (const scenario of scenarios) {
    const run = await page.evaluate(async ({ track, seed, patch }) => {
      const config = structuredClone(window.__sandbox.defaultConfig);
      config.track = track;
      config.seed = seed;
      config.lab = 'track';
      config.formal = true;
      config.bridge.mode = 'educational';
      if (patch.vehicle) Object.assign(config.vehicle, patch.vehicle);
      if (patch.camera) Object.assign(config.camera, patch.camera);
      if (patch.bridge?.disturbances?.vehicle) {
        Object.assign(config.bridge.disturbances.vehicle, patch.bridge.disturbances.vehicle);
      }
      if (patch.bridge?.disturbances?.sensor?.camera) {
        Object.assign(config.bridge.disturbances.sensor.camera, patch.bridge.disturbances.sensor.camera);
      }
      return window.__sandbox.run(config);
    }, { track, seed, patch: scenario.patch });
    runs.push({ scenario: scenario.name, patch: scenario.patch, run });
  }
  if (pageErrors.length) throw new Error(`Browser page errors: ${pageErrors.join('; ')}`);
  process.stdout.write(JSON.stringify({
    version: 1,
    basis: 'simulation_only',
    source: 'camera-car-sandbox/window.__sandbox.run',
    created_at: new Date().toISOString(),
    runtime: { browser: browser.version(), node: process.version, source_sha256: hashes },
    request,
    runs,
    real_vehicle_validation: false,
    pid_mapping_allowed: false,
    limitation: 'Teaching simulation only; workbench left/right wheel PID values cannot be mapped to sandbox candidates.',
  }));
} finally {
  await browser?.close();
  if (http.listening) await new Promise((resolve, reject) => http.close(error => error ? reject(error) : resolve()));
  await vite.close();
}
