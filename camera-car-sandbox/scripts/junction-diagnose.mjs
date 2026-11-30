import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`, '--enable-webgl', '--ignore-gpu-blocklist'],
});
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  await mkdir('qa-artifacts/junction-debug', { recursive: true });
  await page.goto(process.env.LAB_URL ?? 'http://127.0.0.1:5174', { waitUntil: 'networkidle' });
  await page.waitForFunction(() => !!window.__sandbox);
  for (const track of process.argv.slice(2).length ? process.argv.slice(2) : ['intersection', 'roundabout']) {
    await page.getByLabel('选择赛道').selectOption(track);
    const checkpoints = track === 'roundabout' ? [3, 4, 5, 6, 7, 9, 12, 16, 22, 28, 34] : [5, 6, 7, 7.5, 8, 9, 10, 12, 18, 22];
    const trace = [];
    for (const until of checkpoints) {
      const state = await page.evaluate(async until => {
        const sim = window.__sandbox.sim;
        while (sim.time < until && !sim.result) {
          for (let i = 0; i < 40 && sim.time < until && !sim.result; i++) sim.step();
          await new Promise(resolve => setTimeout(resolve, 0));
        }
        sim.view.draw();
        const v = sim.vision;
        return {
          time: sim.time, position: sim.body.translation(), progress: sim.completion, status: sim.status, reason: sim.reason,
          sensor: sim.sensor, stage: sim.track.stageAt(sim.previousProgress),
          rows: Array.from({ length: 22 }, (_, i) => {
            const y = 12 + i * 5;
            return { y, l: v.left[y], r: v.right[y], mid: v.mid[y], inferred: v.inferred[y] };
          }),
        };
      }, until);
      trace.push(state);
      console.log(track, JSON.stringify(state));
      await page.waitForTimeout(120);
      await page.screenshot({ path: `qa-artifacts/junction-debug/${track}-${until}.png` });
      if (state.status === 'failed' || state.status === 'completed') break;
    }
    await writeFile(`qa-artifacts/junction-debug/${track}.json`, JSON.stringify({ trace, errors }, null, 2));
  }
} finally {
  await browser.close();
}
