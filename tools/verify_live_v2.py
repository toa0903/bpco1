#!/usr/bin/env python3
"""bpco1 v2 — live verification against GitHub Pages (read-only)."""
import asyncio, json, os

BASE = "https://toa0903.github.io/bpco1/"
OUT = "/workspace/work/bpco-verify-v2"
os.makedirs(OUT, exist_ok=True)

async def main():
    from playwright.async_api import async_playwright
    problems = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 1440, "height": 1000})
        pg = await ctx.new_page()
        pg.on("pageerror", lambda e: problems.append("pageerror:" + str(e)))
        pg.on("console", lambda m: problems.append("console:" + m.text) if m.type == "error" else None)

        resp = await pg.goto(BASE, wait_until="networkidle")
        await pg.wait_for_timeout(1500)
        print("HTTP", resp.status if resp else None)
        print("LOCK", await pg.evaluate("() => ({tabs: document.querySelectorAll('.role-tab').length, title: document.getElementById('lockTitle').innerText})"))
        await pg.screenshot(path=f"{OUT}/live-01-lock.png")

        # OOH role
        await pg.fill("#lockInput", "0815")
        await pg.click("#lockForm button[type=submit]")
        await pg.wait_for_timeout(2500)
        print("OOH", await pg.evaluate("""() => ({
            role: window.__bpco.state.role, badge: document.getElementById('roleBadge').innerText.trim(),
            url: location.href, cards: document.querySelectorAll('.req-card').length,
            sync: document.getElementById('syncNote').innerText.trim(),
            summary: [...document.querySelectorAll('#summary .cell .v')].map(e => e.innerText.trim()),
            sw: !!navigator.serviceWorker.controller
        })"""))
        await pg.screenshot(path=f"{OUT}/live-02-ooh-list.png")

        await pg.click(".req-card")
        await pg.wait_for_timeout(700)
        print("DRAWER", await pg.evaluate("""() => ({
            name: document.querySelector('.drawer-name')?.innerText,
            steps: [...document.querySelectorAll('.stepper .stp .lb')].map(e => e.innerText),
            actions: [...document.querySelectorAll('.actions-grid .btn, .actions-grid .perm-note')].map(e => e.innerText.trim())
        })"""))
        await pg.screenshot(path=f"{OUT}/live-03-drawer.png")
        await pg.evaluate("() => window.__bpco.close()")
        await pg.wait_for_timeout(400)

        # calendar + timetable
        await pg.evaluate("() => { window.__bpco.state.cal.y = 2026; window.__bpco.state.cal.m = 11; window.__bpco.pickDay('2026-12-10'); }")
        await pg.wait_for_timeout(600)
        await pg.screenshot(path=f"{OUT}/live-04-calendar-dec.png")
        print("CAL", await pg.evaluate("() => ({chips: document.querySelectorAll('.cal-ev').length, more: document.querySelectorAll('.cal-more').length, sample: [...document.querySelectorAll('.cal-ev')].slice(0,3).map(e=>e.innerText)})"))
        await pg.click('[data-act="cal-view"][data-v="tt"]')
        await pg.wait_for_timeout(900)
        await pg.screenshot(path=f"{OUT}/live-05-timetable.png")
        print("TT", await pg.evaluate("() => ({blocks: [...document.querySelectorAll('.tt-block')].map(e=>e.innerText.replace('\\n',' ')), rows: document.querySelectorAll('.tt-row').length})"))

        # team links
        await pg.click("#roleBadge")
        await pg.wait_for_timeout(600)
        print("LINKS", await pg.evaluate("() => [...document.querySelectorAll('.tlink')].map(e => e.innerText.replace(/\\n/g,' | '))"))
        await pg.screenshot(path=f"{OUT}/live-06-teamlinks.png")
        await pg.click('[data-act="modal-close"]')

        # lead link + gating
        ctx2 = await b.new_context(viewport={"width": 1440, "height": 1000})
        p2 = await ctx2.new_page()
        p2.on("pageerror", lambda e: problems.append("pageerror2:" + str(e)))
        await p2.goto(BASE + "?team=lead", wait_until="networkidle")
        await p2.wait_for_timeout(1200)
        print("LEAD-LINK", await p2.evaluate("() => [...document.querySelectorAll('.role-tab')].map(b => b.getAttribute('data-role') + ':' + b.getAttribute('aria-pressed'))"))
        await p2.screenshot(path=f"{OUT}/live-07-lead-link.png")

        # mobile 390
        ctx3 = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        m = await ctx3.new_page()
        m.on("pageerror", lambda e: problems.append("mobile:" + str(e)))
        await m.goto(BASE + "?team=video", wait_until="networkidle")
        await m.wait_for_timeout(1200)
        await m.fill("#lockInput", "0817")
        await m.click("#lockForm button[type=submit]")
        await m.wait_for_timeout(2500)
        await m.screenshot(path=f"{OUT}/live-08-mobile-list.png")
        await m.click('.tab[data-v="cal"]')
        await m.wait_for_timeout(800)
        await m.evaluate("() => { window.__bpco.state.cal.y=2026; window.__bpco.state.cal.m=11; window.__bpco.pickDay('2026-12-10'); }")
        await m.wait_for_timeout(700)
        await m.screenshot(path=f"{OUT}/live-09-mobile-calendar.png", full_page=True)
        await m.click('[data-act="cal-view"][data-v="tt"]')
        await m.wait_for_timeout(900)
        await m.screenshot(path=f"{OUT}/live-10-mobile-timetable.png", full_page=True)
        print("MOBILE", await m.evaluate("() => ({w: document.documentElement.scrollWidth, overflow: document.documentElement.scrollWidth > 391, blocks: document.querySelectorAll('.tt-block').length, badge: document.getElementById('roleBadge').innerText.trim()})"))

        await b.close()
    print("PROBLEMS", json.dumps(problems, ensure_ascii=False)[:1200])

asyncio.run(main())
