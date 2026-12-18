#!/usr/bin/env python3
"""bpco1 v5 — 장소명 자동 위치 매칭(내장 좌표 사전 + Nominatim 캐시) · 여러 장소 한 번에 추가 · ⚡ 최단 동선 추천 검증.

Supabase REST 는 Playwright 라우트로 가로채 메모리 목(mock) DB 로 응답하고,
Nominatim(검색·역지오코딩)도 라우트로 목 응답한다.
→ 실제 운영 Supabase DB 에는 아무 행도 쓰지 않는다 (live_read_flow 는 GET 읽기 전용, 쓰기 요청은 라우트에서 차단).

Usage:
  python3 tools/verify_v5.py            # mock 검증 + 라이브 읽기 전용 확인
  python3 tools/verify_v5.py --mock     # mock 검증만
"""
import asyncio, base64, json, os, sys, threading, functools, http.server, socketserver, urllib.parse, copy, math

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = "/workspace/work"
SHOTS = os.path.join(WORK, "bpco1-map-verify")
REQUIRED_DESKTOP = os.path.join(WORK, "bpco-ooh-pages-map-desktop.png")
REQUIRED_MOBILE = os.path.join(WORK, "bpco-ooh-pages-map-mobile.png")
PORT = 8805
LOCAL = "http://127.0.0.1:%d/index.html" % PORT
SUPA_HOST = "ppnlmuemvylzzhrwdiyz.supabase.co"
PUSH_HOST = "bpco1-push.toa0903.workers.dev"
NOMI_HOST = "nominatim.openstreetmap.org"

PNG_B64 = base64.b64encode(open(os.path.join(ROOT, "tools", "sample-schedule.png"), "rb").read()).decode()
IMG_DATA_URL = "data:image/png;base64," + PNG_B64
SAMPLE_IMG = os.path.join(ROOT, "tools", "sample-schedule.png")

def log(*a): print(*a, flush=True)

def snap(name):
    os.makedirs(SHOTS, exist_ok=True)
    return os.path.join(SHOTS, name)

# ---------------------------------------------------------------- mock data
def ps(place, start, end, lat=None, lng=None, address="", media="", img="", img_name=""):
    d = {"place": place, "start": start, "end": end}
    if lat is not None and lng is not None:
        d["lat"] = lat; d["lng"] = lng
    if address: d["address"] = address
    if media: d["mediaInfo"] = media
    if img: d["scheduleImage"] = img; d["scheduleImageName"] = img_name or (place + " 편성표.png")
    return d

def make_row(code, part, advertiser, status, place_sets, wish_dates, shoot_date="",
             works=None, details=None, common_img="", common_name="", note="",
             stage=1):
    works = works or ["사진 촬영/보정"]
    details = details or ["콘텐츠 사진 촬영/보정"]
    wishes = [{"date": d, "time": {"start": "09:00", "end": "12:00"}} if isinstance(d, str) else d for d in wish_dates]
    created = "2026-12-08T02:00:00.000Z"
    updated = "2026-12-12T02:00:00.000Z"
    meta = {
        "v": 4, "shootWish": wishes[0]["date"] if wishes else "", "shootWishTime": wishes[0]["time"] if wishes else None,
        "shootTime": {"start": "09:00", "end": "12:00"} if shoot_date else None,
        "workDetail": details[0], "workEtc": "", "placeSets": place_sets, "shootWishes": wishes,
        "workDetails": details, "approvalStage": stage,
        "scheduleImage": common_img, "scheduleImageName": common_name,
        "rejected": {"stage": 2, "by": "영상팀", "reason": "모의 반려 사유", "at": updated} if status == "반려" else None,
        "approvedLeadAt": "2026-12-09T01:00:00.000Z" if stage >= 2 else "",
        "approvedFinalAt": "2026-12-10T01:00:00.000Z" if stage >= 3 else ""
    }
    hist = [
        {"at": created, "by": "OOH팀", "type": "등록", "title": "촬영 요청 등록 · 파트 매니저 작성(팀장 승인 대기)", "changes": [], "note": "", "reason": ""},
        {"at": updated, "by": "시스템", "type": "__meta", "data": meta}
    ]
    return {
        "code": code, "part": part, "advertiser": advertiser,
        "campaign_start": min([p["start"] for p in place_sets if p.get("start")] or [""]) or None,
        "campaign_end": max([p["end"] for p in place_sets if p.get("end")] or [""]) or None,
        "works": works, "delivery_wish": "2026-12-30",
        "ratio": "16:9", "ratio_custom": "", "duration": "30초", "duration_custom": "",
        "place": place_sets[0]["place"] if place_sets else "",
        "proposal_url": "", "note": note, "status": status,
        "shoot_date": shoot_date or None, "actual_delivery": None, "youtube_available": None,
        "created_at": created, "updated_at": updated,
        "approved_at": "2026-12-10T01:00:00.000Z" if stage >= 3 else None,
        "schedule_changed": False, "history": hist
    }

def build_mock():
    rows = []
    rows.append(make_row(
        "BPCO-26-101", "OOH1", "모의 광고주 A", "촬영 예정",
        [
            ps("서울 성수 · 디지털 사이니지", "2026-12-15", "2026-12-31", 37.5445, 127.0560,
               "서울특별시 성동구 성수동 656-100", "디지털 사이니지 · 55인치 · 08:00–22:00 · 성수역 2번 출구", IMG_DATA_URL, "성수 사이니지 편성표.png"),
            ps("서울 왕십리 · 미디어폴", "2026-12-15", "2026-12-31", 37.5613, 127.0371,
               "서울특별시 성동구 왕십리광장", "미디어폴 12m · 24시간 송출 · 야간 조명", "", "")
        ],
        ["2026-12-20"], "2026-12-20", stage=3))
    rows.append(make_row(
        "BPCO-26-102", "OOH2", "모의 광고주 B", "납품 완료",
        [ps("서울 건대입구 · 버스쉘터", "2026-12-10", "2026-12-26", 37.5407, 127.0693,
            "서울특별시 광진구 화양동 건국대입구", "버스쉘터 패널 · 1.8m x 1.2m", IMG_DATA_URL, "건대 버스쉘터 편성표.png")],
        ["2026-12-22"], "2026-12-22", stage=3))
    rows.append(make_row(
        "BPCO-26-103", "OOH3", "모의 광고주 C", "승인 대기",
        [ps("여의도 IFC몰 · 디지털 월", "2026-12-16", "2027-01-05", 37.5253, 126.9259,
            "서울특별시 영등포구 국제금융로 10 IFC몰", "디지털 월 · 9m x 3m · 10:00–22:00")],
        ["2026-12-21"], "", stage=2))
    rows.append(make_row(
        "BPCO-26-104", "기타", "모의 광고주 D", "반려",
        [ps("서울 이태원 · 카페 포스터", "2026-12-18", "2026-12-28", 37.5345, 126.9944,
            "서울특별시 용산구 이태원로", "카페 포스터 A3 · 15곳 배포")],
        ["2026-12-20"], "", stage=2))
    rows.append(make_row(
        "BPCO-26-105", "OOH1", "모의 광고주 E", "촬영 예정",
        [ps("서울 강남 · 옥외전광판", "2026-12-15", "2026-12-31")],   # 좌표 없음(구버전) → 내장 사전 강남
        ["2026-12-20"], "2026-12-20", stage=3))
    rows.append(make_row(
        "BPCO-26-106", "OOH2", "모의 광고주 F", "취소됨",
        [ps("서울 신촌 · 미디어보드", "2026-12-10", "2026-12-25", 37.5559, 126.9368, "서울특별시 서대문구 신촌역")],
        ["2026-12-19"], "", stage=3))
    rows.append(make_row(
        "BPCO-26-107", "OOH3", "모의 광고주 G", "촬영 예정",
        [ps("서울 합정 · 옥외광고", "2026-12-12", "2026-12-30")],     # 좌표 없음 → 내장 사전 합정
        ["2026-12-22"], "2026-12-22", common_img=IMG_DATA_URL, common_name="공통 편성표.png", stage=3))
    rows.append(make_row(
        "BPCO-26-108", "OOH1", "모의 광고주 H", "촬영 예정",
        [ps("서울 홍대입구 · LED 스크린", "2026-12-15", "2026-12-31", 37.5576, 126.9237,
            "서울특별시 마포구 양화로 홍대입구역", "LED 스크린 · 5m x 8m · 07:00–23:00", "", "")],
        ["2026-12-20"], "2026-12-20", common_img=IMG_DATA_URL, common_name="홍대 공통 편성표.png", stage=3))
    rows.append(make_row(
        "BPCO-26-109", "OOH2", "모의 광고주 I", "반려",
        [ps("서울 압구정 · 옥외전광판", "2026-12-18", "2026-12-30")],   # 반려 + 좌표 없음 → 내장 사전 압구정
        ["2026-12-20"], "", stage=2))
    rows.append(make_row(
        "BPCO-26-110", "OOH1", "모의 광고주 J", "촬영 완료",
        [ps("국립중앙박물관", "2026-12-12", "2026-12-28")],              # 사전에 없음 → Nominatim 자동 조회 + 캐시
        ["2026-12-23"], "", stage=3))
    rows.append(make_row(
        "BPCO-26-111", "OOH2", "모의 광고주 K", "반려",
        [ps("", "2026-12-15", "2026-12-30")],                           # 장소명 미입력 → 위치 미지정
        ["2026-12-21"], "", stage=2))
    rows.append(make_row(
        "BPCO-26-112", "OOH3", "모의 광고주 L", "승인 대기",
        [ps("알수없는장소XYZ", "2026-12-15", "2026-12-30")],            # Nominatim 결과 없음 → 위치 미지정
        ["2026-12-21"], "", stage=2))
    return rows

