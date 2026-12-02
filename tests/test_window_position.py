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


class TestRestorePosition(unittest.TestCase):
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


class TestSaveGuards(unittest.TestCase):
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

    def test_on_moved_skips_disconnected_monitor_coordinates(self):
        widget = self.make_widget()
        with mock.patch.object(app, "save_state") as save, mock.patch.object(
            app, "virtual_screen_rect", return_value=FULL_HD
        ):
            widget.on_moved(2600, 200)
        save.assert_not_called()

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


class TestCreateWindowPosition(unittest.TestCase):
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
