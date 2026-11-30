import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright';

const url = process.env.LAB_URL ?? 'http://127.0.0.1:5175/';
const output = process.env.QA_OUTPUT ?? 'qa-artifacts';
await mkdir(output, { recursive: true });
const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
  args: [`--use-angle=${process.platform === 'darwin' ? 'metal' : 'swiftshader'}`,
    '--enable-webgl', '--ignore-gpu-blocklist'],
});

try {
  for (const { width, height, track, name } of [
    { width: 1440, height: 1080, track: 'roundabout', name: 'desktop' },
    { width: 390, height: 844, track: 'intersection', name: 'mobile' },
  ]) {
    const page = await browser.newPage({ viewport: { width, height } });
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    await page.goto(url, { waitUntil: 'networkidle' });
    await page.getByLabel('选择赛道').selectOption(track);
    await page.getByRole('button', { name: '俯视', exact: true }).click();
    await page.getByRole('button', { name: '检测', exact: true }).click();
    const documentLink = await page.getByRole('link', { name: '实验说明', exact: true }).getAttribute('href');
    const response = await page.request.get(new URL(documentLink, url).href);
    assert.equal(response.status(), 200);
    assert.match(await response.text(), /实验说明/);

    await page.getByRole('button', { name: '运行仿真' }).click();
    const time = page.locator('.metrics-strip').getByText('仿真时间', { exact: true }).locator('..');
    const minimumTime = track === 'roundabout' ? 11 : 2;
    await page.waitForFunction(minimum => {
      const metrics = [...document.querySelectorAll('.metrics-strip')][0].textContent;
      const seconds = metrics.match(/仿真时间\s*([\d.]+)/);
      return seconds && Number(seconds[1]) >= minimum;
    }, minimumTime, { timeout: 60_000 });
    assert.ok((await time.textContent()).includes('s'));
    await page.getByRole('button', { name: '暂停仿真' }).click();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: `${output}/sandbox-${name}.png`, fullPage: true });

    const pixels = await page.evaluate(() => {
      const uniquePixels = canvas => {
        const copy = document.createElement('canvas');
        copy.width = 128;
        copy.height = 96;
        const context = copy.getContext('2d');
        context.drawImage(canvas, 0, 0, copy.width, copy.height);
        const { data } = context.getImageData(0, 0, copy.width, copy.height);
        const colors = new Set();
        for (let i = 0; i < data.length; i += 4) colors.add(data.slice(i, i + 4).join(','));
        return colors.size;
      };
      const sensor = document.querySelector('[data-testid="sensor-canvas"]');
      const steering = document.querySelector('canvas[aria-label="转向响应曲线"]');
      return {
        scene: uniquePixels(document.querySelector('.scene canvas')),
        sensor: uniquePixels(sensor),
        steering: uniquePixels(steering),
        valid: document.querySelector('.sensor-heading .line-badge').textContent,
        overflow: document.documentElement.scrollWidth - innerWidth,
        hook: Boolean(window.__sandbox),
      };
    });
    assert.ok(pixels.scene > 8 && pixels.sensor > 8 && pixels.steering > 8, JSON.stringify(pixels));
    assert.match(pixels.valid, /有效/);
    assert.equal(pixels.overflow, 0);
    assert.deepEqual(pageErrors, []);
    if (process.env.QA_PRODUCTION === '1') assert.equal(pixels.hook, false);
    console.log(JSON.stringify({ viewport: [width, height], track, pixels }));
    await page.close();
  }
} finally {
  await browser.close();
}