class MockNominatim:
    """Nominatim 검색/역지오코딩 목. 실제 외부 요청 없이 결정적으로 응답한다."""
    def __init__(self):
        self.search_calls = []
        self.reverse_calls = []
    async def handle(self, route):
        url = route.request.url
        if "/reverse" in url:
            self.reverse_calls.append(url)
            body = {"display_name": "서울특별시 종로구 인사동길 44, 대한민국"}
        else:
            self.search_calls.append(url)
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            q = (qs.get("q") or [""])[0]
            if "인사동" in q:
                body = [{"lat": "37.5740", "lon": "126.9850", "name": "쌈지길",
                         "display_name": "쌈지길, 인사동길, 종로구, 서울특별시, 대한민국"}]
            elif "박물관" in q:
                body = [{"lat": "37.5240", "lon": "126.9800", "name": "국립중앙박물관",
                         "display_name": "국립중앙박물관, 서빙고로, 용산구, 서울특별시, 대한민국"}]
            else:
                body = []
        await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

class MockBackend:
    def __init__(self):
        self.rows = build_mock()
        self.writes = []
    def handle(self, route):
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        if "/rest/v1/requests" not in url.path:
            return route.continue_()
        m = req.method
        if m == "GET":
            rows = sorted(copy.deepcopy(self.rows), key=lambda r: r["code"])
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(rows))
        if m == "POST":
            body = json.loads(req.post_data or "[]")
            if isinstance(body, dict): body = [body]
            for r in body:
                self.rows = [x for x in self.rows if x["code"] != r["code"]]
                self.rows.append(r)
                self.writes.append(("POST", r["code"]))
                log("  [mock] POST", r["code"])
            return route.fulfill(status=201, content_type="application/json", body=json.dumps(body))
        if m == "PATCH":
            qs = urllib.parse.parse_qs(url.query)
            cf = (qs.get("code") or [""])[0]
            body = json.loads(req.post_data or "{}")
            out = []
            for r in self.rows:
                if cf.startswith("eq.") and r["code"] == cf[3:]:
                    r.update(body); out.append(r)
                    self.writes.append(("PATCH", r["code"], body))
                    log("  [mock] PATCH", r["code"])
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(out))
        return route.fulfill(status=200, content_type="application/json", body="[]")

def start_server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd

async def prep_context(browser, mock=None, nomi=None, width=1440, height=900, mobile=False):
    ctx = await browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=2 if mobile else 1,
        is_mobile=mobile, has_touch=mobile,
        service_workers="block",
        locale="ko-KR",
    )
    await ctx.route("https://%s/**" % PUSH_HOST, lambda route: route.abort())
    async def ws_close(ws):
        await ws.close()
    try:
        await ctx.route_web_socket("wss://%s/**" % SUPA_HOST, ws_close)
    except Exception as e:
        log("  (ws route skip)", e)
    await ctx.route("https://%s/**" % NOMI_HOST, nomi.handle)
    if mock is not None:
        await ctx.route("https://%s/**" % SUPA_HOST, mock.handle)
    else:
        # live read: block writes defensively, allow only GET
        async def live_guard(route):
            if route.request.method != "GET":
                log("  [live-guard] blocked", route.request.method, route.request.url[:80])
                await route.abort()
                return
            await route.continue_()
        await ctx.route("https://%s/rest/v1/requests*" % SUPA_HOST, live_guard)
    return ctx

async def login(page, base, pwd="0815"):
    await page.goto(base, wait_until="domcontentloaded")
    await page.wait_for_selector("#lockInput", state="visible", timeout=20000)
    await page.fill("#lockInput", pwd)
    await page.press("#lockInput", "Enter")
    await page.wait_for_selector(".req-card, .empty", timeout=25000)

async def attach_error_collectors(page, errs, cerrs, ignore=()):
    page.on("pageerror", lambda e: errs.append(str(e)))
    def on_console(m):
        if m.type == "error":
            txt = m.text
            if any(s in txt for s in ignore):
                return
            cerrs.append(txt)
    page.on("console", on_console)

def assert_eq(a, b, msg):
    if a != b:
        raise AssertionError("%s — expected %r, got %r" % (msg, b, a))

def assert_true(v, msg):
    if not v:
        raise AssertionError(msg)

def check_no_page_errors(errs, cerrs, label, allow_console=()):
    if errs:
        raise AssertionError("%s — pageerror: %r" % (label, errs[:3]))
    bad = [c for c in cerrs if not any(s in c for s in allow_console)]
    if bad:
        raise AssertionError("%s — console error: %r" % (label, bad[:4]))

# ---------------------------------------------------------------- geo math helpers
def hav_m(a, b):
    R = 6371000.0
    toR = math.pi / 180.0
    lat1 = a["lat"] * toR; lat2 = b["lat"] * toR
    dlat = (b["lat"] - a["lat"]) * toR; dlng = (b["lng"] - a["lng"]) * toR
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * R * math.asin(min(1.0, math.sqrt(h)))

def route_m(pts):
    return sum(hav_m(pts[i - 1], pts[i]) for i in range(1, len(pts)))

def fmt_km(m):
    if m < 1000:
        return "%dm" % int(math.floor(m + 0.5))
    km = m / 1000.0
    if abs(km - round(km)) < 0.05:
        return "%dkm" % int(round(km))
    return "%.1fkm" % km

def optimize_order_py(pts):
    """verify_v5: JS optimizeOrder(Nearest Neighbor 모든 출발점 + 2-opt)와 같은 계산."""
    n = len(pts)
    ident = list(range(n))
    if n <= 2:
        return ident
    d = [[0.0 if i == j else hav_m(pts[i], pts[j]) for j in range(n)] for i in range(n)]
    def nn(start):
        used = [False] * n; p = [start]; cur = start; used[start] = True
        for _ in range(1, n):
            best = -1; bd = float("inf")
            for j in range(n):
                if not used[j] and d[cur][j] < bd:
                    bd = d[cur][j]; best = j
            used[best] = True; p.append(best); cur = best
        return p
    def path_len(p):
        return sum(d[p[k - 1]][p[k]] for k in range(1, n))
    def two_opt(p):
        improved = True; guard = 0
        while improved and guard < 80:
            improved = False; guard += 1
            for a in range(0, n - 1):
                for b in range(a + 1, n):
                    pre = d[p[a - 1]][p[a]] if a > 0 else 0.0
                    post = d[p[b]][p[b + 1]] if b < n - 1 else 0.0
                    npre = d[p[a - 1]][p[b]] if a > 0 else 0.0
                    npost = d[p[a]][p[b + 1]] if b < n - 1 else 0.0
                    if npre + npost + 1e-6 < pre + post:
                        p[a:b + 1] = p[a:b + 1][::-1]
                        improved = True
        return p
    best = None; best_len = float("inf")
    for s in range(n):
        p = two_opt(nn(s))
        L = path_len(p)
        if L < best_len - 1e-6:
            best_len = L; best = p
    return best or ident

async def map_route(page):
    return await page.evaluate("""() => {
        const d = window.__bpco.map.data();
        return d.route.map(w => ({key: w.key, place: w.place, lat: w.lat, lng: w.lng, num: w.num, auto: w.auto || ''}));
    }""")

async def map_state_full(page):
    return await page.evaluate("""() => {
        const d = window.__bpco.map.data();
        const mk = arr => arr.map(w => ({key: w.key, place: w.place, lat: w.lat, lng: w.lng, num: w.num, auto: w.auto || ''}));
        return {route: mk(d.route), located: mk(d.located), unlocated: mk(d.unlocated), all: d.all.length};
    }""")

async def list_titles(page, sel="#mapRouteList .route-copy b"):
    loc = page.locator(sel)
    return [(await loc.nth(i).inner_text()).strip() for i in range(await loc.count())]

