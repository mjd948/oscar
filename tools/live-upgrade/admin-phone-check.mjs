// 4.5.0 admin console checks for the OSCAR-MIKE phone lane.
// SAVE=1 also clicks "Save and apply" on the phone lane's Edit dialog (rehearsal only, never live).
// PHONE_USER=<phone account username> checks its role label on /users.
import { open, sleep, BASE } from '../scratch-verification/harness.mjs';
const SAVE = process.env.SAVE === '1';
const PHONE_USER = process.env.PHONE_USER || '';
const { browser, page, errors } = await open();
const failures = [];
const check = (ok, msg) => { console.log(ok ? 'PASS' : 'FAIL', msg); if (!ok) failures.push(msg); };

const r = await page.goto(BASE + '/admin/', { waitUntil: 'domcontentloaded' });
await page.waitForSelector('[data-testid="admin-workspace"]', { timeout: 60000 }).catch(() => {});
check(await page.$('[data-testid="admin-workspace"]') !== null, `/admin loads (HTTP ${r && r.status()})`);
await page.click('[data-testid="admin-tab-mobile"]');
await page.waitForSelector('[data-testid="admin-mobile-table"]', { timeout: 60000 }).catch(() => {});
const rows = await page.$$eval('[data-testid^="admin-mobile-row-"]', trs => trs.map(tr => ({
  id: tr.getAttribute('data-testid').replace('admin-mobile-row-', ''),
  cells: [...tr.querySelectorAll('td')].map(td => td.innerText.trim().replace(/\s+/g, ' ')) })));
console.log('mobile detectors:', JSON.stringify(rows));
const phone = rows.filter(x => x.cells[1] === 'OSCAR_MIKE_PHONE');
check(phone.length >= 1, `Mobile Detectors lists a phone lane as OSCAR_MIKE_PHONE (${phone.map(p => p.cells[0] + ' -> ' + p.cells[2]).join('; ')})`);
if (phone.length) {
  const p = phone[0];
  check(/\//.test(p.cells[2]), `phone lane endpoint is an upload path: ${p.cells[2]}`);
  await page.click(`[data-testid="admin-mobile-edit-${p.id}"]`);
  await page.waitForSelector('[data-testid="admin-mobile-edit-dialog"]', { timeout: 30000 }).catch(() => {});
  await sleep(1500);
  const txt = await page.$eval('[data-testid="admin-mobile-edit-dialog"]', d => d.innerText).catch(() => '');
  check(/Allowed Users/i.test(txt), 'Edit shows Allowed Users');
  check(/Silence Timeout/i.test(txt), 'Edit shows Silence Timeout');
  check(!/Remote Host|RPM Host|Remote Port|RPM Port/i.test(txt), 'Edit shows no host or port');
  if (SAVE) {
    await page.click('[data-testid="admin-mobile-save-btn"]');
    let ok = false, err = '';
    for (let i = 0; i < 60 && !ok; i++) {
      await sleep(1000);
      const alerts = await page.$$eval('[data-testid="admin-mobile-panel"] .MuiAlert-message', a => a.map(x => x.innerText));
      err = alerts.join(' | ');
      ok = (await page.$('[data-testid="admin-mobile-edit-dialog"][open]')) === null && alerts.length > 0;
      if (await page.$('[data-testid="admin-mobile-panel"] .MuiAlert-standardError, [data-testid="admin-mobile-panel"] .MuiAlert-colorError')) { ok = false; break; }
    }
    check(ok, `saving the phone lane succeeds (${err})`);
  }
}
if (PHONE_USER) {
  await page.goto(BASE + '/users/', { waitUntil: 'domcontentloaded' });
  await page.getByRole('tab', { name: 'Users & Roles' }).click({ timeout: 30000 }).catch(e => console.log('tab click failed', e.message));
  let rowTxt = '';
  for (let i = 0; i < 30 && !rowTxt; i++) {
    await sleep(1000);
    rowTxt = await page.$$eval('tr', (trs, u) => (trs.find(t => t.innerText.includes(u)) || {}).innerText || '', PHONE_USER);
  }
  check(/OSCAR-MIKE Phone Upload/.test(rowTxt), `Users: ${PHONE_USER} shows as OSCAR-MIKE Phone Upload (${rowTxt.replace(/\s+/g, ' ').slice(0, 160)})`);
}
const appErrors = errors.filter(e => !/SSL certificate|Service ?Worker|useResizeContainer/i.test(e));
check(appErrors.length === 0, 'no page errors ' + JSON.stringify(appErrors.slice(0, 3)));
console.log(failures.length ? `ADMIN CHECK FAILED (${failures.length})` : 'ADMIN CHECK PASSED');
await browser.close();
process.exit(failures.length ? 1 : 0);
