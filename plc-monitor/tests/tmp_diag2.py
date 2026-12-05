# -*- coding: utf-8 -*-
import subprocess, sys, time
log = open("tests/tmp-diag-bridge.log", "wb")
proc = subprocess.Popen([sys.executable, "-u", "bridge/bridge.py", "--demo", "--port", "8093",
                         "--data-dir", "tests/tmp-diag"], stdout=log, stderr=subprocess.STDOUT)
time.sleep(2.5)
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    pg = b.new_page()
    errs = []
    pg.on("console", lambda m: errs.append(f"[{m.type}] {m.text[:300]}") if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append("[pageerror] " + str(e)[:400]))
    pg.goto("http://127.0.0.1:8093/")
    pg.wait_for_timeout(3000)
    # 模拟 renderOverview 走 number-flow 分支
    r = pg.evaluate("""() => {
      try {
        const nf = document.createElement('number-flow');
        document.body.append(nf);
        nf.value = 36.5;
        const g = document.getElementById('key-cards');
        g.innerHTML = '';
        const card = document.createElement('div');
        card.className = 'key-card'; card.dataset.k = 'x';
        card.innerHTML = '<div class="k-name"><span>t</span></div><div class="k-value"><number-flow locales="zh-CN"></number-flow></div>';
        g.append(card);
        const el = g.querySelector('number-flow');
        el.value = 36.5;
        return 'ok:' + ('value' in el);
      } catch (e) { return 'ERR: ' + (e && e.message || e); }
    }""")
    print("EVAL:", r)
    pg.wait_for_timeout(800)
    for e in errs: print(e)
    b.close()
proc.terminate()