# ---------------------------------------------------------------- main flows
async def desktop_flow(browser, mock, nomi):
    ctx = await prep_context(browser, mock, nomi, 1440, 900)
    await ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin="http://127.0.0.1:%d" % PORT)
    page = await ctx.new_page()
    errs, cerrs = [], []
    await attach_error_collectors(page, errs, cerrs, ignore=("workers.dev", "bpco1-push", "ERR_FAILED"))
    await login(page, LOCAL)
    log("desktop: 로그인 완료")

    # header nav tabs
    nav = page.locator(".header-nav .nav-item")
    labels = [await nav.nth(i).inner_text() for i in range(await nav.count())]
    log("  header-nav:", labels)
    assert_true("목록" in labels and "일정표" in labels and "지도" in labels, "상단 탭에 목록·일정표·지도가 있어야 함")
    assert_eq(await page.locator(".req-card").count(), 12, "목록 카드 수(mock 12건)")

    # --- tab switch: cal / list
    await page.click(".header-nav [data-act='view'][data-v='cal']")
    await page.wait_for_timeout(300)
    assert_true(await page.locator("#viewCal").is_visible(), "일정표 탭에서 #viewCal 표시")
    assert_eq(await page.locator("#viewList").is_visible(), False, "일정표 탭에서 목록 패널 숨김")
    await page.screenshot(path=snap("v5-d00-calendar-1440.png"))
    await page.click(".header-nav [data-act='view'][data-v='list']")
    await page.wait_for_timeout(200)
    assert_true(await page.locator("#viewList").is_visible() and await page.locator("#viewCal").is_visible(), "목록 탭에서 목록+일정표 표시(데스크톱)")

    # ============================================================
    # ① 지도 탭: 좌표 없는 기존 행 자동 위치 연결(내장 사전 + Nominatim 캐시)
    # ============================================================
    await page.click(".header-nav [data-act='view'][data-v='map']")
    await page.wait_for_selector("#viewMap", state="visible", timeout=8000)
    await page.wait_for_selector("#mapCanvas .leaflet-container, #mapCanvas.leaflet-container", timeout=8000)
    await page.wait_for_selector(".bpco-pin", timeout=8000)
    # 110 '인사동 쌈지길' = 사전에 없어 Nominatim(목)으로 자동 조회 → 핀 10곳
    await page.wait_for_function("document.querySelectorAll('#mapCanvas .bpco-pin').length === 10", timeout=20000)
    await page.wait_for_timeout(2500)  # tiles
    st0 = await map_state_full(page)
    by_key = {w["key"]: w for w in st0["located"]}
    log("  자동 연결 장소:", {k: (round(v["lat"], 4), round(v["lng"], 4), v["auto"]) for k, v in by_key.items() if v["auto"]})
    assert_true(abs(by_key["BPCO-26-105:0"]["lat"] - 37.4979) < 1e-3 and abs(by_key["BPCO-26-105:0"]["lng"] - 127.0276) < 1e-3, "105 '서울 강남 · 옥외전광판' → 내장 사전 강남 자동 연결")
    assert_true(abs(by_key["BPCO-26-107:0"]["lat"] - 37.5495) < 1e-3 and abs(by_key["BPCO-26-107:0"]["lng"] - 126.9137) < 1e-3, "107 '서울 합정 · 옥외광고' → 내장 사전 합정 자동 연결")
    assert_true(abs(by_key["BPCO-26-109:0"]["lat"] - 37.5271) < 1e-3 and abs(by_key["BPCO-26-109:0"]["lng"] - 127.0284) < 1e-3, "109 '서울 압구정 · 옥외전광판' → 내장 사전 압구정 자동 연결")
    assert_true(abs(by_key["BPCO-26-110:0"]["lat"] - 37.5240) < 1e-3 and abs(by_key["BPCO-26-110:0"]["lng"] - 126.9800) < 1e-3, "110 '국립중앙박물관' → Nominatim 자동 조회 좌표")
    assert_true(by_key["BPCO-26-105:0"]["auto"] == "dict" and by_key["BPCO-26-110:0"]["auto"] in ("nominatim", "cache"), "자동 연결 출처 표시")
    # Nominatim 결과가 localStorage 캐시(bpco.geo.cache.v1)에 저장됨
    cache_raw = await page.evaluate("localStorage.getItem('bpco.geo.cache.v1')")
    assert_true(cache_raw, "bpco.geo.cache.v1 캐시 저장")
    cache_obj = json.loads(cache_raw)
    assert_true("q:국립중앙박물관" in (cache_obj.get("items") or {}), "Nominatim 결과 캐시 키 저장")

    pins = await page.locator("#mapCanvas .bpco-pin").count()
    segs = await page.locator("#mapCanvas .seg-label").count()
    polylines = await page.locator("#mapCanvas path.leaflet-interactive").count()
    log("  지도 핀:", pins, "구간 라벨:", segs, "polyline path:", polylines,
        "| mapCount:", await page.locator("#mapCount").inner_text(),
        "| total:", await page.locator("#mapTotal").inner_text())
    assert_eq(pins, 10, "전체 필터 지도 핀 수(좌표 4 + 자동 연결 6)")
    assert_true(segs >= 9, "구간 거리 라벨 9개 이상")
    assert_true(polylines >= 2, "동선 polyline 2개(흰 테두리+파랑 본선)")
    tiles_loaded = await page.locator("#mapCanvas img.leaflet-tile-loaded").count()
    log("  타일 로드:", tiles_loaded)
    assert_true(tiles_loaded > 0, "지도 타일이 로드되어야 함")
    assert_eq(await page.locator("#mapRouteList .route-item").count(), 10, "동선 목록 항목 10곳")
    assert_eq(await page.locator("#mapUnlocated .unloc-item").count(), 2, "위치 미지정 장소 2곳(장소명 미입력 + 못 찾음)")
    assert_true("10곳" in await page.locator("#mapCount").inner_text(), "지도 카운트 10곳")
    assert_true("총 직선거리" in await page.locator("#mapTotal").inner_text(), "총 직선거리 표시")
    unloc_txt = await page.locator("#mapUnlocated").inner_text()
    assert_true("모의 광고주 K" in unloc_txt and "알수없는장소XYZ" in unloc_txt, "위치 미지정 목록: 장소명 미입력 + 못 찾은 장소")
    route_txt0 = await page.locator("#mapRouteList").inner_text()
    assert_true("자동" in route_txt0, "자동 위치 연결 장소에 '자동' 표시")

    sw0 = await page.evaluate("document.documentElement.scrollWidth")
    log("  desktop overflow:", sw0, "/ 1440")
    assert_true(sw0 <= 1441, "데스크톱(1440) 가로 넘침 없음")

    # desktop required screenshot (지도 패널이 보이도록 스크롤)
    await page.evaluate("window.scrollTo(0, document.querySelector('#viewMap').getBoundingClientRect().top + window.scrollY - 108)")
    await page.wait_for_timeout(600)
    await page.screenshot(path=REQUIRED_DESKTOP, full_page=False)
    await page.screenshot(path=snap("v5-d01-map-1440.png"))

    # select first waypoint from list -> detail panel
    first_route = page.locator("#mapRouteList .route-main").nth(0)
    first_title = (await page.locator("#mapRouteList .route-copy b").nth(0).inner_text()).strip()
    await first_route.click()
    await page.wait_for_selector(".map-detail .map-detail-title")
    detail_title = (await page.locator(".map-detail-title").inner_text()).strip()
    detail_media = await page.locator(".map-detail .map-media p").inner_text()
    log("  선택:", detail_title, "| 매체정보:", detail_media[:40])
    assert_eq(detail_title, first_title, "선택한 장소가 상세에 표시")
    assert_true("디지털 사이니지" in detail_media, "장소 매체 정보 표시")
    assert_true(await page.locator(".map-detail .map-sched img.img-thumb").count() == 1, "장소별 편성표 썸네일")
    assert_true(await page.locator(".map-detail .map-nav-links a").count() == 2, "카카오맵/네이버지도 링크 2개")
    assert_true("is-sel" in (await page.locator("#mapRouteList .route-item").nth(0).get_attribute("class")), "선택된 목록 항목 강조")
    assert_true(await page.locator("#mapCanvas .bpco-pin.is-sel").count() == 1, "선택된 핀 강조")

    # lightbox for per-place image
    await page.click(".map-detail .map-sched button[data-act='img-view']")
    await page.wait_for_selector("#overlay:not([hidden]) .lightbox img")
    lb_title = await page.locator("#modalTitle").inner_text()
    lb_sub = await page.locator("#modalSub").inner_text()
    log("  라이트박스:", lb_title, "|", lb_sub)
    assert_true("성수" in lb_title, "장소별 편성표 이름이 라이트박스 제목에 표시")
    await page.screenshot(path=snap("v5-d02-map-lightbox.png"))
    await page.click("#modalFoot [data-act='modal-close']")
    await page.wait_for_selector("#overlay", state="hidden")

    # auto-located legacy place detail: "자동 위치 연결" 배지 + 자동 주소
    await page.click("#mapRouteList .route-main[data-key='BPCO-26-105:0']")
    await page.wait_for_timeout(200)
    auto_tag = await page.locator(".map-detail .map-auto-tag").count()
    auto_addr = await page.locator(".map-detail .map-detail-addr").inner_text()
    log("  자동 위치 연결 상세:", auto_addr.replace("\n", " ")[:80])
    assert_true(auto_tag == 1, "자동 연결 장소 상세에 '자동 위치 연결' 배지")
    assert_true("강남" in auto_addr, "자동 연결 장소 상세 주소 표시")
    # back to first place -> request drawer with mini map + place cards
    await page.click("#mapRouteList .route-main[data-key='BPCO-26-101:0']")
    await page.wait_for_timeout(200)
    await page.click(".map-detail-actions [data-act='open']")
    await page.wait_for_selector("#drawer.open")
    await page.wait_for_selector("#drawerMiniMap .bpco-pin", timeout=8000)
    await page.wait_for_timeout(1200)
    assert_eq(await page.locator("#drawer .place-card").count(), 2, "요청서 상세 장소별 카드 2개")
    assert_eq(await page.locator("#drawerMiniMap .bpco-pin").count(), 2, "요청서 상세 미니 지도 핀 2개")
    assert_true(await page.locator("#drawerMiniMap path.leaflet-interactive").count() >= 2, "상세 미니 지도 동선")
    cards_txt = await page.locator("#drawer .place-card").nth(0).inner_text()
    assert_true("디지털 사이니지 · 55인치" in cards_txt, "상세 카드 매체 정보")
    assert_true("성수 사이니지 편성표" in cards_txt, "상세 카드 장소별 편성표 이름")
    await page.screenshot(path=snap("v5-d03-drawer-minimap.png"))
    # drawer(2곳 이상) 최단 동선 추천 버튼
    assert_true(await page.locator("#drawer [data-act='drawer-optimize']").count() == 1, "상세 미니 지도에 ⚡ 최단 동선 추천 버튼")
    await page.click("#drawer [data-act='drawer-optimize']")
    await page.wait_for_selector("#drawerOptBadge", timeout=5000)
    dtxt = await page.locator("#drawerOptBadge").inner_text()
    log("  상세 미니 지도 최단 동선:", dtxt)
    assert_true("최단" in dtxt, "상세 미니 지도 최단 동선 안내")
    assert_eq(await page.locator("#drawerMiniMap .bpco-pin").count(), 2, "상세 미니 지도 핀 유지")
    await page.screenshot(path=snap("v5-d03b-drawer-optimize.png"))
    # drawer per-place lightbox
    await page.click("#drawer .place-card [data-act='img-view']")
    await page.wait_for_selector("#overlay:not([hidden]) .lightbox img")
    assert_true("성수" in await page.locator("#modalTitle").inner_text(), "상세 장소별 편성표 라이트박스")
    await page.click("#modalFoot [data-act='modal-close']")
    await page.wait_for_selector("#overlay", state="hidden")
    await page.click("#drawer [data-act='close-drawer']")
    await page.wait_for_selector("#drawer:not(.open)")
    log("  상세 드로어 미니 지도·장소별 카드 확인")

    # map detail for request with only common schedule image (BPCO-26-108)
    await page.click("#mapRouteList .route-main[data-key='BPCO-26-108:0']")
    await page.wait_for_timeout(200)
    sched_txt = await page.locator(".map-detail .map-sched").inner_text()
    assert_true("요청 공통 편성표" in sched_txt, "장소별 이미지가 없으면 요청 공통 편성표 표시(지도 상세)")
    await page.screenshot(path=snap("v5-d04-detail-common-img.png"))

    # reorder ▲▼ and persist
    order_before = await list_titles(page)
    log("  순서(변경 전):", order_before)
    await page.locator("#mapRouteList .route-item").nth(1).locator("[data-act='map-up']").click()
    await page.wait_for_timeout(200)
    order_after = await list_titles(page)
    assert_eq(order_after[0], order_before[1], "▲ 이동: 두 번째 항목이 첫 번째로")
    assert_eq(order_after[1], order_before[0], "▲ 이동: 첫 번째 항목이 두 번째로")
    stored = await page.evaluate("localStorage.getItem('bpco.map.route.v1')")
    log("  localStorage:", (stored or "")[:120])
    assert_true(stored and json.loads(stored).get("all|all", {}).get("order", [None])[0] == "BPCO-26-101:1", "동선 순서 localStorage 저장")
    # refresh page -> persisted order (110 캐시로 즉시 10곳)
    await page.reload(wait_until="domcontentloaded")
    await page.wait_for_selector(".req-card", timeout=20000)
    await page.click(".header-nav [data-act='view'][data-v='map']")
    await page.wait_for_selector("#mapRouteList .route-item", timeout=8000)
    await page.wait_for_function("document.querySelectorAll('#mapCanvas .bpco-pin').length === 10", timeout=10000)
    order_reloaded = await list_titles(page)
    assert_eq(order_reloaded[0], order_after[0], "새로고침 후에도 저장된 동선 순서 유지")

    # exclude toggle
    await page.locator("#mapRouteList .route-item").nth(0).locator("[data-act='map-toggle']").click()
    await page.wait_for_timeout(250)
    assert_eq(await page.locator("#mapRouteList .route-item.is-excl").count(), 1, "제외된 항목 1개")
    assert_eq(await page.locator("#mapCanvas .bpco-pin.is-excl").count(), 1, "제외 핀(회색) 1개")
    nums = [await page.locator("#mapRouteList .route-num").nth(i).inner_text() for i in range(10)]
    log("  제외 후 번호:", nums)
    assert_true(nums[0].strip() == "–" and nums[1].strip() == "1", "제외 시 번호 재정렬")
    assert_true("9곳" in await page.locator("#mapCount").inner_text(), "제외 후 동선 9곳")
    await page.screenshot(path=snap("v5-d05-map-excluded.png"))
    await page.locator("#mapRouteList .route-item").nth(0).locator("[data-act='map-toggle']").click()
    await page.wait_for_timeout(200)
    assert_eq(await page.locator("#mapRouteList .route-item.is-excl").count(), 0, "다시 포함")

    # reset order
    await page.click("[data-act='map-reset']")
    await page.wait_for_timeout(200)
    order_reset = await list_titles(page)
    assert_eq(order_reset, order_before, "순서 초기화 → 기본 정렬 복귀")
    log("  순서 초기화 확인")

    # filters
    await page.click("#mapStatusFilter [data-act='map-status'][data-v='ready']")
    await page.wait_for_timeout(350)
    log("  결재완료·촬영대기 필터 →", await page.locator("#mapCount").inner_text(),
        "| 핀", await page.locator("#mapCanvas .bpco-pin").count(),
        "| 미지정", await page.locator("#mapUnlocated .unloc-item").count())
    assert_true("5곳" in await page.locator("#mapCount").inner_text(), "촬영 예정 필터 → 자동 연결 포함 5곳")
    assert_eq(await page.locator("#mapCanvas .bpco-pin").count(), 5, "촬영 예정 필터 핀 5")
    assert_eq(await page.locator("#mapUnlocated .unloc-item").count(), 0, "촬영 예정 필터 → 미지정 0곳")
    vals = await page.locator("#mapDateSelect option").evaluate_all("els => els.map(e => e.value)")
    log("  날짜 옵션:", await page.locator("#mapDateSelect option").all_inner_texts())
    assert_true("2026-12-20" in vals and "2026-12-22" in vals, "날짜 옵션에 촬영 희망일 포함")
    await page.select_option("#mapDateSelect", "2026-12-22")
    await page.wait_for_timeout(300)
    log("  2026-12-22 선택 →", await page.locator("#mapCount").inner_text(),
        "| 미지정", await page.locator("#mapUnlocated .unloc-item").count())
    assert_true("1곳" in await page.locator("#mapCount").inner_text(), "12-22 촬영예정 → 1곳(107 자동 연결)")
    assert_eq(await page.locator("#mapUnlocated .unloc-item").count(), 0, "12-22 촬영예정 → 미지정 0곳")
    await page.select_option("#mapDateSelect", "")
    await page.click("#mapStatusFilter [data-act='map-status'][data-v='all']")
    await page.wait_for_timeout(300)
    assert_eq(await page.locator("#mapRouteList .route-item").count(), 10, "전체 복귀 10곳")
    # 2026-12-21 (승인 대기 103 + 반려 111·112) → 위치 1곳 / 미지정 2곳
    await page.select_option("#mapDateSelect", "2026-12-21")
    await page.wait_for_timeout(300)
    log("  2026-12-21 선택 →", await page.locator("#mapCount").inner_text(),
        "| 미지정", await page.locator("#mapUnlocated .unloc-item").count())
    assert_true("1곳" in await page.locator("#mapCount").inner_text(), "12-21 전체 → 1곳")
    assert_eq(await page.locator("#mapUnlocated .unloc-item").count(), 2, "12-21 전체 → 미지정 2곳")
    await page.select_option("#mapDateSelect", "")
    await page.wait_for_timeout(300)
    assert_eq(await page.locator("#mapRouteList .route-item").count(), 10, "전체·전체날짜 복귀")

    # copy route
    await page.click("[data-act='map-copy']")
    await page.wait_for_timeout(400)
    toast_txt = await page.locator("#toast").inner_text()
    log("  동선 복사 토스트:", toast_txt)
    assert_true("복사" in toast_txt, "동선 복사 동작")
    try:
        clip = await page.evaluate("navigator.clipboard.readText()")
        log("  클립보드:", clip.replace("\n", " / ")[:160])
        assert_true("BPCO 촬영 동선" in clip and "1." in clip, "클립보드에 동선 텍스트")
    except Exception as e:
        log("  (clipboard read skip)", e)

    # unlocated -> 위치 수정 opens edit form (장소명 미입력 111, 반려)
    unloc_edit = page.locator("#mapUnlocated .unloc-item [data-act='edit']")
    log("  미지정 장소 수정 버튼 수:", await unloc_edit.count(), "(반려 건만 노출)")
    assert_true(await unloc_edit.count() >= 1, "수정 가능한 미지정 장소에 위치 수정 버튼")
    await unloc_edit.first.click()
    await page.wait_for_selector("#reqForm", timeout=8000)
    assert_eq(await page.locator("#fAdvertiser").input_value(), "모의 광고주 K", "미지정 장소 위치 수정 → 수정 폼")
    await page.click("#modalFoot [data-act='modal-close']")
    await page.wait_for_selector("#overlay", state="hidden")
    log("  위치 미지정 장소 → 요청서 수정 폼 연결 확인")

    # ============================================================
    # ④ ⚡ 최단 동선 추천 (Nearest Neighbor + 2-opt)
    # ============================================================
    await page.click("[data-act='map-reset']")
    await page.wait_for_timeout(200)
    before_pts = await map_route(page)
    assert_eq(len(before_pts), 10, "최단 동선 계산 전 10곳")
    before_m = route_m(before_pts)
    opt_idx = optimize_order_py(before_pts)
    exp_after_m = route_m([before_pts[i] for i in opt_idx])
    exp_order = [before_pts[i]["key"] for i in opt_idx]
    log("  최단 동선 전 직선거리: %.1fm → 기대 최적 %.1fm" % (before_m, exp_after_m))
    await page.click("[data-act='map-optimize']")
    await page.wait_for_selector("#mapOptBadge.show", timeout=5000)
    await page.wait_for_timeout(300)
    after_pts = await map_route(page)
    after_order = [w["key"] for w in after_pts]
    after_m = route_m(after_pts)
    log("  최단 동선 후:", after_order)
    log("  번호:", [w["num"] for w in after_pts])
    assert_true(after_m < before_m - 1000, "최단 동선 추천 시 이동 거리 단축")
    assert_true(abs(after_m - exp_after_m) < 2.0, "2-opt 기대 최적 거리와 일치(오차 2m 이내)")
    assert_eq(after_order, exp_order, "최단 동선 순서 = Nearest Neighbor + 2-opt 최적 순서")
    assert_eq([w["num"] for w in after_pts], list(range(1, 11)), "1→2→…→10 번호 재정렬")
    assert_true(after_order != [w["key"] for w in before_pts], "순서가 재배열됨")
    badge_txt = await page.locator("#mapOptBadge").inner_text()
    toast_txt = await page.locator("#toast").inner_text()
    saved_m = before_m - after_m
    log("  배지:", badge_txt.replace("\n", " "), "| 토스트:", toast_txt)
    assert_true("최단 동선" in badge_txt and "→" in badge_txt and "단축" in badge_txt, "단축 거리 안내 배지")
    assert_true(fmt_km(before_m) in badge_txt and fmt_km(after_m) in badge_txt and fmt_km(saved_m) in badge_txt,
                "배지에 총 전→후·단축 거리 표시(%s → %s, %s 단축)" % (fmt_km(before_m), fmt_km(after_m), fmt_km(saved_m)))
    assert_true("최단 동선" in toast_txt and "단축" in toast_txt, "최단 동선 토스트 안내")
    stored = json.loads(await page.evaluate("localStorage.getItem('bpco.map.route.v1')"))
    st_opt = stored["all|all"].get("opt") or {}
    assert_true(stored["all|all"]["order"][:10] == exp_order[0:10] and abs(st_opt.get("saved", 0) - round(saved_m)) <= 1, "최단 동선 순서·단축 거리 localStorage 저장")
    await page.evaluate("window.scrollTo(0, document.querySelector('#viewMap').getBoundingClientRect().top + window.scrollY - 108)")
    await page.wait_for_timeout(500)
    await page.screenshot(path=snap("v5-d07-map-optimized.png"))

    # 사용자가 그 뒤에도 ▲/▼ 로 미세 조정 가능
    await page.locator("#mapRouteList .route-item").nth(0).locator("[data-act='map-down']").click()
    await page.wait_for_timeout(200)
    manual_order = await list_titles(page)
    after_manual = await map_route(page)
    log("  최적화 후 ▼ 미세 조정:", after_manual[0]["key"], "|", manual_order[0])
    assert_eq(after_manual[0]["key"], exp_order[1], "최적화 후 ▼: 두 번째 항목이 맨 앞으로")
    assert_eq(await page.locator("#mapOptBadge.show").count(), 0, "수동 미세 조정 시 배지 정리")
    assert_eq([w["num"] for w in after_manual], list(range(1, 11)), "미세 조정 후에도 1~10 번호 유지")
    # 다시 추천 → 최적 순서 복귀
    await page.click("[data-act='map-optimize']")
    await page.wait_for_selector("#mapOptBadge.show", timeout=5000)
    await page.wait_for_timeout(200)
    reopt = await map_route(page)
    assert_eq([w["key"] for w in reopt], exp_order, "다시 최단 동선 추천 → 최적 순서")
    # 새로고침 후 최적 순서·배지 유지
    await page.reload(wait_until="domcontentloaded")
    await page.wait_for_selector(".req-card", timeout=20000)
    await page.click(".header-nav [data-act='view'][data-v='map']")
    await page.wait_for_function("document.querySelectorAll('#mapCanvas .bpco-pin').length === 10", timeout=10000)
    await page.wait_for_selector("#mapOptBadge.show", timeout=5000)
    re_pts = await map_route(page)
    assert_eq([w["key"] for w in re_pts], exp_order, "새로고침 후 최단 동선 순서 유지")
    assert_true("단축" in await page.locator("#mapOptBadge").inner_text(), "새로고침 후 단축 배지 유지")
    log("  최단 동선·미세 조정·유지 확인")

    # ============================================================
    # ②③ 등록 폼: 장소명 자동 매칭 · 여러 장소 한 번에 추가
    # ============================================================
    await page.click("[data-act='map-reset']")
    await page.wait_for_timeout(200)
    await page.click(".header-nav [data-act='view'][data-v='list']")
    await page.wait_for_timeout(250)
    await page.click(".hero-cta [data-act='new-request']")
    await page.wait_for_selector("#reqForm", timeout=8000)
    await page.click("#reqForm input[name='part'][value='OOH1']", force=True)
    await page.fill("#fAdvertiser", "검증 테스트(모의)")

    # ② 실무 장소명(하이픈·괄호·부가어) → blur 시 자동 위치 매칭
    row1 = page.locator("#placeSets .place-row").nth(0)
    assert_eq(await page.locator("#placeSets .mset-search").count(), 0, "별도 위치 검색 입력란 제거(장소명 입력으로 통합)")
    await row1.locator(".mset-place").fill("서울 용산 - 용산 CGV IMAX관")
    await row1.locator(".mset-place").blur()
    await row1.locator(".mset-auto.is-ok").wait_for(timeout=5000)
    latA = float(await row1.locator(".mset-lat").input_value())
    lngA = float(await row1.locator(".mset-lng").input_value())
    txtA = await row1.locator(".mset-auto").inner_text()
    log("  ② '서울 용산 - 용산 CGV IMAX관' →", latA, lngA, "|", txtA.replace("\n", " ")[:70])
    assert_true(abs(latA - 37.5296) < 1e-3 and abs(lngA - 126.9652) < 1e-3, "하이픈·괄호·IMAX관 장소명 → 용산 CGV 즉시 매칭")
    assert_true("자동 위치 연결" in txtA and "용산 CGV" in txtA, "'📍 자동 위치 연결' 상태 표시")
    # 장소명을 바꾸면 다시 자동 매칭(성수)
    await row1.locator(".mset-place").fill("서울 성수 · 디지털 사이니지")
    await row1.locator(".mset-place").blur()
    await page.wait_for_function("document.querySelector('#placeSets .place-row .mset-lat').value.startsWith('37.544')", timeout=5000)
    lat1 = float(await row1.locator(".mset-lat").input_value())
    lng1 = float(await row1.locator(".mset-lng").input_value())
    addr1 = await row1.locator(".mset-address").input_value()
    txt1 = await row1.locator(".mset-auto").inner_text()
    log("  '서울 성수 · 디지털 사이니지' →", lat1, lng1, "| 주소:", addr1, "|", txt1.replace("\n", " ")[:70])
    assert_true(abs(lat1 - 37.5446) < 1e-3 and abs(lng1 - 127.0559) < 1e-3, "장소명만 입력해도 성수 자동 좌표 매칭")
    assert_true("자동 위치 연결" in txt1 and "성수" in addr1, "자동 위치 연결 상태·주소 자동 채움")
    assert_true(await row1.locator(".mset-geo").get_attribute("open") is None, "자동 연결 시 미세 조정 지도는 접힘(보조 버튼)")
    await row1.locator(".mset-media").fill("디지털 사이니지 · 55인치 · 08:00–22:00\n현장 담당 010-0000-0000")
    await row1.locator(".mset-start").fill("2026-12-15")
    await row1.locator(".mset-end").fill("2026-12-31")
    await row1.locator(".mset-img-file").set_input_files(SAMPLE_IMG)
    await page.wait_for_function("document.querySelector('#placeSets .place-row .mset-img-prev img') !== null", timeout=15000)
    img_data_len = await row1.locator(".mset-img-data").input_value()
    img_name = await row1.locator(".mset-img-name").input_value()
    log("  장소별 편성표 첨부:", img_name, "| data URL 길이:", len(img_data_len), img_data_len[:30])
    assert_true(img_data_len.startswith("data:image/jpeg") and img_name == "sample-schedule.png", "장소별 편성표 압축 data URL 저장")
    assert_true(await row1.locator(".mset-img-prev img").count() == 1, "장소별 편성표 미리보기 표시")
    await page.screenshot(path=snap("v5-d08-form-place1.png"))

    # 두 번째 장소: '+ 장소 추가' → 장소명 Enter 자동 매칭, '지도에서 미세 조정'으로 수동 보정
    await page.click("[data-act='place-add']")
    row2 = page.locator("#placeSets .place-row").nth(1)
    await row2.locator(".mset-place").fill("서울 왕십리 · 미디어폴")
    await row2.locator(".mset-place").press("Enter")
    await page.wait_for_function("document.querySelectorAll('#placeSets .place-row')[1].querySelector('.mset-lat').value.startsWith('37.561')", timeout=5000)
    latW = float(await row2.locator(".mset-lat").input_value())
    lngW = float(await row2.locator(".mset-lng").input_value())
    txtW = await row2.locator(".mset-auto").inner_text()
    log("  '+ 장소 추가' → '서울 왕십리 · 미디어폴' Enter 자동 매칭:", latW, lngW)
    assert_true(abs(latW - 37.5613) < 1e-3 and abs(lngW - 127.0371) < 1e-3, "Enter 로 왕십리 자동 매칭")
    assert_true("자동 위치 연결" in txtW and "왕십리" in txtW, "두 번째 장소 자동 연결 상태")
    await row2.locator(".mset-media").fill("미디어폴 12m · 24시간 송출")
    # '지도에서 미세 조정' 보조 버튼 → 미니 지도 펼침 → 클릭으로 수동 조정
    pretty_btn = await row2.locator(".mset-auto [data-act='place-tune']").inner_text()
    assert_true("미세 조정" in pretty_btn, "자동 연결 상태에 '지도에서 미세 조정' 보조 버튼")
    await row2.locator(".mset-auto [data-act='place-tune']").click()
    await page.wait_for_function("window.__bpco.minimaps() >= 1", timeout=8000)
    await page.wait_for_timeout(900)
    box = await row2.locator(".mset-map").bounding_box()
    await page.mouse.click(box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.45)
    await page.wait_for_function("document.querySelectorAll('#placeSets .place-row')[1].querySelector('.mset-lat').value !== '%s'" % ("%.6f" % round(latW, 6)), timeout=8000)
    lat2 = await row2.locator(".mset-lat").input_value()
    lng2 = await row2.locator(".mset-lng").input_value()
    await page.wait_for_timeout(1500)
    addr2 = await row2.locator(".mset-address").input_value()
    pin2 = await row2.locator(".mset-map .bpco-pin").count()
    txt2 = await row2.locator(".mset-auto").inner_text()
    log("  지도 클릭 미세 조정 좌표:", lat2, lng2, "| 핀:", pin2, "| 역지오코딩 주소:", addr2[:60], "|", txt2.replace("\n", " ")[:50])
    assert_true(lat2 != "" and abs(float(lat2) - latW) > 1e-4, "미니 지도 클릭 → 좌표 미세 조정")
    assert_eq(pin2, 1, "클릭 후 미니 지도 핀 1개")
    assert_true("지도에서 지정한 위치" in txt2, "수동 조정 상태 표시")
    assert_true("인사동" in addr2, "지도 클릭 후 역지오코딩 주소 자동 채움")
    await page.wait_for_timeout(600)

    # ③ '+ 여러 장소 한 번에 추가' — 기간은 첫 장소(row1) 기간 복사, 자동 좌표 매칭 + Nominatim 캐시
    nomi_before = sum(1 for u in nomi.search_calls if "인사동" in urllib.parse.unquote(u))
    assert_true(await page.locator("[data-act='place-bulk-open']").is_visible(), "＋ 여러 장소 한 번에 추가 버튼 노출")
    await page.click("[data-act='place-bulk-open']")
    await page.wait_for_selector("#placeBulkBox:not([hidden])", timeout=5000)
    await page.fill("#placeBulkText", "여의도 IFC몰\n용산 CGV\n인사동 쌈지길")
    assert_true("3곳" in await page.locator("#placeBulkCount").inner_text(), "붙여넣은 장소 개수 표시 3곳")
    await page.screenshot(path=snap("v5-d08b-form-bulk-box.png"))
    await page.click("[data-act='place-bulk-apply']")
    await page.wait_for_selector("#placeBulkBox", state="hidden", timeout=5000)
    rows = page.locator("#placeSets .place-row")
    assert_eq(await rows.count(), 5, "여러 장소 한 번에 추가 → 총 5개 장소 카드")
    # 4번째 행(인사동 쌈지길)은 Nominatim 자동 조회(비동기) 완료를 기다린다
    await page.wait_for_function("(()=>{const r=document.querySelectorAll('#placeSets .place-row'); return r.length===5 && r[4].querySelector('.mset-lat').value!=='' && r[4].querySelector('.mset-auto').classList.contains('is-ok');})()", timeout=10000)
    exp_bulk = [
        (2, "여의도 IFC몰", 37.5253, 126.9259, "자동 위치 연결"),
        (3, "용산 CGV", 37.5296, 126.9652, "자동 위치 연결"),
        (4, "인사동 쌈지길", 37.5740, 126.9850, "자동 위치 연결"),
    ]
    for idx, nm, ela, eln, stxt in exp_bulk:
        r = rows.nth(idx)
        got_nm = await r.locator(".mset-place").input_value()
        got_s = await r.locator(".mset-start").input_value()
        got_e = await r.locator(".mset-end").input_value()
        got_la = float(await r.locator(".mset-lat").input_value())
        got_ln = float(await r.locator(".mset-lng").input_value())
        got_txt = (await r.locator(".mset-auto").inner_text()).replace("\n", " ")
        log("  일괄 추가 카드", idx + 1, ":", got_nm, "|", got_s, "~", got_e, "|", got_la, got_ln, "|", got_txt[:50])
        assert_eq(got_nm, nm, "일괄 추가 장소명")
        assert_eq(got_s, "2026-12-15", "일괄 추가: 첫 장소 기간(시작일) 복사")
        assert_eq(got_e, "2026-12-31", "일괄 추가: 첫 장소 기간(종료일) 복사")
        assert_true(abs(got_la - ela) < 1e-3 and abs(got_ln - eln) < 1e-3, "일괄 추가 장소 자동 좌표 매칭: " + nm)
        assert_true(stxt in got_txt, "일괄 추가 장소 자동 위치 연결 상태: " + nm)
    addr4 = await rows.nth(4).locator(".mset-address").input_value()
    txt4 = await rows.nth(4).locator(".mset-auto").inner_text()
    assert_true("인사동" in addr4 and "Nominatim" in txt4, "사전에 없는 장소 → Nominatim 자동 조회·주소 표시")
    nomi_after = sum(1 for u in nomi.search_calls if "인사동" in urllib.parse.unquote(u))
    assert_eq(nomi_after - nomi_before, 1, "사전에 없는 장소만 Nominatim 1회 조회")
    cache_obj = json.loads(await page.evaluate("localStorage.getItem('bpco.geo.cache.v1')") or "{}")
    assert_true("q:인사동쌈지길" in (cache_obj.get("items") or {}), "Nominatim 조회 결과 localStorage 캐시 저장")
    # 같은 장소를 다시 입력해도 캐시로 즉시 매칭(추가 Nominatim 요청 없음)
    await rows.nth(4).locator(".mset-place").fill("")
    await rows.nth(4).locator(".mset-place").blur()
    await page.wait_for_timeout(200)
    await rows.nth(4).locator(".mset-place").fill("인사동 쌈지길")
    await rows.nth(4).locator(".mset-place").blur()
    await page.wait_for_timeout(350)
    txt4b = (await rows.nth(4).locator(".mset-auto").inner_text()).replace("\n", " ")
    log("  캐시 재사용:", txt4b[:60])
    assert_true("캐시" in txt4b, "같은 조회어는 캐시에서 즉시 매칭")
    assert_eq(sum(1 for u in nomi.search_calls if "인사동" in urllib.parse.unquote(u)) - nomi_before, 1, "캐시 히트 시 Nominatim 추가 요청 없음")
    assert_true(abs(float(await rows.nth(4).locator(".mset-lat").input_value()) - 37.574) < 1e-3, "캐시 좌표 재적용")
    await page.screenshot(path=snap("v5-d08c-form-bulk-added.png"))

    # work/detail/wish/delivery
    await page.click("#workSet input[value='사진 촬영/보정']", force=True)
    await page.wait_for_selector("#detailWrap input[value='콘텐츠 사진 촬영/보정']", timeout=5000)
    await page.click("#detailWrap input[value='콘텐츠 사진 촬영/보정']", force=True)
    w1 = page.locator("#wishRows .mset").nth(0)
    await w1.locator(".wish-date").fill("2026-12-20")
    await page.fill("#fWish", "2026-12-30")
    await page.click("#modalFoot button[type='submit']")
    await page.wait_for_selector("#reqForm", state="detached", timeout=15000)
    await page.wait_for_timeout(800)
    assert_true(any(w[0] == "POST" and w[1].startswith("BPCO-26-") for w in mock.writes), "새 요청 POST(mock)")
    new_code = [w[1] for w in mock.writes if w[0] == "POST"][-1]
    log("  새 요청 저장:", new_code, "| mock writes:", len(mock.writes))
    saved = [r for r in mock.rows if r["code"] == new_code][0]
    meta = [h for h in saved["history"] if h.get("type") == "__meta"][-1]["data"]
    log("  저장된 placeSets:", json.dumps([{k: (v[:36] + "…" if isinstance(v, str) and len(v) > 40 else v) for k, v in s.items()} for s in meta["placeSets"]], ensure_ascii=False))
    assert_eq(len(meta["placeSets"]), 5, "저장된 장소 세트 5개")
    assert_true(abs(meta["placeSets"][0]["lat"] - lat1) < 1e-5 and meta["placeSets"][0]["address"] == addr1, "장소1 자동 매칭 좌표·주소 저장")
    assert_true(meta["placeSets"][0]["scheduleImage"].startswith("data:image/jpeg") and meta["placeSets"][0]["scheduleImageName"] == "sample-schedule.png", "장소1 편성표 저장")
    assert_true("디지털 사이니지 · 55인치" in meta["placeSets"][0]["mediaInfo"], "장소1 매체 정보 저장")
    assert_true(abs(meta["placeSets"][1]["lat"] - float(lat2)) < 1e-5 and "인사동" in meta["placeSets"][1]["address"], "장소2 지도 클릭 미세 조정 좌표 저장")
    assert_eq(meta["placeSets"][2]["place"], "여의도 IFC몰", "장소3 일괄 추가 저장")
    assert_true(meta["placeSets"][2]["start"] == "2026-12-15" and meta["placeSets"][2]["end"] == "2026-12-31", "장소3 기간 복사 저장")
    assert_true(abs(meta["placeSets"][2]["lat"] - 37.5253) < 1e-3, "장소3 자동 좌표 저장")
    assert_true(abs(meta["placeSets"][3]["lat"] - 37.5296) < 1e-3, "장소4 용산 CGV 자동 좌표 저장")
    assert_true(abs(meta["placeSets"][4]["lat"] - 37.574) < 1e-3 and "인사동" in meta["placeSets"][4]["address"], "장소5 Nominatim 좌표·주소 저장")
    assert_eq(saved["place"], "서울 성수 외 4곳", "대표 장소 롤업 유지")

    # open new request drawer from list -> edit form restore check
    await page.click(".header-nav [data-act='view'][data-v='list']")
    await page.wait_for_timeout(250)
    card = page.locator(".req-card", has_text="검증 테스트(모의)")
    await card.first.click()
    await page.wait_for_selector("#drawer.open")
    await page.wait_for_timeout(800)
    assert_true("촬영 동선 미니 지도" in await page.locator("#drawer").inner_text(), "새 요청 상세 미니 지도")
    assert_eq(await page.locator("#drawer .place-card").count(), 5, "새 요청 상세 장소 카드 5개")
    await page.wait_for_selector("#drawerMiniMap .bpco-pin", timeout=8000)
    assert_eq(await page.locator("#drawerMiniMap .bpco-pin").count(), 5, "새 요청 상세 미니 지도 핀 5개")
    # 상세 미니 지도(5곳) 최단 동선 추천: 거리 단축 + 번호 재정렬
    d_before = await page.evaluate("""() => {
        const m = window.__bpco.state; return null; }""")
    d_pins_before = [await page.locator("#drawerMiniMap .bpco-pin span").nth(i).inner_text() for i in range(5)]
    await page.click("#drawer [data-act='drawer-optimize']")
    await page.wait_for_selector("#drawerOptBadge", timeout=5000)
    await page.wait_for_timeout(600)
    dbadge = await page.locator("#drawerOptBadge").inner_text()
    d_pins_after = [await page.locator("#drawerMiniMap .bpco-pin span").nth(i).inner_text() for i in range(5)]
    log("  상세 미니 지도 최단 동선(5곳):", dbadge, "| 핀 번호:", d_pins_before, "→", d_pins_after)
    assert_true("단축" in dbadge and "→" in dbadge, "상세 미니 지도 5곳 최단 동선 단축 안내")
    assert_eq(d_pins_after, ["1", "2", "3", "4", "5"], "상세 미니 지도 번호 재정렬")
    await page.screenshot(path=snap("v5-d09b-drawer-optimize.png"))
    await page.click("#drawer [data-act='edit']")
    await page.wait_for_selector("#reqForm", timeout=8000)
    await page.wait_for_timeout(700)
    erow1 = page.locator("#placeSets .place-row").nth(0)
    elat = await erow1.locator(".mset-lat").input_value()
    eaddr = await erow1.locator(".mset-address").input_value()
    emedia = await erow1.locator(".mset-media").input_value()
    eimg = await erow1.locator(".mset-img-data").input_value()
    emini = await page.evaluate("window.__bpco.minimaps()")
    log("  수정 폼 복원: lat=", elat, "| media=", emedia[:20].replace("\n", " "), "| img len=", len(eimg), "| minimaps=", emini)
    assert_true(elat != "" and eaddr == addr1, "수정 폼에 저장 좌표/주소 복원")
    assert_true("디지털 사이니지" in emedia, "수정 폼에 매체 정보 복원")
    assert_true(eimg.startswith("data:image/jpeg") and await erow1.locator(".mset-img-prev img").count() == 1, "수정 폼에 장소별 편성표 복원")
    assert_true(emini >= 5, "수정 폼 미니 지도 복원(5곳)")
    assert_eq(await page.locator("#placeSets .place-row").count(), 5, "수정 폼 장소 카드 5개 복원")
    # edit mediaInfo on place 2 and save
    await page.locator("#placeSets .place-row").nth(1).locator(".mset-media").fill("미디어폴 12m · 24시간 송출 · 수정됨")
    await page.click("#modalFoot button[type='submit']")
    await page.wait_for_selector("#reqForm", state="detached", timeout=15000)
    await page.wait_for_timeout(600)
    patched = [r for r in mock.rows if r["code"] == new_code][0]
    pmeta = [h for h in patched["history"] if h.get("type") == "__meta"][-1]["data"]
    assert_true("수정됨" in pmeta["placeSets"][1]["mediaInfo"], "수정 저장 → 매체 정보 변경 반영")
    edit_hist = [h for h in patched["history"] if h.get("type") == "수정"][-1]
    log("  수정 히스토리 changes:", [(c.get("key"), c.get("label")) for c in edit_hist.get("changes", [])])
    assert_true(any(c.get("key") == "placeSetsExtra" for c in edit_hist.get("changes", [])), "장소별 매체·위치 수정 히스토리 기록")
    await page.screenshot(path=snap("v5-d09-after-edit-drawer.png"))
    await page.click("#drawer [data-act='close-drawer']")
    await page.wait_for_selector("#drawer:not(.open)")

    # legacy request (107) drawer: common schedule image only + 자동 연결 미니 지도
    await page.click(".header-nav [data-act='view'][data-v='list']")
    await page.wait_for_timeout(200)
    await page.locator(".req-card", has_text="모의 광고주 G").click()
    await page.wait_for_selector("#drawer.open")
    await page.wait_for_timeout(600)
    dtext = await page.locator("#drawer").inner_text()
    assert_true("요청 공통 편성표" in dtext and "공통 편성표.png" in dtext, "요청서 공통 편성표 호환 표시")
    assert_eq(await page.locator("#drawer .place-card").count(), 1, "구버전 요청 장소 카드 1개")
    assert_eq(await page.locator("#drawerMiniMap .bpco-pin").count(), 1, "좌표 없던 구버전 요청도 상세 미니 지도에 자동 연결 핀")
    await page.screenshot(path=snap("v5-d10-legacy-common-drawer.png"))
    await page.click("#drawer .img-card [data-act='img-view']")
    await page.wait_for_selector("#overlay:not([hidden]) .lightbox img")
    assert_true("공통 편성표" in await page.locator("#modalTitle").inner_text(), "요청 공통 편성표 라이트박스")
    await page.click("#modalFoot [data-act='modal-close']")
    await page.wait_for_selector("#overlay", state="hidden")
    await page.click("#drawer [data-act='close-drawer']")

    check_no_page_errors(errs, cerrs, "desktop", allow_console=("workers.dev", "bpco1-push", "ERR_FAILED", "net::ERR"))
    log("desktop: OK — errors: page=%d console=%d" % (len(errs), len(cerrs)))
    await ctx.close()
    return new_code

