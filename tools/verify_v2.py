#!/usr/bin/env python3
"""bpco1 v2 — local verification (desktop 1440 / mobile 390, 3 roles, 3-step approval, form, calendar, timetable).

Usage: python3 tools/verify_v2.py [smoke|full]
Serves this folder in-process and drives Chromium via Playwright.
Screenshots -> tools/shots-v2/
"""
import asyncio, json, os, sys, threading, functools, http.server, socketserver, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "tools", "shots-v2")
PORT = 8801
SUPA = "https://ppnlmuemvylzzhrwdiyz.supabase.co"
KEY = None
for line in open("/workspace/work/bpco-ooh-supabase-credentials.txt", encoding="utf-8"):
    if line.startswith("eyJ"):
        KEY = line.strip()
        break
HEADERS = {"apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json"}

def rest(path, method="GET", body=None, prefer=None):
    h = dict(HEADERS)
    if prefer:
        h["Prefer"] = prefer
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(SUPA + path, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw.strip() else None

def start_server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd

BASE = f"http://127.0.0.1:{PORT}/index.html"

async def click(page, sel, wait=500, timeout=5000):
    """Click, tolerating Playwright retries that land on a re-rendered node."""
    try:
        await page.click(sel, timeout=timeout)
    except Exception as e:
        print("CLICK-WARN", sel, str(e).split("\n")[0][:120])
    await page.wait_for_timeout(wait)

async def submit_modal(page, form_sel, wait=1500):
    """Submit a modal form and settle (closes a drawer if a retry opened one)."""
    try:
        await page.click(form_sel, timeout=5000)
    except Exception as e:
        print("SUBMIT-WARN", str(e).split("\n")[0][:120])
    await page.wait_for_timeout(wait)
    try:
        await page.wait_for_function("() => window.__bpco.sync.pending === 0 && !window.__bpco.sync.loading", timeout=8000)
    except Exception:
        pass
    await page.wait_for_timeout(900)
    state = await page.evaluate("""() => ({
        modal: !document.getElementById('overlay').hidden,
        openId: window.__bpco.state.openId
    })""")
    if state["modal"]:
        raise RuntimeError("modal still open after submit: " + str(state))
    if state["openId"]:
        await page.evaluate("() => window.__bpco.close()")
        await page.wait_for_timeout(250)
    return state

async def login(page, pwd, url=None):
    if url:
        await page.goto(url, wait_until="networkidle")
        await page.wait_for_timeout(700)
    await page.fill("#lockInput", pwd)
    try:
        await page.click("#lockForm button[type=submit]", timeout=4000)
    except Exception:
        pass
    await page.wait_for_timeout(1700)

async def role_switch(page, pwd):
    await click(page, "#roleSwitchBtn", 700)
    await login(page, pwd)

async def main():
    phase = sys.argv[1] if len(sys.argv) > 1 else "full"
    os.makedirs(SHOTS, exist_ok=True)
    start_server()
    from playwright.async_api import async_playwright

    problems = []
    results = {}

    # ---- pre-clean test rows (keep BPCO-26-001) ----
    if phase != "smoke":
        rows = rest("/rest/v1/requests?select=code,advertiser")
        extra = [r["code"] for r in rows if r["code"] != "BPCO-26-001"]
        if extra:
            rest("/rest/v1/requests?code=in.(" + ",".join(extra) + ")", method="DELETE")
        rows = rest("/rest/v1/requests?select=code,advertiser")
        print("PRE-CLEAN rows:", json.dumps(rows, ensure_ascii=False))

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ctx = await browser.new_context(viewport={"width": 1440, "height": 1000})
        page = await ctx.new_page()
        page.on("console", lambda m: problems.append(("console:" + m.type, m.text)) if m.type == "error" else None)
        page.on("pageerror", lambda e: problems.append(("pageerror", str(e))))

        await page.goto(BASE, wait_until="networkidle")
        await page.wait_for_timeout(600)
        await page.screenshot(path=f"{SHOTS}/d01-lock.png")
        results["lock"] = await page.evaluate("() => ({locked: document.body.classList.contains('auth-lock'), tabs: document.querySelectorAll('.role-tab').length})")
        print("LOCK", json.dumps(results["lock"], ensure_ascii=False))

        if phase == "smoke":
            await browser.close()
            print("PROBLEMS", problems)
            return

        # ---- 1) OOH team (0815) ----
        await login(page, "0815")
        results["ooh"] = await page.evaluate("""() => ({
            role: window.__bpco.state.role,
            badge: document.getElementById('roleBadge').innerText.trim(),
            url: location.search,
            cards: document.querySelectorAll('.req-card').length,
            heroNew: !!document.querySelector('.hero-cta .btn'),
            summary: [...document.querySelectorAll('#summary .cell')].map(e => e.innerText.replace('\\n',' '))
        })""")
        print("OOH", json.dumps(results["ooh"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d02-ooh-list.png")

        # existing row drawer
        await click(page, ".req-card", 700)
        results["existing"] = await page.evaluate("""() => ({
            name: document.querySelector('.drawer-name')?.innerText,
            steps: [...document.querySelectorAll('.stepper .stp')].map(e => e.className),
            actions: [...document.querySelectorAll('.actions-grid .btn, .actions-grid .perm-note')].map(e => e.innerText.trim())
        })""")
        print("OOH-DRAWER", json.dumps(results["existing"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d03-ooh-drawer.png")
        await click(page, ".drawer .icon-btn", 400)

        # ---- 2) create request (촬영 희망일 · 단일 선택 · 세부 목적 · 편성표) ----
        await click(page, ".hero-cta .btn", 600)
        results["form"] = await page.evaluate("""() => ({
            workType: document.querySelector('#workSet input')?.type,
            works: [...document.querySelectorAll('#workSet .face')].map(e => e.innerText),
            shootWishAboveWish: (() => {
                const a = document.getElementById('fShootWish'), b = document.getElementById('fWish');
                return a.getBoundingClientRect().top < b.getBoundingClientRect().top;
            })()
        })""")
        print("FORM", json.dumps(results["form"], ensure_ascii=False))
        await page.fill("#fAdvertiser", "검증테스트A")
        await click(page, "#c_part_OOH1 ~ .face", 200)
        await page.fill("#fStart", "2026-12-01")
        await page.fill("#fEnd", "2026-12-20")
        await click(page, "#c_work_사진촬영보정 ~ .face", 350)
        results["details"] = await page.evaluate("() => [...document.querySelectorAll('#detailWrap .face')].map(e => e.innerText)")
        print("DETAILS", json.dumps(results["details"], ensure_ascii=False))
        await click(page, "#detailWrap .fchip:nth-child(2) .face", 200)
        await page.fill("#fShootWish", "2026-12-05")
        await page.fill("#fShootWishStart", "10:00")
        await page.fill("#fShootWishEnd", "13:00")
        await page.fill("#fWish", "2026-12-15")
        await page.set_input_files("#fImgFile", os.path.join(ROOT, "tools", "sample-schedule.png"))
        await page.wait_for_timeout(1400)
        await page.screenshot(path=f"{SHOTS}/d04-form-filled.png")
        results["attach"] = await page.evaluate("() => ({img: !!document.querySelector('.att-prev'), size: document.querySelector('.att-meta .num')?.innerText})")
        print("ATTACH", json.dumps(results["attach"], ensure_ascii=False))
        await submit_modal(page, 'button[form="reqForm"]', 2000)
        results["created"] = await page.evaluate("""() => {
            const r = window.__bpco.state.requests.find(x => x.advertiser === '검증테스트A');
            return r ? {code: r.code, status: r.status, stage: r.approvalStage, shootWish: r.shootWish,
                        work: r.work, detail: r.workDetail, imgKB: Math.round((r.scheduleImage||'').length/1024)} : null;
        }""")
        print("CREATED", json.dumps(results["created"], ensure_ascii=False))
        code_a = results["created"]["code"]

        # ---- 3) team leader (0816) : 1차 승인 ----
        await role_switch(page, "0816")
        results["lead"] = await page.evaluate("() => ({role: window.__bpco.state.role, badge: document.getElementById('roleBadge').innerText.trim(), heroNew: !!document.querySelector('.hero-cta .btn')})")
        print("LEAD", json.dumps(results["lead"], ensure_ascii=False))
        await page.evaluate("c => window.__bpco.open(c)", code_a)
        await page.wait_for_timeout(500)
        results["leadActions"] = await page.evaluate("() => [...document.querySelectorAll('.actions-grid .btn')].map(e => e.innerText.trim())")
        print("LEAD-ACTIONS", json.dumps(results["leadActions"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d05-lead-drawer.png")
        await click(page, '[data-act="lead-approve"]', 600)
        await page.screenshot(path=f"{SHOTS}/d06-lead-approve.png")
        await submit_modal(page, 'button[form="leadForm"]', 1600)
        results["afterLead"] = await page.evaluate("c => { const r = window.__bpco.state.requests.find(x => x.code === c); return {status: r.status, stage: r.approvalStage}; }", code_a)
        print("AFTER-LEAD", json.dumps(results["afterLead"], ensure_ascii=False))

        # lead must not be able to final-approve
        await page.evaluate("c => window.__bpco.open(c)", code_a)
        await page.wait_for_timeout(400)
        results["leadActionsStage2"] = await page.evaluate("() => [...document.querySelectorAll('.actions-grid .btn, .actions-grid .perm-note')].map(e => e.innerText.trim())")
        print("LEAD-STAGE2", json.dumps(results["leadActionsStage2"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d07-lead-stage2.png")
        await page.evaluate("() => window.__bpco.close()")
        await page.wait_for_timeout(300)

        # ---- 4) video team (0817) : 최종 승인 · 편성표 라이트박스 ----
        await role_switch(page, "0817")
        results["video"] = await page.evaluate("() => ({role: window.__bpco.state.role, badge: document.getElementById('roleBadge').innerText.trim(), heroNew: !!document.querySelector('.hero-cta .btn'), tabCta: document.getElementById('tabCta').hidden})")
        print("VIDEO", json.dumps(results["video"], ensure_ascii=False))
        await page.evaluate("c => window.__bpco.open(c)", code_a)
        await page.wait_for_timeout(500)
        results["videoActions"] = await page.evaluate("() => [...document.querySelectorAll('.actions-grid .btn')].map(e => e.innerText.trim())")
        results["thumb"] = await page.evaluate("() => !!document.querySelector('.img-thumb')")
        print("VIDEO-DRAWER", json.dumps(results["videoActions"], ensure_ascii=False), results["thumb"])
        await page.screenshot(path=f"{SHOTS}/d08-video-drawer.png")
        await click(page, '[data-act="img-view"]', 700)
        await page.screenshot(path=f"{SHOTS}/d09-lightbox.png")
        await click(page, '[data-act="modal-close"]', 300)
        await click(page, '[data-act="final-approve"]', 700)
        await page.fill("#fnShoot", "2026-12-05")
        await page.fill("#fnShootStart", "10:00")
        await page.fill("#fnShootEnd", "12:00")
        await page.fill("#fnActual", "2026-12-14")
        await page.fill("#fnYt", "2026-12-18")
        await page.screenshot(path=f"{SHOTS}/d10-final-approve.png")
        await submit_modal(page, 'button[form="finalForm"]', 1800)
        results["afterFinal"] = await page.evaluate("c => { const r = window.__bpco.state.requests.find(x => x.code === c); return {status: r.status, stage: r.approvalStage, shoot: r.shootDate, time: r.shootTime}; }", code_a)
        print("AFTER-FINAL", json.dumps(results["afterFinal"], ensure_ascii=False))
        await page.evaluate("c => window.__bpco.open(c)", code_a)
        await page.wait_for_timeout(400)
        results["finalSteps"] = await page.evaluate("() => [...document.querySelectorAll('.stepper .stp')].map(e => e.className)")
        await page.screenshot(path=f"{SHOTS}/d11-final-drawer.png")
        await page.evaluate("() => window.__bpco.close()")
        await page.wait_for_timeout(300)

        # ---- 5) calendar chips + day detail + timetable ----
        results["cal"] = await page.evaluate("""() => ({
            chips: document.querySelectorAll('.cal-ev').length,
            samples: [...document.querySelectorAll('.cal-ev')].slice(0, 5).map(e => e.innerText),
            more: document.querySelectorAll('.cal-more').length
        })""")
        print("CAL", json.dumps(results["cal"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d12-calendar.png")
        await page.evaluate("() => window.__bpco.pickDay('2026-12-05')")
        await page.wait_for_timeout(500)
        results["day"] = await page.evaluate("() => ({items: document.querySelectorAll('.day-item').length, text: (document.querySelector('.day-detail')||{}).innerText?.slice(0,240)})")
        print("DAY", json.dumps(results["day"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d13-day-detail.png")
        await click(page, '[data-act="cal-view"][data-v="tt"]', 900)
        results["tt"] = await page.evaluate("""() => ({
            blocks: [...document.querySelectorAll('.tt-block')].map(e => e.innerText.replace('\\n', ' ')),
            rows: document.querySelectorAll('.tt-row').length,
            width: Math.round(document.querySelector('.tt').getBoundingClientRect().width)
        })""")
        print("TT", json.dumps(results["tt"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d14-timetable.png", full_page=True)

        # ---- 6) team links ----
        await click(page, "#roleBadge", 600)
        results["links"] = await page.evaluate("() => [...document.querySelectorAll('.tlink')].map(e => e.innerText.replace(/\\n/g, ' | '))")
        print("TEAMLINKS", json.dumps(results["links"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d15-teamlinks.png")
        await click(page, '[data-act="modal-close"]', 300)

        # ---- 7) reject flow (lead) then edit/resubmit (ooh) ----
        await role_switch(page, "0815")
        await click(page, ".hero-cta .btn", 600)
        await page.fill("#fAdvertiser", "검증테스트B")
        await click(page, "#c_part_OOH2 ~ .face", 200)
        await page.fill("#fStart", "2026-12-02")
        await page.fill("#fEnd", "2026-12-21")
        await click(page, "#c_work_영상제작 ~ .face", 350)
        await click(page, "#detailWrap .fchip:nth-child(3) .face", 200)
        await page.fill("#fShootWish", "2026-12-08")
        await page.fill("#fWish", "2026-12-16")
        await submit_modal(page, 'button[form="reqForm"]', 1800)
        code_b = await page.evaluate("""() => { const r = window.__bpco.state.requests.find(x => x.advertiser === '검증테스트B'); return r ? r.code : null; }""")
        print("CREATED-B", code_b)

        await role_switch(page, "0816")
        await page.evaluate("c => window.__bpco.open(c)", code_b)
        await page.wait_for_timeout(400)
        await click(page, '[data-act="reject"]', 600)
        await page.fill("#rjReason", "촬영 희망일이 캠페인 준비 일정과 맞지 않습니다. 12/10 이후로 조정해 재상신해 주세요.")
        await page.screenshot(path=f"{SHOTS}/d16-reject.png")
        await submit_modal(page, 'button[form="rejForm"]', 1600)
        results["afterReject"] = await page.evaluate("c => { const r = window.__bpco.state.requests.find(x => x.code === c); return {status: r.status, rejected: r.meta.rejected}; }", code_b)
        print("AFTER-REJECT", json.dumps(results["afterReject"], ensure_ascii=False))

        await role_switch(page, "0815")
        await page.evaluate("c => window.__bpco.open(c)", code_b)
        await page.wait_for_timeout(500)
        results["oohRejected"] = await page.evaluate("() => ({steps: [...document.querySelectorAll('.stepper .stp')].map(e => e.className), actions: [...document.querySelectorAll('.actions-grid .btn, .actions-grid .perm-note')].map(e => e.innerText.trim()), rej: document.querySelector('.rej-box')?.innerText.slice(0,80)})")
        print("OOH-REJECTED", json.dumps(results["oohRejected"], ensure_ascii=False))
        await page.screenshot(path=f"{SHOTS}/d17-ooh-rejected.png")
        await click(page, '[data-act="edit"]', 700)
        await page.fill("#fShootWish", "2026-12-11")
        await page.screenshot(path=f"{SHOTS}/d18-edit-form.png")
        await submit_modal(page, 'button[form="reqForm"]', 1800)
        results["afterResubmit"] = await page.evaluate("c => { const r = window.__bpco.state.requests.find(x => x.code === c); return {status: r.status, stage: r.approvalStage, shootWish: r.shootWish, rejected: r.meta.rejected}; }", code_b)
        print("AFTER-RESUBMIT", json.dumps(results["afterResubmit"], ensure_ascii=False))

        # ---- 8) mobile 390 ----
        ctx2 = await browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        m = await ctx2.new_page()
        m.on("pageerror", lambda e: problems.append(("mobile pageerror", str(e))))
        await m.goto(BASE + "?team=video", wait_until="networkidle")
        await m.wait_for_timeout(900)
        await m.screenshot(path=f"{SHOTS}/m01-lock-link.png")
        results["mobileLock"] = await m.evaluate("() => [...document.querySelectorAll('.role-tab')].map(b => b.getAttribute('data-role') + ':' + b.getAttribute('aria-pressed'))")
        print("MOBILE-LOCK", json.dumps(results["mobileLock"], ensure_ascii=False))
        await m.fill("#lockInput", "0817")
        try:
            await m.click("#lockForm button[type=submit]", timeout=4000)
        except Exception:
            pass
        await m.wait_for_timeout(1900)
        await m.screenshot(path=f"{SHOTS}/m02-list.png")
        await m.click('.tab[data-v="cal"]')
        await m.wait_for_timeout(800)
        await m.screenshot(path=f"{SHOTS}/m03-calendar.png", full_page=True)
        await m.evaluate("() => window.__bpco.pickDay('2026-12-05')")
        await m.wait_for_timeout(600)
        await m.screenshot(path=f"{SHOTS}/m04-day.png", full_page=True)
        await m.click('[data-act="cal-view"][data-v="tt"]')
        await m.wait_for_timeout(900)
        await m.screenshot(path=f"{SHOTS}/m05-timetable.png", full_page=True)
        results["mobile"] = await m.evaluate("""() => ({
            chips: [...document.querySelectorAll('.cal-ev')].slice(0, 4).map(e => e.innerText),
            ttWidth: Math.round((document.querySelector('.tt')||{getBoundingClientRect:()=>({width:0})}).getBoundingClientRect().width),
            blocks: document.querySelectorAll('.tt-block').length,
            hOverflow: document.documentElement.scrollWidth > 391,
            bodyW: document.documentElement.scrollWidth
        })""")
        print("MOBILE", json.dumps(results["mobile"], ensure_ascii=False))

        await browser.close()

    # ---- post-clean test rows (keep BPCO-26-001) ----
    rows = rest("/rest/v1/requests?select=code")
    extra = [r["code"] for r in rows if r["code"] != "BPCO-26-001"]
    if extra:
        rest("/rest/v1/requests?code=in.(" + ",".join(extra) + ")", method="DELETE")
    print("POST-CLEAN rows:", json.dumps(rest("/rest/v1/requests?select=code,advertiser"), ensure_ascii=False))

    print("PROBLEMS", json.dumps(problems, ensure_ascii=False)[:2500])
    print("CODES", code_a, code_b)

if __name__ == "__main__":
    asyncio.run(main())
