#!/usr/bin/env python3
"""bpco1 v3 — 복수 장소·기간 / 복수 촬영 희망일 / 복수 작업 검증.

Usage:
  python3 tools/verify_v3.py local    # 로컬 폴더를 서빙해서 검증 (DB는 라이브)
  python3 tools/verify_v3.py live     # https://toa0903.github.io/bpco1/ 검증
  python3 tools/verify_v3.py clean    # 검증용으로 만든 행만 삭제

푸시(Cloudflare worker) 요청은 가로채서 막는다 — 실제 팀원에게 알림이 가지 않도록.
"""
import asyncio, json, os, sys, threading, functools, http.server, socketserver, urllib.request, urllib.parse, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = "/workspace/work/bpco1-multi-verify"
PORT = 8803
SUPA = "https://ppnlmuemvylzzhrwdiyz.supabase.co"
CRED = "/workspace/work/bpco-ooh-supabase-credentials.txt"
KEY = [l.strip() for l in open(CRED, encoding="utf-8") if l.startswith("eyJ")][0]
H = {"apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json"}
TEST_ADV = "검증용 테스트(삭제예정)"

def rest(path, method="GET", body=None, prefer=None):
    h = dict(H)
    if prefer: h["Prefer"] = prefer
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(SUPA + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as e:
        raise RuntimeError("%s %s -> %s %s" % (method, path, e.code, e.read().decode()[:400]))

def start_server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd

LOCAL = "http://127.0.0.1:%d/index.html" % PORT
LIVE = "https://toa0903.github.io/bpco1/"

def log(*a): print(*a, flush=True)

def snap(name):
    os.makedirs(SHOTS, exist_ok=True)
    return os.path.join(SHOTS, name)

async def block_push(ctx):
    await ctx.route("https://bpco1-push.toa0903.workers.dev/**", lambda route: route.abort())

async def login(page, base):
    await page.goto(base, wait_until="domcontentloaded")
    await page.wait_for_selector("#lockInput", state="visible", timeout=20000)
    await page.fill("#lockInput", "0815")
    await page.press("#lockInput", "Enter")
    await page.wait_for_selector(".req-card, .empty", timeout=25000)

async def check(page, label, errs):
    if errs:
        raise AssertionError("%s — 페이지 JS 오류: %r" % (label, errs[:3]))

async def fill_test_request(page):
    await page.click("[data-act='new-request']")
    await page.wait_for_selector("#reqForm", timeout=10000)

    await page.click("#reqForm input[name='part'][value='OOH1']", force=True)
    await page.fill("#fAdvertiser", TEST_ADV)
    await page.fill("#fNote", "복수 장소·기간 / 복수 작업 검증용 자동 등록 (확인 후 삭제)")

    # 장소·기간 1
    s = page.locator("#placeSets .mset").nth(0)
    await s.locator(".mset-place").fill("서울 성수 · 디지털 사이니지")
    await s.locator(".mset-start").fill("2026-12-10")
    await s.locator(".mset-end").fill("2026-12-20")
    # 장소·기간 2
    await page.click("[data-act='place-add']")
    s2 = page.locator("#placeSets .mset").nth(1)
    await s2.locator(".mset-place").fill("서울 강남 · 미디어폴")
    await s2.locator(".mset-start").fill("2026-12-15")
    await s2.locator(".mset-end").fill("2026-12-31")

    # 요청 작업 2개
    await page.click("#workSet input[value='사진 촬영/보정']", force=True)
    await page.click("#workSet input[value='영상 제작']", force=True)
    # 세부 목적 (작업별 그룹에서 2개)
    await page.wait_for_selector("#detailWrap input[value='콘텐츠 사진 촬영/보정']", timeout=5000)
    await page.click("#detailWrap input[value='콘텐츠 사진 촬영/보정']", force=True)
    await page.click("#detailWrap input[value='리캡 영상 제작']", force=True)

    # 촬영 희망일 2개
    w1 = page.locator("#wishRows .mset").nth(0)
    await w1.locator(".wish-date").fill("2026-12-11")
    await w1.locator(".wish-start").fill("09:00")
    await w1.locator(".wish-end").fill("12:00")
    await page.click("[data-act='wish-add']")
    w2 = page.locator("#wishRows .mset").nth(1)
    await w2.locator(".wish-date").fill("2026-12-18")
    await w2.locator(".wish-start").fill("14:00")
    await w2.locator(".wish-end").fill("16:00")

    await page.fill("#fWish", "2026-12-28")

async def main(mode):
    from playwright.async_api import async_playwright

    base = LOCAL if mode == "local" else LIVE
    httpd = start_server() if mode == "local" else None

    created = None
    report = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        # ---------- desktop 1440 ----------
        ctx = await browser.new_context(viewport={"width": 1440, "height": 900})
        await block_push(ctx)
        page = await ctx.new_page()
        derrs = []
        page.on("pageerror", lambda e: derrs.append(str(e)))
        page.on("console", lambda m: log("  [console.%s] %s" % (m.type, m.text)) if m.type == "error" else None)

        await login(page, base)
        log("desktop: 로그인 완료 · 목록", )
        log("  목록 카드 수:", await page.locator(".req-card").count())
        await page.screenshot(path=snap("v3-d01-list-1440.png"), full_page=False)

        await fill_test_request(page)
        await page.screenshot(path=snap("v3-d02-form-1440.png"), full_page=False)

        # 세트 삭제 버튼은 2개 이상일 때 노출
        del_visible = await page.locator("#placeSets .mset-del:not([hidden])").count()
        log("  세트 삭제 버튼 노출:", del_visible)
        assert del_visible == 2, "세트 2개일 때 삭제 버튼이 2개여야 합니다 (실제 %d)" % del_visible

        await page.click("button[form='reqForm']")
        await page.wait_for_selector("#reqForm", state="detached", timeout=20000)
        await page.wait_for_timeout(1200)

        rows = rest("/rest/v1/requests?select=code,advertiser,place,campaign_start,campaign_end,works,history&advertiser=eq." + urllib.parse.quote(TEST_ADV))
        assert rows, "등록된 테스트 행을 DB에서 찾지 못했습니다"
        created = rows[0]
        meta = [h for h in created["history"] if h.get("type") == "__meta"][-1]["data"]
        log("DB 저장:", json.dumps({k: created[k] for k in ("code", "place", "campaign_start", "campaign_end", "works")}, ensure_ascii=False))
        log("meta:", json.dumps({k: meta.get(k) for k in ("placeSets", "shootWishes", "workDetails", "workDetail")}, ensure_ascii=False))
        assert len(meta["placeSets"]) == 2, meta["placeSets"]
        assert len(meta["shootWishes"]) == 2, meta["shootWishes"]
        assert len(meta["workDetails"]) == 2, meta["workDetails"]
        assert created["campaign_start"] == "2026-12-10" and created["campaign_end"] == "2026-12-31", "기간 대표값(min~max) 불일치"
        assert sorted(created["works"]) == sorted(["사진 촬영/보정", "영상 제작"]), created["works"]
        assert created["place"] == "서울 성수 외 1곳", created["place"]

        card = page.locator(".req-card", has_text=TEST_ADV).first
        await card.scroll_into_view_if_needed()
        card_text = await card.inner_text()
        log("카드:", card_text.replace("\n", " | "))
        assert "서울 성수 외 1곳" in card_text
        assert "12.11 외 1" in card_text, card_text
        await page.screenshot(path=snap("v3-d03-list-multi-1440.png"))

        # 상세
        await card.click()
        await page.wait_for_selector("#drawerName", timeout=8000)
        drawer = await page.locator("#drawer").inner_text()
        log("상세:", drawer[:600].replace("\n", " | "))
        for must in ["사진 촬영/보정 · 영상 제작", "콘텐츠 사진 촬영/보정 · 리캡 영상 제작",
                     "서울 성수", "서울 강남", "2026.12.11", "2026.12.18", "09:00–12:00", "14:00–16:00"]:
            assert must in drawer, "상세에 '%s' 없음" % must
        await page.screenshot(path=snap("v3-d04-detail-1440.png"))

        # 수정 화면 복원
        await page.click("#drawer [data-act='edit']")
        await page.wait_for_selector("#reqForm", timeout=8000)
        sets_n = await page.locator("#placeSets .mset").count()
        wish_n = await page.locator("#wishRows .mset").count()
        works_n = await page.locator("#workSet input:checked").count()
        det_n = await page.locator("#detailWrap input[name='workDetail']:checked").count()
        vals = {
            "sets": [await page.locator("#placeSets .mset").nth(i).locator(".mset-place").input_value() for i in range(sets_n)],
            "works": await page.locator("#workSet input:checked").evaluate_all("els=>els.map(e=>e.value)"),
            "details": await page.locator("#detailWrap input:checked").evaluate_all("els=>els.map(e=>e.value)"),
            "wishes": [await page.locator("#wishRows .mset").nth(i).locator(".wish-date").input_value() for i in range(wish_n)],
        }
        log("수정 복원:", json.dumps(vals, ensure_ascii=False))
        assert sets_n == 2 and wish_n == 2 and works_n == 2 and det_n == 2, (sets_n, wish_n, works_n, det_n)
        assert vals["wishes"] == ["2026-12-11", "2026-12-18"], vals["wishes"]
        await page.screenshot(path=snap("v3-d05-edit-1440.png"))
        await page.click("[data-act='modal-close']")
        await page.wait_for_selector("#reqForm", state="detached", timeout=8000)

        # 기존 단일 포맷(레거시) 행 수정 복원 확인 — 저장하지 않고 닫는다
        legacy = rest("/rest/v1/requests?select=code,advertiser&code=eq.BPCO-26-002")[0]
        await page.click("[data-act='close-drawer']")
        await page.wait_for_timeout(400)
        leg_card = page.locator(".req-card", has_text=legacy["advertiser"]).first
        await leg_card.click()
        await page.wait_for_selector("#drawerName", timeout=8000)
        leg_drawer = await page.locator("#drawer").inner_text()
        log("레거시 상세:", leg_drawer[:300].replace("\n", " | "))
        await page.screenshot(path=snap("v3-d06-legacy-detail-1440.png"))
        await page.click("#drawer [data-act='edit']")
        await page.wait_for_selector("#reqForm", timeout=8000)
        leg_sets = await page.locator("#placeSets .mset").count()
        leg_place = await page.locator("#placeSets .mset-place").first.input_value()
        leg_start = await page.locator("#placeSets .mset-start").first.input_value()
        leg_works = await page.locator("#workSet input:checked").evaluate_all("els=>els.map(e=>e.value)")
        log("레거시 수정 복원: sets=%d place=%s start=%s works=%s" % (leg_sets, leg_place, leg_start, leg_works))
        assert leg_sets == 1, "레거시 단일 행은 1세트로 읽혀야 합니다"
        assert leg_place, "레거시 장소가 복원되어야 합니다"
        await page.screenshot(path=snap("v3-d07-legacy-edit-1440.png"))
        await page.click("[data-act='modal-close']")
        await page.wait_for_selector("#reqForm", state="detached", timeout=8000)
        await page.click("[data-act='close-drawer']")

        # 캘린더
        await page.click("[data-act='view'][data-v='cal']")
        await page.wait_for_selector(".cal-grid", timeout=8000)
        await page.wait_for_timeout(400)
        cal_txt = await page.locator(".cal-grid").inner_text()
        d10 = await page.locator(".cal-cell[data-date='2026-12-10']").inner_text()
        d16 = await page.locator(".cal-cell[data-date='2026-12-16']").inner_text()
        d25 = await page.locator(".cal-cell[data-date='2026-12-25']").inner_text()
        d11 = await page.locator(".cal-cell[data-date='2026-12-11']").inner_text()
        d18 = await page.locator(".cal-cell[data-date='2026-12-18']").inner_text()
        log("캘린더 12/10:", d10.replace("\n", "|"), "12/16:", d16.replace("\n", "|"), "12/25:", d25.replace("\n", "|"))
        assert "캠페인" in d10 or "테스트" in d10, d10
        assert TEST_ADV in d11, d11
        assert TEST_ADV in d18, d18
        await page.click(".cal-cell[data-date='2026-12-18']")
        await page.wait_for_timeout(300)
        await page.screenshot(path=snap("v3-d08-calendar-1440.png"))

        # 타임테이블
        await page.click("[data-act='cal-view'][data-v='tt']")
        await page.wait_for_selector("#ttDateInput", timeout=8000)
        await page.fill("#ttDateInput", "2026-12-18")
        await page.dispatch_event("#ttDateInput", "change")
        await page.wait_for_timeout(600)
        tt = await page.locator(".tt").inner_text()
        log("타임테이블 12/18:", tt[:300].replace("\n", " | "))
        assert "14:00–16:00" in tt, tt
        assert TEST_ADV in tt
        await page.screenshot(path=snap("v3-d09-timetable-1440.png"))

        await page.click("[data-act='cal-view'][data-v='month']")
        await page.click("[data-act='view'][data-v='list']")
        await check(page, "desktop", derrs)

        # ---------- mobile 390 ----------
        mctx = await browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                         has_touch=True, device_scale_factor=3,
                                         user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
        await block_push(mctx)
        mp = await mctx.new_page()
        merrs = []
        mp.on("pageerror", lambda e: merrs.append(str(e)))
        await login(mp, base)
        await mp.wait_for_timeout(800)
        await mp.screenshot(path=snap("v3-m01-list-390.png"))
        mcard = mp.locator(".req-card", has_text=TEST_ADV).first
        await mcard.scroll_into_view_if_needed()
        await mcard.click()
        await mp.wait_for_selector("#drawerName", timeout=8000)
        await mp.wait_for_timeout(500)
        await mp.screenshot(path=snap("v3-m02-detail-390.png"))
        mdrawer = await mp.locator("#drawer").inner_text()
        assert "서울 강남" in mdrawer and "2026.12.18" in mdrawer, mdrawer[:400]
        await mp.click("[data-act='close-drawer']")
        await mp.click("[data-act='new-request']")
        await mp.wait_for_selector("#reqForm", timeout=8000)
        await mp.wait_for_timeout(400)
        await mp.screenshot(path=snap("v3-m03-form-390.png"), full_page=False)
        # 모바일 폼에서도 세트 추가 동작
        await mp.click("[data-act='place-add']")
        await mp.wait_for_timeout(200)
        msets = await mp.locator("#placeSets .mset").count()
        log("모바일 세트 행:", msets)
        assert msets == 2
        await mp.locator("#placeSets .mset").nth(1).screenshot(path=snap("v3-m04-set-row-390.png"))
        await mp.click("[data-act='modal-close']")
        await check(mp, "mobile", merrs)

        await browser.close()

    if httpd:
        httpd.shutdown()

    log("\n생성된 테스트 행:", created["code"])
    log("스크린샷:", SHOTS)
    return created["code"]

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "local"
    if mode == "clean":
        rows = rest("/rest/v1/requests?select=code,advertiser&advertiser=eq." + urllib.parse.quote(TEST_ADV))
        for r in rows:
            rest("/rest/v1/requests?code=eq." + urllib.parse.quote(r["code"]), "DELETE")
            log("삭제:", r["code"])
        left = rest("/rest/v1/requests?select=code,advertiser&order=code")
        log("남은 행:", json.dumps(left, ensure_ascii=False))
        sys.exit(0)
    code = asyncio.run(main(mode))
    print("TEST_CODE=" + code)
