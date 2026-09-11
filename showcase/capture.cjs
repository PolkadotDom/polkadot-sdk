// Run with Playwright available on NODE_PATH. Creates real browser screenshots and video.
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const base = process.env.SHOWCASE_URL || 'http://127.0.0.1:8792';
const out = path.join(__dirname, 'exports');
fs.mkdirSync(out, { recursive: true });

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => window.evidenceReady === true);
  await page.waitForFunction(() => window.liveReading !== undefined);
  assert.equal(await page.locator('.verified').textContent(), '✓ EVIDENCE HASHES VERIFIED');
  assert.equal(await page.locator('.rejections > div').count(), 8);
  for (const name of ['finality', 'adversarial', 'recovery', 'live', 'network']) {
    await page.locator(`[data-scene="${name}"]`).click();
    assert.equal(await page.locator(`#${name}`).isVisible(), true);
  }
  const links = await page.locator('.evidence-links a').evaluateAll(items => items.map(a => a.href));
  for (const url of links) assert.equal((await page.request.get(url)).status(), 200, url);
  for (const url of ['/serve.py', '/.render-deps/imageio_ffmpeg/__init__.py', '/%2e%2e/Cargo.toml'])
    assert.equal((await page.request.get(base + url)).status(), 404);
  assert.equal((await page.request.post(base + '/api/live', { data: {} })).status(), 501);
  const observation = await page.evaluate(() => window.liveReading);
  await page.screenshot({ path: path.join(out, 'dashboard-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  for (const name of ['network', 'finality', 'adversarial', 'recovery', 'live']) {
    await page.evaluate(name => window.showScene(name), name);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true, `Mobile overflow: ${name}`);
    await page.screenshot({ path: path.join(out, `mobile-${name}.png`), fullPage: true });
  }
  // Explicitly exercise disconnected behavior; no old value may remain labeled live.
  await page.route('**/api/live', route => route.fulfill({ status: 200, contentType: 'application/json', body: '{"available":false}' }));
  await page.waitForFunction(() => window.liveReading === null, { timeout: 15000 });
  assert.match(await page.locator('#live-status').textContent(), /OFFLINE/);
  assert.equal(await page.locator('.live-node strong').first().textContent(), '—');
  await page.close();

  const still = await browser.newPage({ viewport: { width: 1600, height: 900 }, reducedMotion: 'reduce' });
  await still.goto(base + '/?capture=1', { waitUntil: 'networkidle' });
  await still.waitForFunction(() => window.evidenceReady === true);
  await still.screenshot({ path: path.join(out, 'enomt-showcase.png') });
  for (const name of ['finality', 'adversarial', 'recovery']) {
    await still.evaluate(name => window.showScene(name), name);
    await still.screenshot({ path: path.join(out, `${name}.png`) });
  }
  await still.close();

  const context = await browser.newContext({ viewport: { width: 1600, height: 900 },
    recordVideo: { dir: path.join(out, 'raw'), size: { width: 1600, height: 900 } } });
  const videoPage = await context.newPage();
  await videoPage.goto(base + '/?capture=1', { waitUntil: 'networkidle' });
  await videoPage.waitForFunction(() => window.evidenceReady === true);
  await videoPage.waitForTimeout(1500);
  await videoPage.evaluate(() => window.startLive());
  for (const [scene, duration] of [['network', 5000], ['finality', 5500], ['adversarial', 6500], ['recovery', 5500]]) {
    await videoPage.evaluate(scene => window.showScene(scene), scene);
    await videoPage.waitForTimeout(duration);
    assert.equal(await videoPage.locator('.stage').evaluate(el => el.scrollHeight <= el.clientHeight + 1), true, `Capture clipped: ${scene}`);
  }
  await videoPage.waitForFunction(() => window.liveReading?.available === true);
  const liveBefore = await videoPage.evaluate(() => window.liveReading.relay_finalized_parachain.number);
  await videoPage.evaluate(() => window.showScene('live'));
  await videoPage.waitForTimeout(13000);
  await videoPage.waitForFunction(before => window.liveReading?.relay_finalized_parachain.number > before, liveBefore, { timeout: 30000 });
  assert.equal(await videoPage.locator('.stage').evaluate(el => el.scrollHeight <= el.clientHeight + 1), true, 'Capture clipped: live');
  await videoPage.screenshot({ path: path.join(out, 'live-network.png') });
  await videoPage.waitForTimeout(3000);
  const videoObservations = await videoPage.evaluate(() => window.liveHistory);
  const video = videoPage.video();
  await context.close();
  await video.saveAs(path.join(out, 'showcase-recording.webm'));
  await browser.close();
  assert.deepEqual(errors, []);
  fs.writeFileSync(path.join(out, 'qa.json'), JSON.stringify({ passed: true, checked_at: new Date().toISOString(),
    assertions: ['all evidence file hashes verified in browser', 'five showcase sections operable',
      'nine evidence links available', 'private source paths denied', 'RPC writes denied',
      'five mobile views fit without horizontal overflow', 'offline state clears live values', 'no browser runtime errors', 'live recording shows finalized parachain height advancing'],
    live_observation: observation, video_observations: videoObservations,
    video_kind: 'Browser recording: historical qualification followed by actual live read-only RPC observations; no simulated counters'
  }, null, 2) + '\n');
  console.log('PASS browser QA, screenshots and recording');
})().catch(error => { console.error(error); process.exit(1); });
