"""현재시간 탭: Pretendard 로컬 폰트와 날짜·시계 두 줄의 폭 맞춤.

- `web/fonts` 의 Pretendard 5굵기를 @font-face 로 직접 물린다(윈도우에 폰트가 없어도 적용).
- 날짜 줄과 시계 줄은 잉크(실제로 칠해진 글자)의 좌우 끝을 같게 맞춘다.
- 체험관리 표의 `체험일시` 열은 v1.1.3 그대로(90px, 한 줄) 둔다.
"""

from __future__ import annotations

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "web", "fonts")
WEIGHTS = {
    "400": "Pretendard-Regular.otf",
    "500": "Pretendard-Medium.woff2",
    "600": "Pretendard-SemiBold.woff2",
    "700": "Pretendard-Bold.woff2",
    "800": "Pretendard-ExtraBold.woff2",
}


def read_web() -> str:
    with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as fp:
        return fp.read()


class TestPretendardFonts(unittest.TestCase):
    def setUp(self):
        self.html = read_web()

    def test_all_weights_are_bundled(self):
        for name in WEIGHTS.values():
            path = os.path.join(FONTS, name)
            self.assertTrue(os.path.exists(path), name)
            self.assertGreater(os.path.getsize(path), 100_000, name)  # 반쪽짜리 파일이 아니다

    def test_font_face_points_at_local_files(self):
        for weight, name in WEIGHTS.items():
            fmt = "opentype" if name.endswith(".otf") else "woff2"
            self.assertIn(
                'font-family:"Pretendard";src:url("fonts/%s") format("%s");font-weight:%s' % (name, fmt, weight),
                self.html,
            )

    def test_body_uses_pretendard_first(self):
        self.assertIn('font-family:"Pretendard","Noto Sans CJK KR","Malgun Gothic"', self.html)

    def test_form_controls_inherit_the_font(self):
        self.assertIn("input,select,textarea,button,option{font-family:inherit;}", self.html)


class TestClockWidthFit(unittest.TestCase):
    def setUp(self):
        self.html = read_web()

    def test_date_line_base_size_and_fit_hook(self):
        self.assertIn("font-size:21.5px; font-weight:700; letter-spacing:-.03em", self.html)
        self.assertIn("window.__clock = {fit: fitClockWidth, pad: padOf}", self.html)

    def test_fit_matches_ink_edges_not_just_boxes(self):
        # 시계 잉크 폭에서 첫 숫자·끝 숫자의 자리 여백을 빼고, 그 폭에 날짜 줄을 맞춘다.
        self.assertIn("const target = tRect.width - leadPad - TAIL_PAD * tSize + INK_COMP;", self.html)
        self.assertIn("const targetLeft = tRect.left + leadPad;", self.html)
        self.assertIn('dateEl.style.transform = Math.abs(shift) < 0.05 ? "none"', self.html)

    def test_tracking_is_capped_by_reducing_size(self):
        self.assertIn("if (next < -0.06 * fs && fs > 19.5)", self.html)

    def test_refits_when_hour_or_tab_changes(self):
        self.assertIn("lead !== clockFitLead", self.html)
        self.assertIn('if (next === "clock") fitClockWidth();', self.html)


class TestTrialDateColumnUnchanged(unittest.TestCase):
    """v1.1.4 는 현재시간 탭만 손댄다 — 체험일시 열은 v1.1.3(90px, 한 줄) 그대로."""

    def test_date_column_stays_90px_single_line(self):
        html = read_web()
        self.assertIn("grid-template-columns:90px 44px 104px 46px 60px 52px 46px minmax(56px,1fr) 26px;", html)
        self.assertIn(".c-date{gap:4px; font-variant-numeric:tabular-nums; flex-wrap:nowrap; white-space:nowrap;}", html)


if __name__ == "__main__":
    unittest.main()
