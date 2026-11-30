import { chromium } from 'playwright';
import { writeFile } from 'node:fs/promises';

const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`],
});
const page = await browser.newPage();
await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5173');
await page.waitForFunction(() => window.__sandbox);
const trials = process.argv.includes('--yaw')
  ? [
    { controller: 'yaw-cascade', steering: { kp: 3.5, kd: 0.3 }, inner: { kp: 1, ki: 2, kd: 0.01 } },
    { controller: 'yaw-cascade', steering: { kp: 3.8, kd: 0.4 }, inner: { kp: 0.8, ki: 1.5, kd: 0.01 } },
    { controller: 'yaw-cascade', steering: { kp: 4, kd: 0.4 }, inner: { kp: 1, ki: 2, kd: 0.01 } },
    { controller: 'yaw-cascade', steering: { kp: 3, kd: 0.5 }, inner: { kp: 1, ki: 1.5, kd: 0.01 } },
    { controller: 'yaw-cascade', steering: { kp: 2.5, kd: 0.25 }, inner: { kp: 1.2, ki: 2.5, kd: 0.01 } },
  ]
  : process.argv.includes('--cascade')
  ? [
    { controller: 'yaw-cascade', steering: { kp: 2.5, kd: 0.25 } },
    { controller: 'angle-cascade', inner: { kp: 12, ki: 2, kd: 0.1 } },
    { lab: 'motor-position' },
  ]
  : [
    { steering: { kp: 0.9, kd: 0.1 } },
    { steering: { kp: 1.2, kd: 0.1 } },
    { steering: { kp: 1.5, kd: 0.1 } },
    { steering: { kp: 1.2, kd: 0.05 } },
    { camera: { height: 0.4, fovDeg: 100 }, steering: { kp: 0.9, kd: 0.1 } },
    { camera: { height: 0.4, fovDeg: 100 }, steering: { kp: 1.2, kd: 0.1 } },
  ];
const results = [];
for (const patch of trials) {
  const r = await page.evaluate(async patch => {
    const c = structuredClone(window.__sandbox.defaultConfig);
    c.track = 's-bend';
    for (const [k, v] of Object.entries(patch)) {
      if (typeof v === 'object') Object.assign(c[k], v); else c[k] = v;
    }
    const r = await window.__sandbox.run(c);
    return { patch, status: r.status, reason: r.reason, metrics: r.metrics, last: r.samples.at(-1) };
  }, patch);
  console.log(JSON.stringify(r));
  results.push(r);
}
await writeFile(`qa-artifacts/${process.argv.includes('--yaw') ? 'yaw-calibration' : process.argv.includes('--cascade') ? 'cascade' : 'calibration'}.json`, JSON.stringify(results, null, 2));
await browser.close();
