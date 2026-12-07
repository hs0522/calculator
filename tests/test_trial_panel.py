"""1회 체험 관리 사이드바: 창 기하·브리지·화면 구조 테스트.

- 사이드바를 펼치면 오른쪽 끝(계산기 오른쪽 가장자리)을 고정한 채 왼쪽으로 넓어지고,
  접으면 제자리로 돌아온다. 모니터 왼쪽 끝을 넘으면 안쪽으로 밀린다.
- app.Api 의 trials_* 메서드가 trials.json 을 실제로 읽고 쓴다.
- index.html 에 확정 사양(2줄 입력 폼·필터 순서·1px 표·오늘 행 강조·999px 버튼)이 남아 있다.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app  # noqa: E402
import trials  # noqa: E402

WEB = os.path.join(ROOT, "web")

try:  # 윈도우 CI 에는 없을 수 있다(없으면 그 테스트만 건너뛴다).
    from playwright.sync_api import sync_playwright  # noqa: E402

    HAVE_PLAYWRIGHT = True
except Exception:  # noqa: BLE001
    HAVE_PLAYWRIGHT = False

WORK = (0, 0, 1920, 1040)
LEFT_MONITOR_WORK = (-1920, 0, 0, 1040)
PW = app.TRIAL_PANEL_WIDTH
CALC_W, CALC_H = app.DEFAULT_SIZE


class _StandIn:
    window = None
    always_on_top = True


def read_web() -> str:
    with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as fp:
        return fp.read()


class TestPanelGeometry(unittest.TestCase):
    def test_panel_width_matches_calculator_sum(self):
        # 344 + 760 = 1104 — 창이 정확히 두 패널 폭의 합이다(카드 잘림 방지로 344).
        # v1.1.6: 비고 열·입력칸을 넓히려고 사이드바를 636 → 760 으로 확장.
        self.assertEqual(PW, 760)
        self.assertEqual(CALC_W + PW, 1104)

    def test_expand_keeps_right_edge(self):
        x, y, w, h = app.panel_geometry(1000, 300, CALC_W, CALC_H, PW, True, WORK)
        self.assertEqual((x + w, y + h), (1000 + CALC_W, 300 + CALC_H))
        self.assertEqual((x, y, w, h), (1000 + CALC_W - (CALC_W + PW), 300, CALC_W + PW, CALC_H))

    def test_collapse_restores_calculator_position(self):
        x, y, w, h = app.panel_geometry(1000 - PW, 300, CALC_W + PW, CALC_H, PW, False, WORK)
        self.assertEqual((x, y, w, h), (1000, 300, CALC_W, CALC_H))

    def test_height_never_changes(self):
        _, _, _, h1 = app.panel_geometry(1000, 300, CALC_W, CALC_H, PW, True, WORK)
        _, _, _, h2 = app.panel_geometry(1000, 300, CALC_W, CALC_H, PW, False, WORK)
        self.assertEqual(h1, h2)
        self.assertEqual(h1, CALC_H)

    def test_clamped_at_left_screen_edge(self):
        # 모니터 왼쪽 끝에서는 계산기가 오른쪽으로 밀려도 창이 화면 밖으로 나가지 않는다.
        x, y, w, h = app.panel_geometry(100, 300, CALC_W, CALC_H, PW, True, WORK)
        self.assertEqual(x, 0)
        self.assertEqual(x + w, CALC_W + PW)
        self.assertEqual(y, 300)

    def test_clamped_at_right_screen_edge(self):
        x, y, w, h = app.panel_geometry(1900, 300, CALC_W, CALC_H, PW, True, WORK)
        self.assertEqual(x + w, 1920)
        self.assertEqual(w, CALC_W + PW)

    def test_clamped_vertically(self):
        _, y, _, h = app.panel_geometry(500, 1020, CALC_W, CALC_H, PW, True, WORK)
        self.assertEqual(y + h, 1040)

    def test_second_monitor_on_the_left(self):
        # 왼쪽 보조 모니터의 음수 좌표도 화면 안이면 그대로 쓴다.
        x, _, w, _ = app.panel_geometry(-500, 200, CALC_W, CALC_H, PW, True, LEFT_MONITOR_WORK)
        self.assertEqual(x + w, -500 + CALC_W)
        self.assertGreaterEqual(x, -1920)

    def test_unknown_screen_keeps_geometry(self):
        x, y, w, h = app.panel_geometry(700, 200, CALC_W, CALC_H, PW, True, None)
        self.assertEqual((x, y, w, h), (700 + CALC_W - (CALC_W + PW), 200, CALC_W + PW, CALC_H))

    def test_bad_coordinates_return_none(self):
        self.assertIsNone(app.panel_geometry(None, 300, CALC_W, CALC_H, PW, True, WORK))
        self.assertIsNone(app.panel_geometry("x", 300, CALC_W, CALC_H, PW, True, WORK))

    def test_collapse_never_gets_narrower_than_min_width(self):
        _, _, w, _ = app.panel_geometry(1000, 300, CALC_W, CALC_H, PW, False, WORK)
        self.assertGreaterEqual(w, app.MIN_SIZE[0])


class TestTrialApi(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "trials.json")
        real = trials.TrialStore
        self._patch = mock.patch("app.trials.TrialStore", lambda *a, **k: real(self.path))
        self._patch.start()
        self.api = app.Api(_StandIn())

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def save(self, **over):
        payload = {
            "kind": "personal", "instructor": "김태희", "manager": "박실장",
            "date": "2026-12-07", "time": "11:00", "name": "정하은", "phone": "01077401290",
            "memo": "산후 회복",
        }
        payload.update(over)
        return self.api.trials_save(payload)

    def test_list_empty(self):
        out = self.api.trials_list()
        self.assertTrue(out["ok"])
        self.assertEqual(out["trials"], [])
        self.assertIn("today", out)

    def test_save_then_list(self):
        out = self.save()
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["trials"]), 1)
        self.assertEqual(out["trials"][0]["phone_text"], "010-7740-1290")
        self.assertEqual(self.api.trials_list()["trials"][0]["name"], "정하은")

    def test_save_validation_error(self):
        out = self.api.trials_save({"name": "", "date": "2026-12-07"})
        self.assertFalse(out["ok"])
        self.assertIn("이름", out["error"])

    def test_update_and_delete(self):
        first = self.save()["trials"][0]
        changed = self.api.trials_save(dict(first, name="정하은(변경)"))
        self.assertTrue(changed["ok"])
        self.assertEqual(changed["trials"][0]["name"], "정하은(변경)")
        deleted = self.api.trials_delete({"id": first["id"]})
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["trials"], [])

    def test_delete_unknown(self):
        out = self.api.trials_delete({"id": "없는ID"})
        self.assertFalse(out["ok"])

    def test_toggle(self):
        item = self.save(date="2027-01-05")["trials"][0]
        out = self.api.trials_toggle({"id": item["id"], "field": "paid"})
        self.assertTrue(out["ok"])
        self.assertTrue(out["trials"][0]["paid"])
        out = self.api.trials_toggle({"id": item["id"], "field": "status"})
        self.assertEqual(out["trials"][0]["status"], "registered")

    def test_cancelled_is_rejected_for_paid_toggle(self):
        item = self.save(status="cancelled", date="2027-01-05")["trials"][0]
        out = self.api.trials_toggle({"id": item["id"], "field": "paid"})
        self.assertFalse(out["ok"])
        self.assertIn("취소", out["error"])
        self.assertFalse(self.api.trials_list()["trials"][0]["paid"])
        # 등록여부는 취소에서 다음 칸으로 넘어간다.
        moved = self.api.trials_toggle({"id": item["id"], "field": "status"})
        self.assertEqual(moved["trials"][0]["status"], "pre")

    def test_set_korean_ime_is_safe_off_windows(self):
        out = self.api.set_korean_ime()
        self.assertIsInstance(out, bool)
        if sys.platform != "win32":
            self.assertFalse(out)

    def test_toggle_unknown_field(self):
        item = self.save()["trials"][0]
        self.assertFalse(self.api.trials_toggle({"id": item["id"], "field": "name"})["ok"])

    # v1.1.7: 브리지가 늦게 붙기 전 화면이 localStorage 에 남긴 기록 병합 ----------
    def test_import_merges_local_records_without_duplicates(self):
        self.save(name="정하은")           # trials.json 에 이미 있는 건
        local = [
            {"id": "tlocal", "kind": "personal", "name": "임시기록", "date": "2026-12-08",
             "time": "11:00", "phone": "01011112222", "created_at": "2026-12-07T10:00:00"},
            {"id": "tdup", "kind": "personal", "name": "정하은", "date": "2026-12-07", "time": "11:00"},
        ]
        out = self.api.trials_import({"trials": local})
        self.assertTrue(out["ok"])
        self.assertEqual((out["moved"], out["skipped"]), (1, 1))
        self.assertEqual(sorted(t["name"] for t in out["trials"]), ["임시기록", "정하은"])
        # 옮긴 기록은 원래 만든 시각을 그대로 살린다.
        imported = [t for t in out["trials"] if t["name"] == "임시기록"][0]
        self.assertEqual(imported["created_at"], "2026-12-07T10:00:00")

    def test_import_twice_does_not_grow(self):
        local = [{"kind": "group", "name": "박민서", "date": "2026-12-09", "time": "19:00"}]
        first = self.api.trials_import({"trials": local})
        second = self.api.trials_import({"trials": local})
        self.assertEqual((first["moved"], second["moved"]), (1, 0))
        self.assertEqual(second["skipped"], 1)
        self.assertEqual(len(second["trials"]), 1)

    def test_import_skips_broken_records(self):
        out = self.api.trials_import(
            {"trials": [{"name": ""}, "nonsense", {"name": "한지민", "date": "2026-12-10"}]}
        )
        self.assertTrue(out["ok"])
        self.assertEqual((out["moved"], out["skipped"]), (1, 2))

    def test_import_without_payload_is_safe(self):
        out = self.api.trials_import()
        self.assertTrue(out["ok"])
        self.assertEqual(out["trials"], [])
        self.assertEqual(out["moved"], 0)

    def test_panel_toggle_without_window_is_safe(self):
        # 창이 아직 없을 때(부팅 전·테스트 환경)는 상태만 바꾸고 조용히 돌아온다.
        widget = app.Widget()
        out = app.Api(widget).set_trials_panel(True)
        self.assertFalse(out["ok"])
        self.assertTrue(out["open"])
        self.assertTrue(widget.panel_open)
        self.assertFalse(app.Api(widget).set_trials_panel(False)["open"])


class TestWebStructure(unittest.TestCase):
    def setUp(self):
        self.html = read_web()

    @staticmethod
    def section(html: str, start: str, end: str) -> str:
        at = html.index(start)
        return html[at:html.index(end, at)]

    def test_panel_and_handles_exist(self):
        for needle in ('id="tpanel"', 'id="t-body"', 'id="t-open"', 'id="t-close"', 'id="t-search"'):
            self.assertIn(needle, self.html)

    def test_two_row_five_column_form(self):
        form = self.section(self.html, '<form class="tform"', "</form>")
        self.assertIn("tline r1", form)
        self.assertIn("tline r2", form)
        for field in ('id="t-kind"', 'id="t-instructor"', 'id="t-manager"', 'id="t-date"',
                      'id="t-time"', 'id="t-name"', 'id="t-phone"', 'id="t-memo"'):
            self.assertIn(field, form)
        self.assertIn('id="t-save"', form)
        self.assertIn('id="t-cancel"', form)
        # 1줄 5칸, 2줄(이름·휴대폰·비고) 이다.
        self.assertRegex(self.html, r"\.tline\.r1\{grid-template-columns:[^}]*\}")
        self.assertIn(".tline.r2{grid-template-columns:3fr 3fr 6fr", self.html)
        # 레이블·요약 바·새 체험 추가 버튼·엑셀 내보내기 없음
        for gone in ("새 체험 추가", "엑셀", "내보내기"):
            self.assertNotIn(gone, self.html)

    def test_filter_order_and_wording(self):
        filters = self.section(self.html, '<div class="tfilters"', "</div>\n\n    <div class=\"ttable\"")
        order = [m.group(1) for m in re.finditer(r'data-(?:kind|status)="(\w+)"', filters)]
        self.assertEqual(order, ["personal", "group", "all", "today", "unpaid", "unregistered"])
        # `오늘예정` 은 가운뎃점 없이 한 낱말, 뒤에 숫자
        self.assertIn("오늘예정", self.html)
        self.assertNotIn("오늘·예정", self.html)
        self.assertIn("이름 또는 전화번호로 검색", self.html)

    def test_table_columns_and_today_highlight(self):
        head = self.section(self.html, '<div class="thead"', "</div>")
        for label in ("체험일시", "구분", "이름 · 연락처", "입금", "등록", "담당강사", "담당자", "비고"):
            self.assertIn(label, head)
        self.assertIn(".trow.is-today{background:#F4F5FE", self.html)
        self.assertIn(".trow.is-today .c-date b{color:#4F46E5", self.html)
        # 오늘 행에 `오늘` 뱃지 글씨는 넣지 않는다(배경·날짜색만).
        row_fn = self.section(self.html, "function rowHtml", "\n  function render")
        self.assertNotIn("오늘", row_fn)
        self.assertIn("is-today", row_fn)

    def test_memo_column_is_left_aligned(self):
        self.assertIn(".th.memo{text-align:left", self.html)
        self.assertRegex(self.html, r"\.c-memo\{[^}]*text-align:left")
        # 나머지 칸은 가운데 정렬
        self.assertRegex(self.html, r"\.c\{[^}]*justify-content:center")

    def test_buttons_are_pill_shaped(self):
        # 저장·수정·취소와 필터·뱃지 모두 999px 알약형(만료일/환불 세그먼트와 통일).
        self.assertRegex(self.html, r"\.tbtn\{[^}]*border-radius:999px")
        self.assertRegex(self.html, r"\.fchip\{[^}]*border-radius:999px")
        self.assertRegex(self.html, r"\.badge\{[^}]*border-radius:999px")
        self.assertRegex(self.html, r"\.seg-btn\{[^}]*border-radius:999px")
        self.assertIn('.tbtn.primary{background:var(--accent)', self.html)

    def test_three_tabs_without_title(self):
        bar = self.section(self.html, '<header class="bar"', "</header>")
        self.assertNotIn("필라테스 계산기", bar)
        labels = re.findall(r'data-tab="(\w+)"', bar)
        self.assertEqual(labels, ["clock", "date", "refund"])
        self.assertIn("현재시간", bar)
        for keep in ('class="drag pywebview-drag-region"', 'id="btn-pin"', 'id="btn-min"', 'id="btn-close"'):
            self.assertIn(keep, bar)

    def test_clock_tab_runs_every_second(self):
        self.assertIn('id="clock-hm"', self.html)
        self.assertIn('id="clock-sec"', self.html)
        self.assertIn('id="clock-date"', self.html)
        self.assertIn("function tickClock", self.html)
        self.assertIn("1000 - (Date.now() % 1000)", self.html)
        self.assertIn("setTimeout(tickClock", self.html)

    def test_local_storage_fallback_present(self):
        self.assertIn("pilates.trials.v1", self.html)
        self.assertIn("function localUpsert", self.html)
        self.assertIn("function readLocal", self.html)


class TestTimeSelect(unittest.TestCase):
    """v1.1.5: 시간은 직접 타이핑하지 않고 07:00~22:00 30분 단위 목록에서 고른다."""

    def setUp(self):
        self.html = read_web()

    def test_time_field_is_a_select(self):
        form = TestWebStructure.section(self.html, '<form class="tform"', "</form>")
        self.assertRegex(form, r'<select class="fld tm" id="t-time"[^>]*>')
        self.assertNotIn('id="t-time" inputmode="numeric"', self.html)
        self.assertIn('<option value="10:00" selected>10:00</option>', form)

    def test_options_cover_0700_to_2200_every_30_minutes(self):
        self.assertIn("const TIME_START = 7 * 60, TIME_END = 22 * 60, TIME_STEP = 30, DEFAULT_TIME = \"10:00\"", self.html)
        self.assertIn("buildTimeOptions()", self.html)
        self.assertIn("setTimeValue(DEFAULT_TIME)", self.html)
        self.assertIn("function ensureTimeOption", self.html)  # 14:20 같은 예전 값 보존
        self.assertIn('opt.dataset.temp = "1"', self.html)
        # 직접 타이핑하게 만들던 예전 input/blur 정규화는 없어졌다.
        self.assertNotIn('IN.time.addEventListener("input"', self.html)
        self.assertNotIn('IN.time.addEventListener("blur"', self.html)

    def test_select_tm_uses_chevron_not_clock(self):
        self.assertIn("select.fld.tm{", self.html)
        self.assertNotRegex(self.html, r"\.fld\.tm\{[^}]*circle cx='8'")


class TestKoreanIme(unittest.TestCase):
    """v1.1.5: 한글 칸에 포커스가 들어오면 윈도우 IME 를 한글 모드로 맞춘다."""

    def setUp(self):
        self.html = read_web()

    def test_only_korean_fields_trigger_ime(self):
        self.assertIn('const KOREAN_FIELDS = ["name", "instructor", "manager", "memo"];', self.html)
        self.assertIn('call("set_korean_ime")', self.html)
        self.assertNotIn('call("set_korean_ime", ', self.html)
        # 숫자·날짜·시간 칸에는 걸지 않는다.
        for skip in ('IN.phone.addEventListener("focus"', 'IN.date.addEventListener("focus"',
                     'IN.time.addEventListener("focus"'):
            self.assertNotIn(skip, self.html)

    def test_bridge_exposes_ime_method(self):
        self.assertTrue(callable(getattr(app.Api, "set_korean_ime", None)))
        self.assertIsInstance(app.Api(_StandIn()).set_korean_ime(), bool)

    def test_ime_windows_path_is_guarded(self):
        # 윈도우 경로가 터져도 JS 응답은 끊기지 않고 False 만 돌아온다.
        with mock.patch.object(app.sys, "platform", "win32"), mock.patch.object(
            app, "_korean_ime_via_context", side_effect=RuntimeError("no imm32")
        ), mock.patch.object(app, "_korean_ime_via_default_window", side_effect=RuntimeError("no imm32")):
            self.assertFalse(app.set_korean_ime())
        # 두 번째 방법(기본 IME 창)으로 성공하면 True.
        with mock.patch.object(app.sys, "platform", "win32"), mock.patch.object(
            app, "_korean_ime_via_context", return_value=False
        ), mock.patch.object(app, "_korean_ime_via_default_window", return_value=True):
            self.assertTrue(app.set_korean_ime())

    def test_korean_mode_keeps_other_bits(self):
        # 이미 한글 모드면 그대로, 영문이나 다른 설정이 섞여 있으면 한글 비트만 켠다.
        self.assertEqual(app._korean_mode(0x0001), 0x0001)
        self.assertEqual(app._korean_mode(0x0000), 0x0001)
        self.assertEqual(app._korean_mode(0x0210), 0x0211)
        self.assertEqual(app._korean_mode(0x0003), 0x0001)


class TestCancelledState(unittest.TestCase):
    """v1.1.5: 등록여부 `취소` — 입금 칸도 취소로 보이고 미입금 목록에서 빠진다."""

    def setUp(self):
        self.html = read_web()

    def test_status_cycle_includes_cancelled(self):
        self.assertIn('const STATUS_CYCLE = ["pre", "registered", "thinking", "none", "cancelled"];', self.html)
        self.assertIn('const STATUS_PAST_CYCLE = ["registered", "thinking", "none", "cancelled"];', self.html)
        self.assertIn('cancelled: "취소"', self.html)
        self.assertIn(".b-st-cancelled{background:#F1F2F6; color:#8A91A2;}", self.html)
        self.assertIn(".b-paid-cancelled{background:#F1F2F6; color:#8A91A2;}", self.html)

    def test_paid_badge_shows_cancelled(self):
        row = TestWebStructure.section(self.html, "function rowHtml", "\n  function render")
        self.assertIn("b-paid-cancelled", row)
        self.assertIn('paidCancelled ? "취소"', row)
        self.assertIn("effectiveStatus(t)", row)

    def test_unpaid_filter_and_toggle_skip_cancelled(self):
        self.assertIn('effectiveStatus(t) !== "cancelled"', self.html)
        self.assertIn("등록여부가 취소인 건은 입금을 바꿀 수 없습니다", self.html)

    def test_past_trial_uses_effective_status(self):
        self.assertIn("function effectiveStatus", self.html)
        self.assertIn("function isPast", self.html)


class TestBridgeWaitFix(unittest.TestCase):
    """v1.1.7: pywebview 5.4 는 로컬 HTML 도 http://127.0.0.1 로 서빙한다.

    그래서 `http` 를 미리보기로 짐작해 브리지 대기를 100ms 로 줄이면 실제 앱에서
    trials.json 대신 사라지는 localStorage 로 빠진다(호선 님 체험 기록이 빈 화면이 된 원인).
    """

    def setUp(self):
        self.html = read_web()
        self.panel = self.html[self.html.index("1회 체험 관리 사이드바") :]

    def test_protocol_shortcut_is_gone(self):
        self.assertNotIn("httpPreview ? 2 : 30", self.html)
        self.assertNotIn("const tries =", self.panel)

    def test_panel_waits_long_enough_for_bridge(self):
        self.assertIn("const BRIDGE_WAIT_MS = 5000;", self.panel)
        self.assertIn("waitForBridge(bridgeWaitMs())", self.panel)
        # 미리보기용 테스트에서만 대기 시간을 줄일 수 있다.
        self.assertIn("window.__PILATES_BRIDGE_WAIT_MS", self.panel)

    def test_panel_takes_late_bridge(self):
        self.assertIn('window.addEventListener("pywebviewready", () => { void onBridgeReady(); });', self.panel)
        self.assertIn("state.usingLocal", self.panel)
        self.assertIn('call("trials_import"', self.panel)
        self.assertIn("function syncFromBridge", self.panel)

    def test_failed_bridge_call_is_loud(self):
        # 읽기 실패는 목록을 비우지 않고, 쓰기 실패는 임시 저장으로 갈라지지 않게 막고 알린다.
        self.assertIn('if (!out || !out.ok || !Array.isArray(out.trials)) {', self.panel)
        self.assertIn("const LOCAL_WRITE_BLOCKED", self.panel)
        self.assertEqual(self.panel.count("showToast(LOCAL_WRITE_BLOCKED, true);"), 3)


class TestDefaultClockTab(unittest.TestCase):
    """앱을 켜면 `만료일` 이 아니라 `현재시간` 탭이 먼저 뜬다."""

    def setUp(self):
        self.html = read_web()

    def test_clock_button_is_active_in_markup(self):
        bar = TestWebStructure.section(self.html, '<header class="bar"', "</header>")
        self.assertIn('<button class="seg-btn is-active" data-tab="clock" type="button">현재시간</button>', bar)
        self.assertNotIn('class="seg-btn is-active" data-tab="date"', bar)

    def test_clock_panel_is_the_visible_one(self):
        self.assertIn('<main id="main" class="is-clock">', self.html)
        self.assertIn('<section class="clockface" id="panel-clock">', self.html)
        # 다른 탭 내용은 첫 프레임부터 감춰 둔다(잠깐 산작이지 않게).
        self.assertIn('<section class="result" id="result-panel" hidden>', self.html)
        self.assertIn('<div class="startblock" id="panel-date" hidden>', self.html)
        self.assertIn('<section class="card" id="membership" hidden>', self.html)
        self.assertIn('<div class="rows" id="date-block" hidden>', self.html)

    def test_script_starts_on_clock(self):
        self.assertIn('let tab = "clock";', self.html)
        self.assertIn('switchTab("clock");', self.html)


# ---------------------------------------------------------------------------
# 실제 브라우저(Playwright)로 늦게 붙는 브리지를 재현한다.
# pywebview 5.4 와 같이 http://127.0.0.1:<포트> 에서 web/index.html 을 서빙한다.
# ---------------------------------------------------------------------------

LOCAL_RECORD = {
    "id": "tlocal1", "kind": "personal", "instructor": "김태희", "manager": "박실장",
    "date": "2026-12-08", "time": "11:00", "name": "임시기록", "phone": "01011112222",
    "memo": "브리지 없이 저장", "paid": False, "status": "pre",
    "created_at": "2026-12-07T10:00:00", "updated_at": "2026-12-07T10:00:00",
}

JSON_RECORDS = [
    {"id": "a1", "kind": "group", "instructor": "", "manager": "박실장", "date": "2026-12-09",
     "time": "19:00", "name": "정하은", "phone": "01077401290", "memo": "",
     "paid": False, "status": "pre"},
    {"id": "a2", "kind": "personal", "instructor": "김태희", "manager": "", "date": "2026-12-10",
     "time": "10:00", "name": "박민서", "phone": "", "memo": "",
     "paid": True, "status": "registered"},
]

BRIDGE_MOCK = """
(trialsJson) => {
  const trials = trialsJson.map((t) => Object.assign({}, t));
  window.__calls = [];
  const stamp = (x) => [x.name, x.date, x.time].join("|");
  window.pywebview = {api: {
    presets: () => ({ok: true, presets: []}),
    trials_list: () => {
      window.__calls.push("trials_list");
      return {ok: true, trials: trials.slice(), counts: {}, today: "2026-12-07"};
    },
    trials_import: (payload) => {
      window.__calls.push("trials_import");
      let moved = 0, skipped = 0;
      ((payload && payload.trials) || []).forEach((t) => {
        if (trials.some((x) => stamp(x) === stamp(t))) { skipped += 1; return; }
        trials.push(Object.assign({}, t, {id: "m" + trials.length}));
        moved += 1;
      });
      return {ok: true, trials: trials.slice(), moved: moved, skipped: skipped};
    },
    trials_save: () => ({ok: true, trials: trials.slice()}),
    trials_toggle: () => ({ok: true, trials: trials.slice()}),
    trials_delete: () => ({ok: true, trials: trials.slice()}),
    set_trials_panel: () => ({ok: true, open: true}),
    set_korean_ime: () => false,
    get_window_state: () => ({always_on_top: true}),
    check_update: () => ({ok: true, available: false}),
  }};
  return Object.keys(window.pywebview.api).length;
}
"""

FIRE_READY = "window.dispatchEvent(new Event('pywebviewready'))"


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # 조용히
        pass


class TestLateBridgeInBrowser(unittest.TestCase):
    """http origin 에서 브리지가 늦게 붙어도 trials.json 을 읽고, 임시 기록을 잃지 않는다."""

    @classmethod
    def setUpClass(cls):
        if not HAVE_PLAYWRIGHT:
            raise unittest.SkipTest("Playwright 가 설치되어 있지 않습니다")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=WEB))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.pw = None
        cls.browser = None
        try:
            cls.pw = sync_playwright().start()
            cls.browser = cls.pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            cls._shutdown()
            raise unittest.SkipTest(f"브라우저를 띄우지 못했습니다: {exc}")

    @classmethod
    def _shutdown(cls):
        if getattr(cls, "browser", None) is not None:
            try:
                cls.browser.close()
            except Exception:  # noqa: BLE001
                pass
            cls.browser = None
        if getattr(cls, "pw", None) is not None:
            try:
                cls.pw.stop()
            except Exception:  # noqa: BLE001
                pass
            cls.pw = None
        httpd = getattr(cls, "httpd", None)
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
            cls.httpd = None

    @classmethod
    def tearDownClass(cls):
        cls._shutdown()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1104, "height": 478})
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.context.close()

    # ---------- 도우미 ----------
    def open_page(self, init_script=None, wait_loaded=True):
        if init_script:
            self.page.add_init_script(init_script)
        self.page.goto(f"http://127.0.0.1:{self.port}/index.html")
        if wait_loaded:
            self.page.wait_for_function(
                "window.__trials && window.__trials.state.loaded === true", timeout=10000
            )
        return self.page

    def inject_bridge(self):
        self.page.evaluate(BRIDGE_MOCK, JSON_RECORDS)

    def names(self):
        return sorted(self.page.evaluate("window.__trials.state.all.map((t) => t.name)"))

    def local_items(self):
        return self.page.evaluate("JSON.parse(localStorage.getItem('pilates.trials.v1') || '[]')")

    # ---------- 테스트 ----------
    def test_bridge_after_100ms_is_used(self):
        """v1.1.6 은 http 라는 이유로 100ms 만 기다려 이 순간 이미 localStorage 로 갔다."""
        page = self.open_page(wait_loaded=False)   # 부팅이 도는 동안
        page.wait_for_timeout(250)                 # 100ms 를 훌쩍 넘은 뒤에 브리지가 붙는다
        self.inject_bridge()
        page.wait_for_function(
            "window.__trials && window.__trials.state.loaded === true"
            " && window.__trials.state.usingLocal === false",
            timeout=10000,
        )
        self.assertEqual(self.names(), ["박민서", "정하은"])
        # 브리지가 붙기 전에 localStorage 에 아무것도 쓰지 않았다.
        self.assertIsNone(page.evaluate("localStorage.getItem('pilates.trials.v1')"))
        self.assertEqual(self.errors, [])

    def test_late_event_swaps_to_json_and_keeps_typed_record(self):
        seed = json.dumps(json.dumps([LOCAL_RECORD], ensure_ascii=False))
        page = self.open_page(
            "window.__PILATES_BRIDGE_WAIT_MS = 0;\n"
            "try { localStorage.setItem('pilates.trials.v1', %s); } catch (e) {}" % seed
        )
        self.assertTrue(page.evaluate("window.__trials.state.usingLocal"))
        self.assertEqual(self.names(), ["임시기록"])

        self.inject_bridge()
        page.evaluate(FIRE_READY)
        page.wait_for_function("window.__trials.state.usingLocal === false", timeout=8000)

        self.assertIn("trials_list", page.evaluate("window.__calls"))
        self.assertIn("trials_import", page.evaluate("window.__calls"))
        # trials.json 이 우선이고, 그사이 적은 임시기록도 합쳐진다(덮어쓰지 않는다).
        self.assertEqual(self.names(), ["박민서", "임시기록", "정하은"])
        self.assertEqual(self.local_items(), [])

        page.click("#t-open")
        page.wait_for_selector("#t-body .trow", timeout=5000)
        self.assertEqual(page.eval_on_selector_all("#t-body .trow", "els => els.length"), 3)
        self.assertIn("임시기록", page.inner_text("#t-body"))
        self.assertEqual(self.errors, [])

    def test_repeated_event_does_not_duplicate(self):
        seed = json.dumps(json.dumps([LOCAL_RECORD], ensure_ascii=False))
        page = self.open_page(
            "window.__PILATES_BRIDGE_WAIT_MS = 0;\n"
            "try { localStorage.setItem('pilates.trials.v1', %s); } catch (e) {}" % seed
        )
        self.inject_bridge()
        page.evaluate(FIRE_READY)
        page.wait_for_function("window.__trials.state.usingLocal === false", timeout=8000)
        page.evaluate(FIRE_READY)
        page.wait_for_timeout(400)
        self.assertEqual(self.names(), ["박민서", "임시기록", "정하은"])
        self.assertEqual(page.evaluate("window.__calls").count("trials_list"), 1)

    def test_no_bridge_keeps_preview_local_storage(self):
        """브리지가 없는 미리보기(dev_server)는 그대로 localStorage 로 동작한다."""
        seed = json.dumps(json.dumps([LOCAL_RECORD], ensure_ascii=False))
        page = self.open_page(
            "window.__PILATES_BRIDGE_WAIT_MS = 0;\n"
            "try { localStorage.setItem('pilates.trials.v1', %s); } catch (e) {}" % seed
        )
        self.assertTrue(page.evaluate("window.__trials.state.usingLocal"))
        page.click("#t-open")
        page.wait_for_selector("#t-body .trow", timeout=5000)
        self.assertEqual(self.names(), ["임시기록"])
        self.assertEqual(self.errors, [])

    def test_clock_tab_is_open_on_start_with_fitted_width(self):
        page = self.open_page("window.__PILATES_BRIDGE_WAIT_MS = 0;")
        page.wait_for_function(
            "document.fonts && document.fonts.status === 'loaded'", timeout=10000
        )
        page.wait_for_timeout(200)
        self.assertEqual(page.evaluate("document.querySelector('.seg-btn.is-active').dataset.tab"), "clock")
        self.assertFalse(page.evaluate("document.getElementById('panel-clock').hidden"))
        self.assertTrue(page.evaluate("document.getElementById('result-panel').hidden"))
        self.assertTrue(page.evaluate("document.getElementById('membership').hidden"))
        # 폰트가 붙은 뒤 fitClockWidth 가 실제로 잰 값(자간·크기)을 남겼는지.
        self.assertTrue(page.evaluate("document.getElementById('clock-date').style.fontSize").endswith("px"))
        self.assertNotEqual(page.evaluate("document.getElementById('clock-date').textContent").strip(), "—")

        page.click("button[data-tab='date']")
        page.wait_for_timeout(150)
        self.assertFalse(page.evaluate("document.getElementById('result-panel').hidden"))
        self.assertTrue(page.evaluate("document.getElementById('panel-clock').hidden"))
        self.assertEqual(page.evaluate("document.querySelector('.seg-btn.is-active').dataset.tab"), "date")


if __name__ == "__main__":
    unittest.main()
