"""1회 체험 관리 사이드바: 창 기하·브리지·화면 구조 테스트.

- 사이드바를 펼치면 오른쪽 끝(계산기 오른쪽 가장자리)을 고정한 채 왼쪽으로 넓어지고,
  접으면 제자리로 돌아온다. 모니터 왼쪽 끝을 넘으면 안쪽으로 밀린다.
- app.Api 의 trials_* 메서드가 trials.json 을 실제로 읽고 쓴다.
- index.html 에 확정 사양(2줄 입력 폼·필터 순서·1px 표·오늘 행 강조·999px 버튼)이 남아 있다.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app  # noqa: E402
import trials  # noqa: E402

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
        # 344 + 636 = 980 — 창이 정확히 두 패널 폭의 합이다(카드 잘림 방지로 344).
        self.assertEqual(PW, 636)
        self.assertEqual(CALC_W + PW, 980)

    def test_expand_keeps_right_edge(self):
        x, y, w, h = app.panel_geometry(1000, 300, CALC_W, CALC_H, PW, True, WORK)
        self.assertEqual((x + w, y + h), (1000 + CALC_W, 300 + CALC_H))
        self.assertEqual((x, y, w, h), (1000 + CALC_W - (CALC_W + PW), 300, CALC_W + PW, CALC_H))

    def test_collapse_restores_calculator_position(self):
        x, y, w, h = app.panel_geometry(364, 300, CALC_W + PW, CALC_H, PW, False, WORK)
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
        item = self.save()["trials"][0]
        out = self.api.trials_toggle({"id": item["id"], "field": "paid"})
        self.assertTrue(out["ok"])
        self.assertTrue(out["trials"][0]["paid"])
        out = self.api.trials_toggle({"id": item["id"], "field": "status"})
        self.assertEqual(out["trials"][0]["status"], "registered")

    def test_toggle_unknown_field(self):
        item = self.save()["trials"][0]
        self.assertFalse(self.api.trials_toggle({"id": item["id"], "field": "name"})["ok"])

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


if __name__ == "__main__":
    unittest.main()
