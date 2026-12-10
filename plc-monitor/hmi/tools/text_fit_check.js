const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1200, height: 760 } });
  await page.goto('file:///D:/my-fitness-app/plc-monitor/hmi/hmi-6pages.html');
  await page.waitForTimeout(500);

  const result = await page.evaluate(() => {
    const canvas = document.querySelector('.canvas');
    const pages = [...document.querySelectorAll('.page')];
    const cb = canvas.getBoundingClientRect();
    const out = [];

    pages.forEach((p, idx) => {
      document.querySelectorAll('.page').forEach(x => x.classList.remove('active'));
      p.classList.add('active');

      const boxes = [], texts = [];
      p.querySelectorAll('*').forEach(el => {
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return;
        const label = String(el.className || el.tagName).slice(0, 48);
        const txt = (el.textContent || '').trim().slice(0, 36);
        if (r.right > cb.right + 0.5 || r.bottom > cb.bottom + 0.5 ||
            r.left < cb.left - 0.5 || r.top < cb.top - 0.5) {
          boxes.push({ label, txt, right: Math.round(r.right - cb.left), bottom: Math.round(r.bottom - cb.top) });
        }
        if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0) {
          texts.push({ label, txt, sw: el.scrollWidth, cw: el.clientWidth });
        }
      });

      out.push({
        page: idx + 1, id: p.id,
        elements: p.querySelectorAll('*').length,
        outOfCanvas: boxes.length,
        boxSamples: boxes.slice(0, 8),
        textOverflow: texts.length,
        textSamples: texts.slice(0, 8)
      });
    });

    return { canvas: { w: canvas.clientWidth, h: canvas.clientHeight }, pageCount: pages.length, pages: out };
  });

  console.log(JSON.stringify(result, null, 2));
  await browser.close();
})().catch(e => { console.error('ERROR: ' + e.message); process.exit(1); });
