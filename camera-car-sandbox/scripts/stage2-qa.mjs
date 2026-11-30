import { chromium } from 'playwright';
import { writeFile } from 'node:fs/promises';

const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5173');
await page.waitForFunction(() => window.__sandbox);
const runs = [];
for (const id of ['position', 'yaw-inner', 'angle-inner', 'yaw', 'angle']) {
  await page.getByLabel('选择实验').selectOption(id);
  if (id === 'yaw' || id === 'angle') await page.getByLabel('选择赛道').selectOption('s-bend');
  const result = await page.evaluate(async id => {
    const { applyPreset } = await import('/src/sim/config.ts');
    const c = applyPreset(id); if (c.lab === 'track') c.track = 's-bend';
    const r = await window.__sandbox.run(c);
    return { id, status: r.status, reason: r.reason, config: r.config, metrics: r.metrics, last: r.samples.at(-1), samples: r.samples };
  }, id);
  console.log('STAGE2', id, result.status, result.metrics);
  runs.push(result);
  await page.waitForTimeout(150);
  await page.screenshot({ path: `qa-artifacts/${id}.png`, fullPage: true });
}
const checks = [
  { name: 'position-rig-reaches-target', pass: runs[0].status === 'completed' && runs[0].metrics.positionError <= 0.05 },
  { name: 'yaw-inner-tracks-step', pass: runs[1].metrics.innerSettlingTime !== null && runs[1].metrics.innerSettlingTime <= 2 },
  { name: 'angle-inner-tracks-step', pass: runs[2].metrics.innerSettlingTime !== null && runs[2].metrics.innerSettlingTime <= 2 },
  { name: 'yaw-cascade-completes-s-bend', pass: runs[3].status === 'completed' && runs[3].metrics.rmsError <= 0.065 },
  { name: 'angle-cascade-completes-s-bend', pass: runs[4].status === 'completed' && runs[4].metrics.rmsError <= 0.065 },
];
await page.getByLabel('选择实验').selectOption('baseline');
await page.getByRole('button', { name: '跟随车辆', exact: true }).click();
await page.waitForTimeout(200);
await page.screenshot({ path: 'qa-artifacts/car-closeup.png', fullPage: true });
const before = await page.evaluate(() => window.__sandbox.sim.body.translation());
await page.getByRole('button', { name: '运行仿真', exact: true }).click();
await page.waitForTimeout(1000);
await page.getByRole('button', { name: '暂停仿真', exact: true }).click();
const after = await page.evaluate(() => window.__sandbox.sim.body.translation());
checks.push({ name: 'interactive-car-moves', pass: Math.hypot(before.x - after.x, before.z - after.z) > 0.1 });
await page.getByLabel('选择实验').selectOption('position');
await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(200);
await page.screenshot({ path: 'qa-artifacts/bench-mobile.png', fullPage: true });
checks.push({ name: 'bench-mobile-no-overflow', pass: await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth) });
await writeFile('qa-artifacts/stage2-report.json', JSON.stringify({ runs, checks, errors }, null, 2));
console.log('CHECKS', checks);
await browser.close();
if (errors.length || checks.some(c => !c.pass)) process.exitCode = 1;
