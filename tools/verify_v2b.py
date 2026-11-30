#!/usr/bin/env python3
"""bpco1 v2 — extra checks: team links/hash, role mismatch, role gating, +N chips, mobile drawer/lightbox."""
import asyncio, json, os, threading, functools, http.server, socketserver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "tools", "shots-v2")
PORT = 8795
BASE = f"http://127.0.0.1:{PORT}/index.html"

def serve():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    s = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), h)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()

async def main():
    serve()
    problems = []
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 1440, "height": 980})
        pg = await ctx.new_page()
        pg.on("pageerror", lambda e: problems.append(str(e)))
        pg.on("console", lambda m: problems.append("console:" + m.text) if m.type == "error" else None)

        # 1) hash link preselect
        await pg.goto(BASE + "#video", wait_until="networkidle")
        await pg.wait_for_timeout(600)
        print("HASH-PRESELECT", await pg.evaluate("() => [...document.querySelectorAll('.role-tab')].map(b => b.getAttribute('data-role') + ':' + b.getAttribute('aria-pressed'))"))

        # 2) role mismatch -> error, still locked
        await pg.fill("#lockInput", "0815")
        await pg.click("#lockForm button[type=submit]")
        await pg.wait_for_timeout(700)
        print("MISMATCH", await pg.evaluate("() => ({locked: document.body.classList.contains('auth-lock'), err: document.getElementById('lockErr').hidden ? null : document.getElementById('lockErr').innerText})"))
        await pg.screenshot(path=f"{SHOTS}/x01-lock-mismatch.png")

        # 3) correct -> video role, gating
        await pg.fill("#lockInput", "0817")
        await pg.click("#lockForm button[type=submit]")
        await pg.wait_for_timeout(1700)
        print("VIDEO-GATE", await pg.evaluate("""() => {
            const vis = s => { const e = document.querySelector(s); return e ? getComputedStyle(e).display !== 'none' : null; };
            return {
                role: window.__bpco.state.role, url: location.search, hash: location.hash,
                heroCta: vis('.hero-cta'), tabCta: vis('.tab-cta'), navNew: vis('.header-nav .ooh-only'),
                hdrNew: vis('.btn-header-new'), badge: getComputedStyle(document.getElementById('roleBadge')).display !== 'none'
            };
        }"""))

        # 4) team link opens lock with that role even when session exists
        await pg.goto(BASE + "?team=lead", wait_until="networkidle")
        await pg.wait_for_timeout(800)
        print("SESSION-DIFF-ROLE", await pg.evaluate("() => ({locked: document.body.classList.contains('auth-lock'), pressed: [...document.querySelectorAll('.role-tab')].map(b => b.getAttribute('data-role') + ':' + b.getAttribute('aria-pressed'))})"))

        # 5) +N chip overflow (client-side synthetic rows)
        await pg.fill("#lockInput", "0816")
        await pg.click("#lockForm button[type=submit]")
        await pg.wait_for_timeout(1600)
        print("PLUS-N", await pg.evaluate("""() => {
            const st = window.__bpco.state;
            const base = st.requests[0] || {part:'OOH1'};
            const mk = (i) => ({code:'TMP-'+i, part:'OOH1', advertiser:'임시'+i, status:'촬영 예정',
                campaignStart:'2026-12-01', campaignEnd:'2026-12-02', shootWish:'', deliveryWish:'',
                shootDate:'2026-12-15', actualDelivery:'2026-12-15', youtubeAvailable:'2026-12-15',
                work:'영상 제작', works:['영상 제작'], history:[], meta:{approvalStage:3}});
            const extra = [1,2,3].map(mk);
            st.requests = st.requests.concat(extra);
            window.__bpco.pickDay('2026-12-15');
            const cell = document.querySelector('.cal-cell[data-date="2026-12-15"]');
            const res = {chips: cell ? cell.querySelectorAll('.cal-ev').length : 0,
                         more: cell ? (cell.querySelector('.cal-more')||{}).innerText : null};
            st.requests = st.requests.filter(r => r.code.indexOf('TMP-') !== 0);
            window.__bpco.render();
            return res;
        }"""))
        await pg.evaluate("""() => {
            const st = window.__bpco.state;
            const mk = (i) => ({code:'TMP-'+i, part:'OOH1', advertiser:'임시'+i, status:'촬영 예정',
                campaignStart:'2026-12-01', campaignEnd:'2026-12-02', shootWish:'', deliveryWish:'',
                shootDate:'2026-12-15', actualDelivery:'2026-12-15', youtubeAvailable:'2026-12-15',
                work:'영상 제작', works:['영상 제작'], history:[], meta:{approvalStage:3}});
            window.__bpco.state.requests = window.__bpco.state.requests.concat([1,2,3].map(mk));
            window.__bpco.pickDay('2026-12-15');
        }""")
        await pg.wait_for_timeout(400)
        await pg.screenshot(path=f"{SHOTS}/x02-chip-overflow.png")
        await pg.evaluate("() => { window.__bpco.state.requests = window.__bpco.state.requests.filter(r => r.code.indexOf('TMP-') !== 0); window.__bpco.render(); }")

        # 6) mobile drawer + lightbox
        ctx2 = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        m = await ctx2.new_page()
        m.on("pageerror", lambda e: problems.append("mobile:" + str(e)))
        await m.goto(BASE, wait_until="networkidle")
        await m.wait_for_timeout(700)
        await m.fill("#lockInput", "0817")
        await m.click("#lockForm button[type=submit]")
        await m.wait_for_timeout(1800)
        # open the request that has a schedule image
        code = await m.evaluate("""() => { const r = window.__bpco.state.requests.find(x => x.scheduleImage); return r ? r.code : null; }""")
        print("IMG-CODE", code)
        if code:
            await m.evaluate("c => window.__bpco.open(c)", code)
            await m.wait_for_timeout(700)
            await m.screenshot(path=f"{SHOTS}/x03-mobile-drawer.png")
            await m.click('[data-act="img-view"]')
            await m.wait_for_timeout(700)
            await m.screenshot(path=f"{SHOTS}/x04-mobile-lightbox.png")
            await m.click('[data-act="modal-close"]')
            await m.wait_for_timeout(400)

        print("PROBLEMS", json.dumps(problems, ensure_ascii=False)[:1500])
        await b.close()

asyncio.run(main())