async def mobile_flow(browser, mock, nomi):
    ctx = await prep_context(browser, mock, nomi, 390, 844, mobile=True)
    page = await ctx.new_page()
    errs, cerrs = [], []
    await attach_error_collectors(page, errs, cerrs, ignore=("workers.dev", "bpco1-push", "ERR_FAILED"))
    await login(page, LOCAL)
    log("mobile: 로그인 완료")
    await page.wait_for_timeout(300)
    assert_true(await page.locator(".tabbar").is_visible(), "모바일 하단 탭바 표시")
    assert_eq(await page.locator(".header-nav").is_visible(), False, "모바일에서 헤더 탭 숨김")
    tabs = await page.locator(".tabbar .tab").all_inner_texts()
    log("  탭바:", [t.replace("\n", " ").strip() for t in tabs])
    assert_eq(len(tabs), 4, "모바일 탭 4개(목록·일정표·지도·요청)")
    await page.screenshot(path=snap("v5-m00-list.png"))

    # map tab
    await page.click(".tabbar [data-act='view'][data-v='map']")
    await page.wait_for_selector("#viewMap", state="visible", timeout=8000)
    await page.wait_for_selector("#mapCanvas .bpco-pin", timeout=8000)
    await page.wait_for_function("document.querySelectorAll('#mapCanvas .bpco-pin').length === 10", timeout=20000)
    await page.wait_for_timeout(2500)
    sw = await page.evaluate("document.documentElement.scrollWidth")
    iw = await page.evaluate("window.innerWidth")
    log("  지도 탭 overflow check: scrollWidth=%s innerWidth=%s pins=%s" % (sw, iw, await page.locator("#mapCanvas .bpco-pin").count()))
    assert_true(sw <= iw + 1, "모바일 지도 탭 가로 넘침 없음")
    canvas_box = await page.locator("#mapCanvas").bounding_box()
    log("  지도 캔버스 높이:", canvas_box["height"] if canvas_box else None)
    assert_true(canvas_box and canvas_box["height"] >= 300, "모바일 지도 높이 확보")
    assert_true(await page.locator("[data-act='map-optimize']").is_visible(), "모바일 ⚡ 최단 동선 추천 버튼 표시")
    await page.screenshot(path=REQUIRED_MOBILE, full_page=False)
    await page.screenshot(path=snap("v5-m01-map.png"))

    # tap route item -> detail
    await page.locator("#mapRouteList .route-main").nth(1).click()
    await page.wait_for_selector(".map-detail .map-detail-title")
    await page.wait_for_timeout(500)
    mtitle = await page.locator(".map-detail-title").inner_text()
    log("  모바일 선택 상세:", mtitle)
    assert_true("왕십리" in mtitle or "성수" in mtitle or mtitle.strip() != "", "모바일 목록 탭 → 상세 표시")
    await page.screenshot(path=snap("v5-m02-detail.png"))

    # pin tap
    await page.locator("#mapCanvas .bpco-pin").nth(2).click(force=True)
    await page.wait_for_timeout(400)
    assert_true(await page.locator(".map-detail-title").count() == 1, "핀 탭 → 상세 표시")
    sel_title = await page.locator(".map-detail-title").inner_text()
    log("  핀 탭 선택:", sel_title)

    # lightbox in map detail
    if await page.locator(".map-detail .map-sched button[data-act='img-view']").count():
        await page.locator(".map-detail .map-sched button[data-act='img-view']").first.click()
        await page.wait_for_selector("#overlay:not([hidden]) .lightbox img")
        await page.screenshot(path=snap("v5-m03-lightbox.png"))
        await page.click("#modalFoot [data-act='modal-close']")
        await page.wait_for_selector("#overlay", state="hidden")

    # mobile ⚡ 최단 동선 추천
    await page.click("[data-act='map-optimize']")
    await page.wait_for_selector("#mapOptBadge.show", timeout=5000)
    await page.wait_for_timeout(400)
    mb_txt = await page.locator("#mapOptBadge").inner_text()
    log("  모바일 최단 동선 배지:", mb_txt.replace("\n", " "))
    assert_true("단축" in mb_txt and "→" in mb_txt, "모바일 최단 동선 추천 배지")
    sw_after = await page.evaluate("document.documentElement.scrollWidth")
    assert_true(sw_after <= iw + 1, "모바일 최단 동선 배지 표시 후 가로 넘침 없음")
    await page.screenshot(path=snap("v5-m06-map-optimized.png"))

    # tab switches: cal / list
    await page.click(".tabbar [data-act='view'][data-v='cal']")
    await page.wait_for_timeout(400)
    assert_true(await page.locator("#viewCal").is_visible() and not await page.locator("#viewList").is_visible(), "모바일 일정표 탭")
    await page.screenshot(path=snap("v5-m04-calendar.png"))
    await page.click(".tabbar [data-act='view'][data-v='list']")
    await page.wait_for_timeout(400)
    assert_true(await page.locator("#viewList").is_visible() and not await page.locator("#viewCal").is_visible(), "모바일 목록 탭")

    # mobile form check + 여러 장소 한 번에 추가
    await page.click("#tabCta")
    await page.wait_for_selector("#reqForm", timeout=8000)
    await page.wait_for_timeout(300)
    sw2 = await page.evaluate("document.documentElement.scrollWidth")
    log("  모바일 폼 overflow: scrollWidth=%s innerWidth=%s" % (sw2, await page.evaluate("window.innerWidth")))
    assert_true(sw2 <= iw + 1, "모바일 요청 폼 가로 넘침 없음")
    assert_true(await page.locator("[data-act='place-bulk-open']").is_visible(), "모바일 여러 장소 한 번에 추가 버튼")
    await page.click("[data-act='place-bulk-open']")
    await page.wait_for_selector("#placeBulkBox:not([hidden])", timeout=5000)
    await page.fill("#placeBulkText", "여의도 IFC몰, 용산 CGV")
    assert_true("2곳" in await page.locator("#placeBulkCount").inner_text(), "모바일 일괄 장소 개수 2곳")
    sw_bulk = await page.evaluate("document.documentElement.scrollWidth")
    assert_true(sw_bulk <= iw + 1, "모바일 일괄 추가 박스 가로 넘침 없음")
    await page.screenshot(path=snap("v5-m05b-form-bulk.png"))
    await page.click("[data-act='place-bulk-apply']")
    await page.wait_for_timeout(350)
    mrows = page.locator("#placeSets .place-row")
    assert_eq(await mrows.count(), 2, "모바일 일괄 추가: 빈 첫 카드 채움 + 1개 추가 = 2개")
    assert_eq(await mrows.nth(0).locator(".mset-place").input_value(), "여의도 IFC몰", "모바일 빈 첫 카드에 첫 장소 채움")
    assert_eq(await mrows.nth(1).locator(".mset-place").input_value(), "용산 CGV", "모바일 두 번째 장소 추가")
    assert_true(abs(float(await mrows.nth(0).locator(".mset-lat").input_value()) - 37.5253) < 1e-3, "모바일 자동 좌표 1")
    assert_true(abs(float(await mrows.nth(1).locator(".mset-lat").input_value()) - 37.5296) < 1e-3, "모바일 자동 좌표 2")
    # 지도에서 미세 조정 펼침
    await page.locator("#placeSets .mset-geo summary").first.click()
    await page.wait_for_timeout(1200)
    assert_true(await page.locator("#placeSets .mset-map.leaflet-container").count() >= 1, "모바일 폼 미니 지도 표시")
    await page.screenshot(path=snap("v5-m05-form.png"))
    await page.click("#modalFoot [data-act='modal-close']")
    await page.wait_for_selector("#overlay", state="hidden")

    # unlocated section visible in map tab
    await page.click(".tabbar [data-act='view'][data-v='map']")
    await page.wait_for_timeout(500)
    assert_eq(await page.locator("#mapUnlocated .unloc-item").count(), 2, "모바일 위치 미지정 장소 2곳 안내")

    check_no_page_errors(errs, cerrs, "mobile", allow_console=("workers.dev", "bpco1-push", "ERR_FAILED", "net::ERR"))
    log("mobile: OK — errors: page=%d console=%d" % (len(errs), len(cerrs)))
    await ctx.close()

