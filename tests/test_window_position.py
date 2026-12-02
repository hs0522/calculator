"""창 위치 저장·복원 회귀 테스트 (python -m unittest).

v1.0.4까지는 창을 최소화한 채로 닫으면 윈도우가 보고한 (-32000, -32000) 이
state.json 에 저장돼, 다음 실행 때 창이 화면 밖에서 열려 보이지 않았다. 보조
모니터를 뽑은 뒤 그 좌표가 남아도 같은 일이 생겼다. 두 경우가 되돌아가지
않도록 좌표 검증 규칙과 저장·복원 경로를 고정한다.
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app  # noqa: E402

FULL_HD = (0, 0, 1920, 1080)
DUAL_LEFT = (-1920, 0, 1920, 1080)  # 왼쪽에 붙인 보조 모니터까지 포함한 가상 화면
WORK_WITH_TASKBAR = (0, 0, 1920, 1040)  # 아래 작업표시줄 40px 을 뺀 작업 영역
TASKBAR_TOP = (0, 40, 1920, 1080)  # 작업표시줄을 위에 둔 경우
LEFT_MONITOR_WORK = (-1920, 0, 0, 1040)  # 왼쪽 보조 모니터의 작업 영역
WIDTH, HEIGHT = app.DEFAULT_SIZE


class TestPositionRules(unittest.TestCase):
    def test_minimized_sentinel_is_rejected(self):
        # 윈도우가 최소화 상태에서 보고하는 좌표
        self.assertFalse(app.is_position_visible(-32000, -32000, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(-32000, 100, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(100, -32000, screen=FULL_HD))

    def test_minus_ten_thousand_boundary_is_rejected(self):
        self.assertFalse(app.is_position_visible(-10000, 100, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(-10001, 100, screen=FULL_HD))
        # -10000 보다 크면 좌표 자체는 살아 있다(화면 판정은 따로 한다).
        self.assertTrue(app.is_position_visible(-9999, 100, screen=(-12000, 0, 1920, 1080)))

    def test_inside_single_monitor_is_accepted(self):
        self.assertTrue(app.is_position_visible(0, 0, screen=FULL_HD))
        self.assertTrue(app.is_position_visible(100, 120, screen=FULL_HD))
        self.assertTrue(app.is_position_visible(500, 400, screen=FULL_HD))

    def test_needs_eighty_pixels_visible(self):
        # 오른쪽 끝: 1920 - 80 = 1840 이면 딱 80px 보이고, 1841 부터는 모자란다.
        self.assertTrue(app.is_position_visible(1840, 100, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(1841, 100, screen=FULL_HD))
        # 아래쪽 끝
        self.assertTrue(app.is_position_visible(100, 1080 - 80, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(100, 1080 - 79, screen=FULL_HD))
        # 왼쪽/위로 걸쳐 있을 때
        self.assertFalse(app.is_position_visible(-WIDTH + 79, 100, screen=FULL_HD))
        self.assertTrue(app.is_position_visible(-WIDTH + 80, 100, screen=FULL_HD))

    def test_second_monitor_on_left_is_accepted(self):
        self.assertTrue(app.is_position_visible(-1800, 100, screen=DUAL_LEFT))
        self.assertTrue(app.is_position_visible(-1000, 300, screen=DUAL_LEFT))
        self.assertTrue(app.is_position_visible(-WIDTH + 80, 100, screen=DUAL_LEFT))

    def test_disconnected_second_monitor_is_rejected(self):
        # 보조 모니터(왼쪽, 오른쪽)를 뽑은 뒤 남은 좌표는 이제 화면 밖이다.
        self.assertFalse(app.is_position_visible(-1800, 100, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(2600, 200, screen=FULL_HD))

    def test_far_offscreen_is_rejected(self):
        self.assertFalse(app.is_position_visible(4000, 100, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(100, 2000, screen=FULL_HD))
        self.assertFalse(app.is_position_visible(-5000, -5000, screen=FULL_HD))

    def test_missing_or_non_numeric_coordinates_are_rejected(self):
        for value in (None, "100", "", [], {}, True, float("nan")):
            self.assertFalse(app.is_position_visible(value, 100, screen=FULL_HD), value)

    def test_float_coordinates_are_accepted(self):
        # pywebview 가 실수 좌표를 넘겨도 위치를 잃지 않는다.
        self.assertTrue(app.is_position_visible(200.4, 120.6, screen=FULL_HD))

    def test_unknown_screen_rejects_minimized_only(self):
        # 화면 정보를 못 얻는 환경(윈도우 아님·ctypes 실패)에서도 최소화 좌표는 버린다.
        self.assertFalse(app.is_position_visible(-32000, -32000, screen=None))
        self.assertFalse(app.is_position_visible(-10000, 100, screen=None))

    def test_virtual_screen_rect_runs_without_windows(self):
        rect = app.virtual_screen_rect()
        if sys.platform == "win32":
            self.assertIsNone(rect) if rect is None else self.assertEqual(len(rect), 4)
        else:
            self.assertIsNone(rect)


class TestClampAndSnap(unittest.TestCase):
    """화면 작업 영역 이탈 방지 + 가장자리 자석(v1.0.6)."""

    def clamp(self, x, y, rect=WORK_WITH_TASKBAR, w=WIDTH, h=HEIGHT, snap=app.SNAP_PX):
        return app.clamp_and_snap_position(x, y, w, h, rect, snap)

    def test_inside_is_kept(self):
        self.assertEqual(self.clamp(400, 300), (400, 300))

    def test_clamps_left_and_top(self):
        self.assertEqual(self.clamp(-120, -80), (0, 0))

    def test_clamps_right_and_bottom(self):
        self.assertEqual(self.clamp(1840, 900), (1920 - WIDTH, 1040 - HEIGHT))

    def test_bottom_stops_at_taskbar_top(self):
        # 작업표시줄 위로도 못 내려간다(1040 - 478 = 562).
        self.assertEqual(self.clamp(300, 2000)[1], 1040 - HEIGHT)

    def test_snaps_left_edge_within_fourteen_pixels(self):
        for offset in (0, 1, 14):
            self.assertEqual(self.clamp(offset, 300)[0], 0, offset)

    def test_does_not_snap_beyond_fourteen_pixels(self):
        self.assertEqual(self.clamp(15, 300)[0], 15)
        self.assertEqual(self.clamp(300, 300)[0], 300)

    def test_snaps_right_edge_within_fourteen_pixels(self):
        edge = 1920 - WIDTH
        for offset in (0, 1, 14):
            self.assertEqual(self.clamp(edge - offset, 300)[0], edge, offset)
        self.assertEqual(self.clamp(edge - 15, 300)[0], edge - 15)

    def test_snaps_top_edge(self):
        self.assertEqual(self.clamp(300, 0)[1], 0)
        self.assertEqual(self.clamp(300, 14)[1], 0)
        self.assertEqual(self.clamp(300, 15)[1], 15)

    def test_snaps_bottom_edge(self):
        edge = 1040 - HEIGHT
        self.assertEqual(self.clamp(300, edge)[1], edge)
        self.assertEqual(self.clamp(300, edge - 14)[1], edge)
        self.assertEqual(self.clamp(300, edge - 15)[1], edge - 15)

    def test_top_taskbar_work_area(self):
        # 작업표시줄을 위에 두면 top=40 이라 그 위로는 못 올라가고 40 에 붙는다.
        self.assertEqual(self.clamp(300, 10, rect=TASKBAR_TOP), (300, 40))
        self.assertEqual(self.clamp(300, 60, rect=TASKBAR_TOP), (300, 60))

    def test_left_monitor_negative_origin(self):
        self.assertEqual(self.clamp(-2000, 100, rect=LEFT_MONITOR_WORK)[0], -1920)
        self.assertEqual(self.clamp(-1910, 100, rect=LEFT_MONITOR_WORK)[0], -1920)
        self.assertEqual(self.clamp(-1, 100, rect=LEFT_MONITOR_WORK)[0], -WIDTH)
        self.assertEqual(self.clamp(-1000, 100, rect=LEFT_MONITOR_WORK)[0], -1000)

    def test_snap_px_zero_clamps_only(self):
        self.assertEqual(self.clamp(10, 10, snap=0), (10, 10))
        self.assertEqual(self.clamp(-10, -10, snap=0), (0, 0))

    def test_window_wider_than_work_area_stays_at_left(self):
        self.assertEqual(self.clamp(-50, 100, w=3000, h=100), (0, 100))

    def test_unknown_work_rect_keeps_position(self):
        self.assertEqual(app.clamp_and_snap_position(100, 200, WIDTH, HEIGHT, None), (100, 200))

    def test_float_coordinates_become_int(self):
        self.assertEqual(
            app.clamp_and_snap_position(400.6, 300.2, WIDTH, HEIGHT, WORK_WITH_TASKBAR), (401, 300)
        )

    def test_broken_work_rect_is_ignored(self):
        self.assertEqual(app.clamp_and_snap_position(100, 200, WIDTH, HEIGHT, (0, 0, 0, 0)), (100, 200))
        self.assertEqual(app.clamp_and_snap_position(100, 200, WIDTH, HEIGHT, "rect"), (100, 200))

    def test_work_area_rect_is_none_without_windows(self):
        if sys.platform != "win32":
            self.assertIsNone(app.work_area_rect(100, 100))
            self.assertIsNone(app.work_area_rect())

    def test_work_area_rect_reads_real_monitor_on_windows(self):
        # 윈도우에서는 ctypes 구조체·서명이 맞아야 실제 작업 영역이 나온다.
        # 틀리면 조용히 None 이 되어 기능이 통째로 꺼지므로 CI 가 여기서 잡는다.
        rect = app.work_area_rect(100, 100)
        if sys.platform == "win32":
            self.assertIsNotNone(rect)
            left, top, right, bottom = rect
            self.assertGreater(right, left)
            self.assertGreater(bottom, top)
        else:
            self.assertIsNone(rect)

    def test_pointer_drag_is_false_without_windows(self):
        if sys.platform != "win32":
            self.assertFalse(app.pointer_drag_active())


class _VirtualScreenFixture(unittest.TestCase):
    """작업 영역과 끌기 상태를 플랫폼과 무관하게 고정한다.

    윈도우에서 테스트를 돌리면 work_area_rect 가 러너의 실제 모니터 작업 영역을
    돌려줘 기대 좌표가 화면 크기마다 달라진다(CI 1024×768 등). 그래서 작업 영역은
    None 으로 두어 테스트가 mock 한 virtual_screen_rect 를 쓰게 하고, 마우스 버튼
    상태는 누르지 않은 것으로 고정한다.
    """

    def setUp(self):
        patches = (
            mock.patch.object(app, "work_area_rect", return_value=None),
            mock.patch.object(app, "pointer_drag_active", return_value=False),
        )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)


class TestRestorePosition(_VirtualScreenFixture):
    def restore(self, state, screen=FULL_HD):
        with mock.patch.object(app, "virtual_screen_rect", return_value=screen):
            return app.Widget._restore_position(state)

    def test_minimized_position_is_discarded(self):
        self.assertEqual(self.restore({"x": -32000, "y": -32000}), (None, None))

    def test_disconnected_monitor_position_is_discarded(self):
        self.assertEqual(self.restore({"x": 2600, "y": 200}), (None, None))

    def test_good_position_is_kept_as_int(self):
        self.assertEqual(self.restore({"x": 200, "y": 120}), (200, 120))

    def test_string_and_missing_values_fall_back_to_default(self):
        self.assertEqual(self.restore({"x": "200", "y": "120"}), (None, None))
        self.assertEqual(self.restore({}), (None, None))
        self.assertEqual(self.restore({"x": 200}), (None, None))

    def test_widget_drops_bad_state_at_startup(self):
        with mock.patch.object(app, "load_state", return_value={"x": -32000, "y": -32000}), mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget = app.Widget()
        self.assertIsNone(widget.x)
        self.assertIsNone(widget.y)

    def test_widget_keeps_good_state_at_startup(self):
        with mock.patch.object(app, "load_state", return_value={"x": 300, "y": 220, "always_on_top": False}), mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget = app.Widget()
        self.assertEqual((widget.x, widget.y), (300, 220))
        self.assertFalse(widget.always_on_top)


class TestSaveGuards(_VirtualScreenFixture):
    def make_widget(self):
        with mock.patch.object(app, "load_state", return_value={"x": 200, "y": 120}), mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            return app.Widget()

    def test_on_moved_skips_minimized_coordinates(self):
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_moved(-32000, -32000)
        save.assert_not_called()
        self.assertEqual((widget.x, widget.y), (200, 120))

    def test_on_moved_pulls_disconnected_monitor_coordinates_back_on_screen(self):
        # 보조 모니터를 뽑은 뒤 남은 좌표가 들어와도(윈도우가 그 자리에 창을 두고 있을 때)
        # v1.0.6 부터는 그 좌표를 저장하지 않고 화면 안(작업 영역)으로 끌어온 자리를 저장한다.
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_moved(2600, 200)
        save.assert_called_once_with(x=1920 - WIDTH, y=200)
        self.assertEqual((widget.x, widget.y), (1920 - WIDTH, 200))

    def test_on_moved_saves_visible_coordinates(self):
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_moved(320, 240)
        save.assert_called_once_with(x=320, y=240)
        self.assertEqual((widget.x, widget.y), (320, 240))

    def test_on_moved_saves_float_coordinates_as_int(self):
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_moved(320.0, 240.0)
        save.assert_called_once_with(x=320, y=240)

    def test_on_moved_ignores_incomplete_arguments(self):
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save:
            widget.on_moved()
            widget.on_moved(320)
        save.assert_not_called()

    # --- 화면 밖 이탈 방지 + 가장자리 자석 (v1.0.6) --------------------------
    def drag_widget(self):
        widget = self.make_widget()
        widget.window = mock.Mock(width=WIDTH, height=HEIGHT)
        return widget

    def test_on_moved_clamps_offscreen_position_and_moves_window(self):
        widget = self.drag_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=False):
            widget.on_moved(3000, 2000)
        widget.window.move.assert_called_once_with(1920 - WIDTH, 1040 - HEIGHT)
        save.assert_called_once_with(x=1920 - WIDTH, y=1040 - HEIGHT)
        self.assertEqual((widget.x, widget.y), (1920 - WIDTH, 1040 - HEIGHT))

    def test_on_moved_snaps_to_edge_when_not_dragging(self):
        widget = self.drag_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=False):
            widget.on_moved(6, 300)
        widget.window.move.assert_called_once_with(0, 300)
        save.assert_called_once_with(x=0, y=300)

    def test_on_moved_only_clamps_while_dragging(self):
        # 끄는 동안 창을 옮기면 윈도우 끌기 루프와 부딪히므로 자석은 미룬다.
        widget = self.drag_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=True), mock.patch.object(
            widget, "_schedule_settle_snap"
        ) as settle:
            widget.on_moved(6, 300)
        widget.window.move.assert_not_called()
        settle.assert_called_once()
        save.assert_called_once_with(x=6, y=300)

    def test_move_does_not_recurse_into_on_moved(self):
        widget = self.drag_widget()

        def move_and_echo(nx, ny):
            widget.on_moved(nx, ny)  # 우리가 옮긴 결과가 이벤트로 다시 들어온 상황

        widget.window.move.side_effect = move_and_echo
        with mock.patch.object(app, "save_state"), mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=False):
            widget.on_moved(3000, 2000)
        self.assertEqual(widget.window.move.call_count, 1)

    def test_settle_snap_attaches_after_drag_ends(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=8, y=300, width=WIDTH, height=HEIGHT)
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=False):
            widget._settle_snap()
        widget.window.move.assert_called_once_with(0, 300)
        save.assert_called_once_with(x=0, y=300)

    def test_settle_snap_waits_while_still_dragging(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=8, y=300, width=WIDTH, height=HEIGHT)
        with mock.patch.object(
            app, "pointer_drag_active", return_value=True
        ), mock.patch.object(widget, "_schedule_settle_snap") as schedule:
            widget._settle_snap()
        widget.window.move.assert_not_called()
        schedule.assert_called_once_with(1)

    def test_settle_snap_does_nothing_when_far_from_edge(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=400, y=300, width=WIDTH, height=HEIGHT)
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ), mock.patch.object(app, "pointer_drag_active", return_value=False):
            widget._settle_snap()
        widget.window.move.assert_not_called()
        save.assert_not_called()

    def test_on_closing_saves_snapped_position(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=7, y=300, width=WIDTH, height=HEIGHT)
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=WORK_WITH_TASKBAR
        ):
            widget.on_closing()
        save.assert_called_once_with(x=0, y=300)
        widget.window.move.assert_not_called()

    def test_on_closing_skips_minimized_position(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=-32000, y=-32000)
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_closing()
        save.assert_not_called()
        self.assertEqual((widget.x, widget.y), (200, 120))

    def test_on_closing_saves_visible_position(self):
        widget = self.make_widget()
        widget.window = mock.Mock(x=260, y=180)
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_closing()
        save.assert_called_once_with(x=260, y=180)

    def test_on_closing_with_broken_window_does_not_raise(self):
        widget = self.make_widget()
        broken = mock.Mock()
        type(broken).x = mock.PropertyMock(side_effect=RuntimeError("gone"))
        widget.window = broken
        widget.on_closing()  # 예외 없이 끝나야 한다


class _FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class _FakeWindow:
    def __init__(self):
        self.events = mock.Mock(moved=_FakeEvent(), closing=_FakeEvent())


class TestCreateWindowPosition(_VirtualScreenFixture):
    def create(self, state, screen=FULL_HD):
        fake = mock.Mock()
        fake.create_window.return_value = _FakeWindow()
        with mock.patch.dict(sys.modules, {"webview": fake}), mock.patch.object(
            app, "load_state", return_value=state
        ), mock.patch.object(app, "virtual_screen_rect", return_value=screen):
            widget = app.Widget()
            widget.create_window()
        return widget, fake.create_window.call_args

    def test_valid_position_is_passed_to_window(self):
        _widget, call = self.create({"x": 200, "y": 120})
        self.assertEqual(call.kwargs.get("x"), 200)
        self.assertEqual(call.kwargs.get("y"), 120)

    def test_offscreen_position_is_not_passed_so_window_centers(self):
        _widget, call = self.create({"x": -32000, "y": -32000})
        self.assertNotIn("x", call.kwargs)
        self.assertNotIn("y", call.kwargs)
        self.assertEqual(call.kwargs.get("width"), app.DEFAULT_SIZE[0])
        self.assertEqual(call.kwargs.get("height"), app.DEFAULT_SIZE[1])


if __name__ == "__main__":
    unittest.main()
