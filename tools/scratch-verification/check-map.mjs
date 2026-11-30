import { open, sleep, ts, BASE } from './harness.mjs';
const { browser, page, errors } = await open();
await page.goto(BASE + '/map', { waitUntil: 'domcontentloaded' });
await page.waitForSelector('.mobile-unit-marker', { timeout: 60000 }).catch(() => {});
const snap = async () => page.$$eval('.mobile-unit-marker', els => els.map(e => ({ title: e.querySelector('[data-walker-state]')?.getAttribute('title'), state: e.querySelector('[data-walker-state]')?.dataset.walkerState, tf: e.style.transform })));
const s0 = await snap(); console.log(ts(), 'walkers', JSON.stringify(s0));
await sleep(30000);
const s1 = await snap(); console.log(ts(), 'walkers', JSON.stringify(s1));
console.log('MOVED', s0.map((w, i) => w.tf !== s1[i]?.tf));
const alarms = await page.$$eval('.mobile-alarm-marker', els => els.map(e => e.getAttribute('data-occ-obs')));
console.log('ALARM_MARKERS', alarms);
const center0 = await page.evaluate(() => document.querySelector('.leaflet-map-pane')?.style.transform);
await sleep(10000);
console.log('MAP_PANE_STABLE', center0 === await page.evaluate(() => document.querySelector('.leaflet-map-pane')?.style.transform));
if (alarms.length) {
  await page.click(`.mobile-alarm-marker[data-occ-obs="${alarms[0]}"]`, { force: true });
  await sleep(1000);
  console.log('POPUP', (await page.$eval('.leaflet-popup-content', e => e.innerText).catch(() => 'none')).replace(/\s+/g, ' ').slice(0, 300));
}

// OSCAR-MIKE phone lane (phone_mock.py via mockctl.sh start phone). PHONE_LANE='' skips it.
// The mock repeats a 150 s timeline: an alarm at 30 s for 20 s, then no GPS fix from 70 s for 40 s
// while counts keep coming, so each state below comes round within PHONE_WAIT_S.
const PHONE_LANE = process.env.PHONE_LANE ?? 'Phone 1';
if (PHONE_LANE) {
  const waitS = Number(process.env.PHONE_WAIT_S ?? 200);
  const phoneWalker = () => page.$$eval('.mobile-unit-marker [data-walker-state]', (els, lane) => {
    const e = els.find(x => (x.getAttribute('title') ?? '').startsWith(lane));
    return e ? { state: e.dataset.walkerState, title: e.getAttribute('title') } : null;
  }, PHONE_LANE);
  const waitPhone = async (what, test) => {
    const deadline = Date.now() + waitS * 1000;
    let w = null;
    while (Date.now() < deadline) {
      w = await phoneWalker();
      if (w && test(w)) return w;
      await sleep(1000);
    }
    console.log(ts(), 'PHONE timed out waiting for', what, JSON.stringify(w));
    return null;
  };
  const seen = await waitPhone('the walker', () => true);
  console.log(ts(), 'PHONE_WALKER', JSON.stringify(seen));
  const red = await waitPhone('the live alarm', w => w.state === 'alarm');
  console.log(ts(), 'PHONE_RED_DURING_ALARM', Boolean(red));
  let rows = [];
  for (let attempt = 0; attempt < 5 && rows.length === 0; attempt++) {
    await page.locator('.mobile-unit-marker', { has: page.locator(`[data-walker-state][title^="${PHONE_LANE}"]`) })
      .first().click({ force: true }).catch(() => {});
    await sleep(1000);
    rows = await page.$$eval('.leaflet-popup-content [data-reading]', els => els.map(e => e.dataset.reading)).catch(() => []);
  }
  const wanted = ['gamma', 'dose', 'detector', 'detectorBattery'];
  console.log(ts(), 'PHONE_POPUP_READINGS', JSON.stringify(rows), wanted.every(k => rows.includes(k)));
  await page.keyboard.press('Escape').catch(() => {});
  const stale = await waitPhone('"Position as of"', w => w.state !== 'offline' && w.title.includes('Position as of'));
  console.log(ts(), 'PHONE_POSITION_AS_OF', Boolean(stale), JSON.stringify(stale?.title ?? null));
  if (!red || !wanted.every(k => rows.includes(k)) || !stale) process.exitCode = 1;
}
console.log('PAGE_ERRORS', errors.filter(e => !/SSL certificate|Service ?Worker/i.test(e)).slice(0, 5));
await page.screenshot({ path: process.env.SHOT });
await browser.close();