async def live_read_flow(browser, nomi):
    """실제 운영 DB는 읽기(GET)만 — 수정 요청은 라우트에서 차단한다."""
    ctx = await prep_context(browser, mock=None, nomi=nomi, width=1440, height=900)
    page = await ctx.new_page()
    errs, cerrs = [], []
    await attach_error_collectors(page, errs, cerrs, ignore=("workers.dev", "bpco1-push", "ERR_FAILED"))
    non_get = []
    page.on("request", lambda r: non_get.append((r.method, r.url)) if (SUPA_HOST in r.url and r.method != "GET") else None)
    await login(page, LOCAL)
    await page.wait_for_selector(".req-card", timeout=25000)
    n = await page.locator(".req-card").count()
    log("live-read: 목록 카드", n, "개 (읽기 전용)")
    assert_true(n >= 8, "라이브 요청 목록 로드(8건 이상)")
    # 기대값: 지도 전체 필터(취소됨 제외)의 placeSets
    exp = await page.evaluate("""() => {
        const f = window.__bpco.map.filters.find(x => x.key === 'all');
        const out = [];
        window.__bpco.state.requests.filter(r => f.test(r)).forEach(r => {
            (r.placeSets || []).forEach((s, i) => out.push({key: r.code + ':' + i, place: String(s.place || '').trim(), lat: s.lat, lng: s.lng}));
        });
        return out;
    }""")
    named = [x for x in exp if x["place"]]
    empty = [x for x in exp if not x["place"]]
    log("  라이브 지도 기대: 장소명 있는 placeSet", len(named), "| 장소명 미입력", len(empty))
    await page.click(".header-nav [data-act='view'][data-v='map']")
    await page.wait_for_selector("#viewMap", state="visible")
    await page.wait_for_selector("#mapCanvas .bpco-pin", timeout=12000)
    # 지도 탭을 열면 좌표 없는 기존 행도 장소명으로 자동 위치 연결(사전 즉시 / 미등록은 Nominatim)
    try:
        await page.wait_for_function("(n) => document.querySelectorAll('#mapCanvas .bpco-pin').length >= n", arg=len(named), timeout=15000)
    except Exception:
        pass
    await page.wait_for_timeout(1800)
    pins = await page.locator("#mapCanvas .bpco-pin").count()
    unloc = await page.locator("#mapUnlocated .unloc-item").count()
    route_txt = await page.locator("#mapRouteList").inner_text()
    unloc_txt = await page.locator("#mapUnlocated").inner_text()
    log("  라이브 지도:", await page.locator("#mapCount").inner_text(), "| 핀", pins, "| 미지정", unloc,
        "| 총:", await page.locator("#mapTotal").inner_text())
    log("  라이브 동선:", route_txt.replace("\n", " | ")[:420])
    assert_eq(pins, len(named), "좌표 없던 기존 장소까지 자동 위치 연결 핀 수")
    assert_eq(unloc, len(empty), "장소명이 없는 기존 장소만 위치 미지정으로 남음")
    for kw in ("여의도 IFC몰", "용산 CGV", "월드타워", "도산", "이태원"):
        assert_true(kw in route_txt, "라이브 자동 연결 동선에 포함: " + kw)
    assert_true("자동" in route_txt, "라이브 자동 연결 장소 표시")
    for e in empty:
        assert_true(e["key"].split(":")[0] in unloc_txt, "장소명 미입력 행은 미지정 목록에 표시: " + e["key"])
    # 자동 연결 상세 배지
    await page.locator("#mapRouteList .route-main").first.click()
    await page.wait_for_selector(".map-detail .map-detail-title")
    await page.wait_for_timeout(300)
    log("  라이브 선택 상세:", (await page.locator(".map-detail .map-detail-addr").inner_text()).replace("\n", " ")[:100])
    assert_eq(await page.locator(".map-detail .map-auto-tag").count(), 1, "라이브 자동 연결 장소 상세에 '자동 위치 연결' 배지")
    await page.screenshot(path=snap("v5-l01-live-map-auto.png"))
    # legacy drawer opens without error
    await page.click(".header-nav [data-act='view'][data-v='list']")
    await page.locator(".req-card").first.click()
    await page.wait_for_selector("#drawer.open")
    await page.wait_for_timeout(700)
    assert_true(await page.locator("#drawer .place-card").count() >= 1, "기존 요청서 장소 카드 표시")
    await page.screenshot(path=snap("v5-l02-live-legacy-drawer.png"))
    await page.click("#drawer [data-act='close-drawer']")
    assert_eq(len(non_get), 0, "라이브 읽기 전용 검증 중 쓰기 요청 없음")
    check_no_page_errors(errs, cerrs, "live-read", allow_console=("workers.dev", "bpco1-push", "ERR_FAILED", "net::ERR"))
    log("live-read: OK — 쓰기 요청 0건, page=%d console=%d" % (len(errs), len(cerrs)))
    await ctx.close()

async def main():
    mock_only = "--mock" in sys.argv
    from playwright.async_api import async_playwright
    httpd = start_server()
    mock = MockBackend()
    nomi = MockNominatim()
    log("local server:", LOCAL, "| Supabase·Nominatim은 mock으로 대체 (실 DB 무변경)")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            await desktop_flow(browser, mock, nomi)
            await mobile_flow(browser, MockBackend(), nomi)
            if not mock_only:
                await live_read_flow(browser, nomi)
        finally:
            await browser.close()
    log("ALL OK")
    log("required screenshots:", REQUIRED_DESKTOP, "|", REQUIRED_MOBILE)

if __name__ == "__main__":
    asyncio.run(main())
