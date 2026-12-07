"""필라테스 계산기 - 경량 플로팅 위젯 (pywebview).

실행:
    python app.py                 # 위젯 창 열기
    python app.py --selftest      # GUI 없이 코어 동작 확인
    python app.py --selftest --strict   # pywebview 로딩까지 확인 (패키징 검증용)

창 위치·항상 위 고정 상태는 %APPDATA%/PilatesCalc/state.json 에 저장한다.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser

import calculator
import trials
from version import APP_VERSION


def _ensure_std_streams() -> None:
    """--windowed(PyInstaller) 빌드의 표준 출력을 안전하게 만든다.

    창 모드에서 sys.stdout/stderr 가 None 이면 print 가 예외로 죽고, 리다이렉트된 파일은
    로케일 인코딩(cp1252 등)이라 한글 출력에서 UnicodeEncodeError 가 난다. 어느 경우든
    그 예외가 창 모드 오류 대화상자로 떠서 자동 검증이 멈춘다. UTF-8 로 맞춰 둔다.
    """
    for name, fd in (("stdout", 1), ("stderr", 2)):
        stream = getattr(sys, name)
        if stream is None:
            try:
                stream = open(fd, "w", encoding="utf-8", errors="replace", closefd=False)
            except OSError:
                stream = open(os.devnull, "w", encoding="utf-8")
        else:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                try:
                    stream = open(fd, "w", encoding="utf-8", errors="replace", closefd=False)
                except OSError:
                    pass
        setattr(sys, name, stream)


def _say(text: str) -> None:
    """출력 실패가 검증 자체를 막지 않게 한다."""
    try:
        print(text)
    except Exception:  # noqa: BLE001
        pass


_ensure_std_streams()

WINDOW_TITLE = "필라테스 계산기"
# 계산기 카드를 담는 최소 창 폭. 이보다 좁게 열리면 오른쪽 ✕ 버튼과 카드 오른쪽
#  테두리가 창 밖으로 잘린다(v1.1.2 사용자 신고). CSS 는 창 폭에 맞춰 줄어들지만, 폰트·
#  스크롤바·DPI 배율로 내용이 더 넓어지는 경우까지 막으려면 창 자체도 이 폭 밑으로
#  내려가지 않아야 한다(접힌 상태 기준 344px = 카드 342 + 창 테두리 2).
COLLAPSED_W = 344
COLLAPSED_H = 478
# 윈도우 WebView2 는 기본 폰트(Malgun Gothic)·스크롤바·DPI 차이로 같은 내용이 10~15px 더 높다.
# 336×456 에서는 오른쪽 세로 스크롤바가 생겨 344×478 로 여유를 둔다.
DEFAULT_SIZE = (COLLAPSED_W, COLLAPSED_H)
MIN_SIZE = (COLLAPSED_W, COLLAPSED_H)
# 1회 체험 관리 사이드바 폭. 펼치면 이만큼 창이 왼쪽으로 넓어지고,
# 오른쪽 계산기 끝 좌표는 그대로다(계산기 344 + 사이드바 760 = 1104).
# v1.1.6: 비고 열과 입력칸이 좁다는 요청으로 636 → 760 (왼쪽으로 124px 확장).
TRIAL_PANEL_WIDTH = 760
# 접힌 상태 창 폭의 상한. 사용자가 직접 늘린 폭은 존중하지만, 이보다 넓으면 사이드바를
# 펼친 상태의 폭(1104)이므로 접힌 폭으로 보지 않는다.
MAX_COLLAPSED_W = COLLAPSED_W + 200
REPO = "hs0522/calculator"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"


def resource_path(*parts: str) -> str:
    """PyInstaller(_MEIPASS)와 소스 실행 모두에서 동작하는 경로."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


# ---------------------------------------------------------------------------
# 상태 저장 (%APPDATA%/PilatesCalc/state.json)
# ---------------------------------------------------------------------------


def state_dir() -> str:
    base = os.getenv("APPDATA") or os.path.expanduser("~/.config")
    path = os.path.join(base, "PilatesCalc")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def state_path() -> str:
    return os.path.join(state_dir(), "state.json")


def load_state() -> dict:
    try:
        with open(state_path(), encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(**values) -> dict:
    state = load_state()
    state.update(values)
    try:
        tmp = state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(state, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, state_path())
    except Exception:
        pass
    return state


# ---------------------------------------------------------------------------
# 창 위치 검증 (화면 밖 좌표 저장·복원 방지)
# ---------------------------------------------------------------------------

# 윈도우는 창을 최소화하면 좌표를 (-32000, -32000) 으로 보고한다. 이런 값이나
# 연결이 끊긴 보조 모니터의 좌표를 state.json 에 남겨 두면 다음 실행 때 창이
# 보이지 않는 곳에 열려 프로그램을 쓸 수 없다(v1.0.4까지의 버그).
MINIMIZED_COORD = -10000
MIN_VISIBLE_PX = 80  # 창이 모니터 안에 최소 이만큼은 보여야 한다

# GetSystemMetrics 지수: 연결된 모든 모니터를 감싼 가상 화면 영역
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def _as_screen_int(value):
    """창 좌표를 int 로 정규화한다. 숫자가 아니면 None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return int(round(value))
    except (OverflowError, ValueError):
        return None


def virtual_screen_rect():
    """연결된 모든 모니터를 감싼 가상 화면 (left, top, right, bottom).

    윈도우가 아니거나 ctypes 호출이 실패하면 None(화면 정보 없음)을 돌려준다.
    보조 모니터를 뽑으면 그 영역이 빠지므로, 그곳에 있던 창 좌표는 화면 밖이 된다.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32
        left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return (left, top, left + width, top + height)


def is_position_visible(
    x,
    y,
    width: int = DEFAULT_SIZE[0],
    height: int = DEFAULT_SIZE[1],
    screen=None,
    min_visible: int = MIN_VISIBLE_PX,
) -> bool:
    """창을 (x, y) 에 열었을 때 모니터 안에 min_visible 만큼은 보이는지.

    screen 을 주지 않으면 현재 윈도우의 가상 화면을 쓴다. 화면 정보를 알 수 없는
    환경(윈도우가 아닌 개발·테스트 환경, ctypes 실패)에서는 최소화 좌표만 거른다.
    """
    x, y = _as_screen_int(x), _as_screen_int(y)
    if x is None or y is None:
        return False
    if x <= MINIMIZED_COORD or y <= MINIMIZED_COORD:
        return False

    rect = virtual_screen_rect() if screen is None else screen
    if rect is None:
        return True
    try:
        left, top, right, bottom = (int(v) for v in rect)
    except (TypeError, ValueError):
        return True

    overlap_x = min(x + int(width), right) - max(x, left)
    overlap_y = min(y + int(height), bottom) - max(y, top)
    return overlap_x >= int(min_visible) and overlap_y >= int(min_visible)


# ---------------------------------------------------------------------------
# 화면 작업 영역(작업표시줄 제외)과 가장자리 자석
# ---------------------------------------------------------------------------

# 창을 화면 가장자리에서 이만큼(px) 안으로 끌어오면 딱 붙인다.
SNAP_PX = 14
# 창을 끌다 손을 뗀 뒤 이만큼 기다렸다가 자석을 적용한다.
SNAP_SETTLE_SECONDS = 0.12
# 끌고 있는 동안에는 자석을 미루고, 손을 뗀 뒤에 붙인다(최대 이만큼만 다시 확인).
SNAP_SETTLE_RETRIES = 8

MONITOR_DEFAULTTONEAREST = 2
VK_LBUTTON = 0x01

_MONITOR_CTX = None


def _monitor_context():
    """GetMonitorInfoW 를 64비트에서도 안전하게 부를 수 있게 준비한다.

    ctypes 의 기본 restype 은 32비트 int 라서 HMONITOR(포인터)가 잘린다. 클립보드에서
    같은 실수를 했기 때문에(핸들이 잘려 조용히 실패) 모니터 핸들에도 서명을 붙인다.
    """
    global _MONITOR_CTX
    if _MONITOR_CTX is not None:
        return _MONITOR_CTX or None
    if sys.platform != "win32":
        _MONITOR_CTX = ()
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", RECT),
                ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.WinDLL("user32")
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(RECT), wintypes.DWORD]
        user32.MonitorFromRect.restype = ctypes.c_void_p
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        _MONITOR_CTX = (ctypes, wintypes, RECT, MONITORINFO, user32)
    except Exception:
        _MONITOR_CTX = ()
    return _MONITOR_CTX or None


def work_area_rect(x=None, y=None, width=DEFAULT_SIZE[0], height=DEFAULT_SIZE[1]):
    """창이 놓인 모니터의 작업 영역 (left, top, right, bottom).

    작업표시줄을 뺀 영역(rcWork)이라, 이 안에 창을 가두면 작업표시줄을 덮거나
    화면 밖으로 나가지 않는다. 윈도우가 아니거나 ctypes 호출이 실패하면 None.
    (x, y)를 주지 않으면 마우스 커서가 있는 모니터를 쓴다.
    """
    ctx = _monitor_context()
    if ctx is None:
        return None
    ctypes, _wintypes, RECT, MONITORINFO, user32 = ctx
    try:
        handle = None
        xi, yi = _as_screen_int(x), _as_screen_int(y)
        if xi is not None and yi is not None:
            probed = RECT(xi, yi, xi + int(width or 0), yi + int(height or 0))
            handle = user32.MonitorFromRect(ctypes.byref(probed), MONITOR_DEFAULTTONEAREST)
        if not handle:
            point = _wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            handle = user32.MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST)
        if not handle:
            return None
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            return None
        work = info.rcWork
        left, top, right, bottom = int(work.left), int(work.top), int(work.right), int(work.bottom)
    except Exception:
        return None
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def clamp_and_snap_position(x, y, width, height, work_rect, snap_px=SNAP_PX):
    """창 좌표를 작업 영역 안으로 고정하고, 가장자리 snap_px 이내면 딱 붙인다.

    - 클램프: x 는 [left, right - w], y 는 [top, bottom - h] 를 절대 벗어나지 않는다.
      (작업표시줄 위로도, 화면 위·좌·우·아래 밖으로도 못 나간다)
    - 자석: 클램프한 뒤 창의 왼쪽/오른쪽/위/아래가 가장자리에서 snap_px 이내면
      그 가장자리에 정확히 붙인다. snap_px=0 이면 클램프만 한다.

    창이 작업 영역보다 크면 왼쪽·위쪽에 맞춘다. work_rect 를 모르면 그대로 돌려준다.
    """
    xi, yi = _as_screen_int(x), _as_screen_int(y)
    if xi is None or yi is None:
        return x, y
    if work_rect is None:
        return xi, yi
    try:
        left, top, right, bottom = (int(v) for v in work_rect)
    except (TypeError, ValueError):
        return xi, yi
    if right <= left or bottom <= top:
        return xi, yi

    w = max(1, _as_screen_int(width) or 1)
    h = max(1, _as_screen_int(height) or 1)
    max_x = max(left, right - w)
    max_y = max(top, bottom - h)

    nx = min(max(xi, left), max_x)
    ny = min(max(yi, top), max_y)

    snap = max(0, _as_screen_int(snap_px) or 0)
    if snap:
        if 0 <= nx - left <= snap:
            nx = left
        elif 0 <= right - (nx + w) <= snap:
            nx = max_x
        if 0 <= ny - top <= snap:
            ny = top
        elif 0 <= bottom - (ny + h) <= snap:
            ny = max_y
    return nx, ny


def panel_geometry(
    x,
    y,
    width,
    height,
    panel_w: int = TRIAL_PANEL_WIDTH,
    open_panel: bool = True,
    work_rect=None,
    min_width: int = MIN_SIZE[0],
):
    """체험 관리 사이드바를 여닫을 때의 창 좌표·크기 (x, y, w, h).

    오른쪽 끝(계산기 오른쪽 가장자리)을 고정한 채 왼쪽으로 넓히고 좁힌다.
    작업 영역 밖으로 나가면 안쪽으로 밀어 넣는다(모니터 왼쪽 끝을 넘지 않게).
    """
    xi, yi = _as_screen_int(x), _as_screen_int(y)
    if xi is None or yi is None:
        return None
    w = max(1, _as_screen_int(width) or 1)
    h = max(1, _as_screen_int(height) or 1)
    pw = max(0, _as_screen_int(panel_w) or 0)

    if open_panel:
        nw = w + pw
    else:
        nw = max(int(min_width or 1), w - pw)
    right = xi + w
    nx = right - nw
    ny = yi

    if work_rect is not None:
        try:
            left, top, wright, wbottom = (int(v) for v in work_rect)
        except (TypeError, ValueError):
            left = top = wright = wbottom = None
        if left is not None and wright > left and wbottom > top:
            if nx + nw > wright:
                nx = wright - nw
            if nx < left:
                nx = left
            if ny + h > wbottom:
                ny = wbottom - h
            if ny < top:
                ny = top
    return nx, ny, nw, h


def pointer_drag_active() -> bool:
    """마우스 왼쪽 버튼이 눌려 있는지(창을 끄는 중인지). 비윈도우면 False.

    pywebview 는 창을 끄는 동안에도 moved 이벤트를 계속 보낸다. 그때마다 창을 옮기면
    윈도우의 끌기 루프와 부딪혀 화면이 떨리므로, 끄는 동안에는 화면 밖 이탈만 막고
    자석은 손을 뗀 뒤에 적용한다.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 클립보드
# ---------------------------------------------------------------------------

CLIPBOARD_OPEN_RETRIES = 3
CLIPBOARD_RETRY_SLEEP = 0.03
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
CREATE_NO_WINDOW = 0x08000000


def _clipboard_payload(text: str) -> bytes:
    """CF_UNICODETEXT 는 UTF-16LE + 널 종료다."""
    return str(text).encode("utf-16-le") + b"\x00\x00"


def _set_clipboard_win32(text: str) -> bool:
    """Win32 클립보드에 UTF-16 문자열을 바로 넣는다.

    ctypes 의 기본 인자 타입은 32비트 int 라서, 64비트 윈도우에서는 핸들(포인터)이
    잘려 GlobalLock·GlobalUnlock·SetClipboardData 가 조용히 실패했다. 그러면 복사
    버튼을 눌러도 클립보드가 비어 있거나 이전 내용 그대로였다. 모든 Win32 함수의
    argtypes/restype 을 정확히 지정해 포인터가 잘리지 않게 한다.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HANDLE
        kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
        kernel32.GlobalFree.restype = wintypes.HANDLE
    except Exception:
        return False

    data = _clipboard_payload(text)

    # 다른 앱이 클립보드를 잠깐 잡고 있을 수 있어 짧게 몇 번 다시 시도한다.
    opened = False
    for _ in range(CLIPBOARD_OPEN_RETRIES):
        try:
            if user32.OpenClipboard(None):
                opened = True
                break
        except Exception:
            return False
        time.sleep(CLIPBOARD_RETRY_SLEEP)
    if not opened:
        return False

    handle = None
    try:
        if not user32.EmptyClipboard():
            return False
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            return False
        # 성공하면 클립보드가 이 메모리를 넘겨받는다(여기서 직접 해제하면 안 된다).
        handle = None
        return True
    except Exception:
        return False
    finally:
        if handle:
            try:
                kernel32.GlobalFree(handle)
            except Exception:
                pass
        try:
            user32.CloseClipboard()
        except Exception:
            pass


def _set_clipboard_powershell(text: str) -> bool:
    """ctypes 경로가 막힌 윈도우를 위한 마지막 수단.

    `clip.exe` 는 콘솔 코드페이지(cp949)로 해석해 한글이 깨지기 쉬워 쓰지 않는다.
    UTF-8 파일로 떨어 두고 PowerShell 이 그 파일을 읽어 Set-Clipboard 하게 한다.
    """
    if sys.platform != "win32":
        return False
    path = None
    try:
        import subprocess

        fd, path = tempfile.mkstemp(suffix=".txt", prefix="pilatescalc-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fp:
            fp.write(text)
        literal = path.replace("'", "''")
        script = (
            "$ErrorActionPreference='Stop';"
            f"Get-Content -LiteralPath '{literal}' -Raw -Encoding UTF8 | Set-Clipboard"
        )
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script,
            ],
            capture_output=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        return completed.returncode == 0
    except Exception:
        return False
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


def set_clipboard(text: str) -> bool:
    text = "" if text is None else str(text)
    if not text:
        return False

    if sys.platform == "win32":
        if _set_clipboard_win32(text):
            return True
        if _set_clipboard_powershell(text):
            return True

    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 한글 입력(IME) 기본값
# ---------------------------------------------------------------------------

# WebView2(Chromium)는 CSS `ime-mode: active` 를 무시하므로, 한글 칸에 포커스가
# 들어올 때 윈도우 IME API 로 직접 한글 모드로 맞춘다.
IME_CMODE_NATIVE = 0x0001  # 한글 모드
IME_CMODE_LANGUAGE = 0x0003  # 한글·가나 모드 비트 묶음
WM_IME_CONTROL = 0x0283
IMC_GETCONVERSIONMODE = 0x0001
IMC_SETCONVERSIONMODE = 0x0002
IMC_SETOPENSTATUS = 0x0006
SMTO_BLOCK = 0x0001
SMTO_ABORTIFHUNG = 0x0002
SENDMSG_TIMEOUT_MS = 300


def _korean_mode(conversion: int) -> int:
    """현재 변환 모드에서 다른 설정은 그대로 두고 한글 모드만 켠다."""
    return (int(conversion) & ~IME_CMODE_LANGUAGE) | IME_CMODE_NATIVE


def _korean_ime_via_context() -> bool:
    """지금 포커스가 잡힌 창의 IME 문맥으로 한글 모드를 켠다(UI 스레드에서 부를 때)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    # 핸들은 64비트에서 잘리지 않도록 서명을 모두 지정한다.
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL
    imm32.ImmGetContext.argtypes = [wintypes.HWND]
    imm32.ImmGetContext.restype = wintypes.HANDLE
    imm32.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
    imm32.ImmReleaseContext.restype = wintypes.BOOL
    imm32.ImmGetConversionStatus.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    imm32.ImmGetConversionStatus.restype = wintypes.BOOL
    imm32.ImmSetConversionStatus.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    imm32.ImmSetConversionStatus.restype = wintypes.BOOL
    imm32.ImmSetOpenStatus.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    imm32.ImmSetOpenStatus.restype = wintypes.BOOL

    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
    if not user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
        return False
    target = info.hwndFocus or info.hwndActive
    if not target:
        return False
    himc = imm32.ImmGetContext(target)
    if not himc:
        return False
    try:
        conversion = wintypes.DWORD(0)
        sentence = wintypes.DWORD(0)
        if not imm32.ImmGetConversionStatus(himc, ctypes.byref(conversion), ctypes.byref(sentence)):
            return False
        imm32.ImmSetOpenStatus(himc, True)
        wanted = _korean_mode(conversion.value)
        if wanted == conversion.value:
            return True
        return bool(imm32.ImmSetConversionStatus(himc, wanted, sentence.value))
    finally:
        imm32.ImmReleaseContext(target, himc)


def _korean_ime_via_default_window() -> bool:
    """포커스 창의 기본 IME 창에 WM_IME_CONTROL 을 보내 한글 모드를 켠다.

    다른 스레드가 만든 창에도 안전하고, 응답이 없으면 300ms 뒤 포기한다.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
    imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    ime_wnd = imm32.ImmGetDefaultIMEWnd(hwnd)
    if not ime_wnd:
        return False

    flags = SMTO_BLOCK | SMTO_ABORTIFHUNG
    result = ctypes.c_size_t(0)

    def send(command: int, value: int) -> bool:
        return bool(
            user32.SendMessageTimeoutW(
                ime_wnd, WM_IME_CONTROL, command, value, flags, SENDMSG_TIMEOUT_MS,
                ctypes.byref(result),
            )
        )

    if not send(IMC_GETCONVERSIONMODE, 0):
        return False
    opened = send(IMC_SETOPENSTATUS, 1)
    converted = send(IMC_SETCONVERSIONMODE, _korean_mode(result.value))
    return bool(opened or converted)


def set_korean_ime() -> bool:
    """입력 포커스가 있는 칸을 한글 IME 모드로 맞춘다.

    이미 한글 모드면 그대로 두고(토글하지 않는다), 윈도우가 아니거나 실패하면
    예외 없이 False 만 돌려준다 — 입력 자체는 언제나 그대로 된다.
    """
    if sys.platform != "win32":
        return False
    try:
        if _korean_ime_via_context():
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        return _korean_ime_via_default_window()
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 업데이트 확인
# ---------------------------------------------------------------------------


def _version_tuple(text: str) -> tuple:
    parts = []
    for chunk in str(text).lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def is_newer(latest: str, current: str) -> bool:
    a, b = _version_tuple(latest), _version_tuple(current)
    length = max(len(a), len(b))
    a += (0,) * (length - len(a))
    b += (0,) * (length - len(b))
    return a > b


def github_token() -> str:
    """비공개 저장소면 토큰이 필요하다. config.json 의 github_token 을 쓴다."""
    token = os.getenv("PILATESCALC_GH_TOKEN", "")
    if token:
        return token
    try:
        with open(os.path.join(state_dir(), "config.json"), encoding="utf-8") as fp:
            return str(json.load(fp).get("github_token", "") or "")
    except Exception:
        return ""


def check_update(timeout: float = 5.0) -> dict:
    """최신 릴리즈를 확인한다. 실패해도 앱 동작에는 영향이 없다."""
    request = urllib.request.Request(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "PilatesCalc"},
    )
    token = github_token()
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "current": APP_VERSION, "available": False, "error": str(exc)}

    latest = str(data.get("tag_name") or "").lstrip("vV")
    available = bool(latest) and is_newer(latest, APP_VERSION)
    return {
        "ok": True,
        "current": APP_VERSION,
        "latest": latest,
        "available": available,
        "url": data.get("html_url") or RELEASES_URL,
    }


# ---------------------------------------------------------------------------
# 위젯 / JS 브리지
# ---------------------------------------------------------------------------


class Widget:
    def __init__(self) -> None:
        self.window = None
        self._snapping = False  # 우리가 옮긴 결과로 다시 들어온 moved 이벤트인지
        self._snap_lock = threading.Lock()
        self._snap_timer = None
        state = load_state()
        self.always_on_top = bool(state.get("always_on_top", True))
        # 창은 늘 접힌(계산기만) 상태로 열고, x·y 는 계산기 왼쪽 위 좌표로 기억한다.
        self.panel_open = False
        self.x, self.y = self._restore_position(state)
        self.width, self.height = self._restore_size(state)

    @staticmethod
    def _restore_position(state: dict) -> tuple:
        """저장된 좌표를 지금 화면에 비춰 본다.

        화면 안에 충분히 보이면 그대로 쓰고, 최소화 좌표이거나 연결이 끊긴
        모니터의 좌표면 버린다. 그러면 창이 기본 위치(화면 가운데)로 열린다.
        """
        x, y = state.get("x"), state.get("y")
        if is_position_visible(x, y):
            return _as_screen_int(x), _as_screen_int(y)
        return None, None

    @staticmethod
    def _restore_size(state: dict) -> tuple:
        """저장된 창 크기를 복원하되, 카드가 잘리지 않는 최소 폭 아래로는 열지 않는다.

        v1.1.2 이전 상태 파일에는 316·336 같은 좁은 폭이 남아 있어, 그대로 열면
        오른쪽 ✕ 버튼과 카드 테두리가 창 밖으로 잘렸다. 펼친 상태의 폭(1104)이
        저장돼 있으면 접힌 기본 폭으로 되돌린다.
        """
        w = _as_screen_int(state.get("w"))
        h = _as_screen_int(state.get("h"))
        if w is None or w < COLLAPSED_W or w > MAX_COLLAPSED_W:
            w = COLLAPSED_W
        if h is None or h < COLLAPSED_H:
            h = COLLAPSED_H
        return w, h

    # 창 위치 기억 -----------------------------------------------------
    def _window_size(self) -> tuple:
        """지금 창 크기. 읽지 못하면 기본 크기를 쓴다(오른쪽·아래 가장자리 계산용)."""
        window = self.window
        if window is not None:
            try:
                w, h = int(window.width), int(window.height)
                if w > 0 and h > 0:
                    return w, h
            except Exception:
                pass
        return DEFAULT_SIZE

    @staticmethod
    def _work_rect(x, y, w, h):
        """창이 놓인 모니터의 작업 영역. 모르는 환경에서는 가상 화면으로 대신한다."""
        rect = work_area_rect(x, y, w, h)
        if rect is None:
            rect = virtual_screen_rect()
        return rect

    def _move_window(self, nx, ny) -> bool:
        """보정된 좌표로 창을 즉시 옮긴다(동시에 여러 번 옮기지 않는다)."""
        window = self.window
        move = getattr(window, "move", None) if window is not None else None
        if move is None:
            return False
        lock = self._snap_lock
        if not lock.acquire(blocking=False):
            return False
        try:
            self._snapping = True
            move(int(nx), int(ny))
        except Exception:
            return False
        finally:
            self._snapping = False
            lock.release()
        return True

    def _schedule_settle_snap(self, attempt: int = 0) -> None:
        timer = self._snap_timer
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        timer = threading.Timer(SNAP_SETTLE_SECONDS, self._settle_snap, args=(attempt,))
        timer.daemon = True
        self._snap_timer = timer
        timer.start()

    def _settle_snap(self, attempt: int = 0) -> None:
        """창을 끌다 손을 뗀 뒤, 가장자리에 가까우면 자석처럼 딱 붙인다."""
        self._snap_timer = None
        if self._snapping:
            return
        if pointer_drag_active():
            if attempt < SNAP_SETTLE_RETRIES:  # 아직 끌고 있다
                self._schedule_settle_snap(attempt + 1)
            return
        window = self.window
        if window is None:
            return
        try:
            x, y = _as_screen_int(window.x), _as_screen_int(window.y)
        except Exception:
            return
        if x is None or y is None or x <= MINIMIZED_COORD or y <= MINIMIZED_COORD:
            return
        w, h = self._window_size()
        rect = self._work_rect(x, y, w, h)
        if rect is None:
            return
        nx, ny = clamp_and_snap_position(x, y, w, h, rect, SNAP_PX)
        if (nx, ny) == (x, y):
            return
        self._move_window(nx, ny)
        self._remember_position(nx, ny)

    def on_moved(self, *args) -> None:
        """창을 옮기면 화면 안으로 고정하고(가장자리 자석) 위치를 저장한다."""
        if len(args) < 2:
            return
        if self._snapping:
            return  # 우리가 옮긴 결과로 다시 들어온 이벤트
        x, y = _as_screen_int(args[0]), _as_screen_int(args[1])
        if x is None or y is None:
            return
        if x <= MINIMIZED_COORD or y <= MINIMIZED_COORD:
            return  # 최소화 좌표는 무시한다

        w, h = self._window_size()
        rect = self._work_rect(x, y, w, h)
        dragging = pointer_drag_active()
        if rect is None:
            # 화면 정보를 모르는 환경(비윈도우 개발·테스트)에서는 화면 밖 좌표만 버린다.
            if not is_position_visible(x, y, w, h):
                return
            nx, ny = x, y
        else:
            # 끄는 동안에는 화면 밖으로 못 나가게만 하고(클램프),
            # 손을 뗀 뒤에 자석으로 가장자리에 붙인다.
            nx, ny = clamp_and_snap_position(x, y, w, h, rect, 0 if dragging else SNAP_PX)

        if (nx, ny) != (x, y):
            self._move_window(nx, ny)
        self._remember_position(nx, ny)
        if dragging:
            self._schedule_settle_snap()

    def on_closing(self, *_args) -> None:
        """닫기 직전 위치·크기를 한 번 더 저장한다(최소화 상태 좌표는 버린다)."""
        window = self.window
        if window is None:
            return
        try:
            x, y = window.x, window.y
        except Exception:
            return
        x, y = _as_screen_int(x), _as_screen_int(y)
        if x is None or y is None or x <= MINIMIZED_COORD or y <= MINIMIZED_COORD:
            return
        w, h = self._window_size()
        self._remember_size(w, h)
        rect = self._work_rect(x, y, w, h)
        if rect is not None:
            # 다음에 열 때도 가장자리에 딱 붙은 자리에서 열리게 보정해서 저장한다.
            x, y = clamp_and_snap_position(x, y, w, h, rect, SNAP_PX)
        elif not is_position_visible(x, y, w, h):
            return
        self._remember_position(x, y)

    def _remember_position(self, win_x, win_y, save: bool = True) -> None:
        """창 왼쪽 위 좌표를 '계산기 왼쪽 위' 좌표로 바꿔 기억한다.

        사이드바를 펼치면 창은 왼쪽으로 넓어지므로, 그대로 저장하면 다음에
        접힌 상태로 열 때 계산기가 사이드바 폭만큼 왼쪽에 붙어 버린다.
        """
        offset = TRIAL_PANEL_WIDTH if self.panel_open else 0
        try:
            self.x = int(win_x) + offset
            self.y = int(win_y)
        except (TypeError, ValueError):
            return
        if save:
            save_state(x=self.x, y=self.y)

    def _remember_size(self, w, h) -> None:
        """접힌 상태의 창 크기를 기억한다(펼친 상태에서는 계산기 폭만 남긴다).

        폭은 최소 폭 아래로 저장하지 않는다. 그래야 다음에 여는 창이 좁아
        오른쪽 ✕ 버튼이 잘리는 일이 다시 생기지 않는다.
        """
        wi, hi = _as_screen_int(w), _as_screen_int(h)
        if wi is None or hi is None:
            return
        if self.panel_open:
            wi -= TRIAL_PANEL_WIDTH
        wi = max(int(wi), COLLAPSED_W)
        hi = max(int(hi), COLLAPSED_H)
        if wi > MAX_COLLAPSED_W:
            wi = COLLAPSED_W
        self.width, self.height = wi, hi
        save_state(w=wi, h=hi)

    def on_resized(self, *args) -> None:
        """창 크기가 바뀌면 접힌 상태의 폭·높이를 바로 기억한다(재실행 때 그대로 연다)."""
        if self.panel_open:
            return  # 사이드바를 펼친 폭은 계산기 폭이 아니다
        w, h = self._window_size()
        if w >= COLLAPSED_W + TRIAL_PANEL_WIDTH - SNAP_PX:
            return  # 펼치는 중(아직 panel_open 이 서기 전)의 리사이즈는 버린다
        self._remember_size(w, h)

    def set_trials_panel(self, open_panel=None) -> dict:
        """체험 관리 사이드바를 펼치거나 접는다(오른쪽 끝 고정).

        펼칠 때는 pywebview 의 FixPoint.EAST 리사이즈를 써서 창 이동과 크기 변경이
        한 번의 SetWindowPos 로 끝나게 한다(계산기가 흔들리지 않는다).
        """
        want = (not self.panel_open) if open_panel is None else bool(open_panel)
        window = self.window
        if window is None:
            self.panel_open = want
            return {"ok": False, "open": want}
        if want == self.panel_open:
            w, h = self._window_size()
            return {"ok": True, "open": want, "width": w, "height": h}
        try:
            x, y = _as_screen_int(window.x), _as_screen_int(window.y)
        except Exception:
            x = y = None
        if x is None or y is None or x <= MINIMIZED_COORD or y <= MINIMIZED_COORD:
            return {"ok": False, "open": self.panel_open}
        w, h = self._window_size()
        rect = self._work_rect(x, y, w, h)
        bounds = panel_geometry(x, y, w, h, TRIAL_PANEL_WIDTH, want, rect)
        if bounds is None:
            return {"ok": False, "open": self.panel_open}
        nx, ny, nw, nh = bounds

        ok = self._resize_from_right(nw, nh)
        if not ok:
            return {"ok": False, "open": self.panel_open}
        # 오른쪽 끝을 고정해 리사이즈했으니 x 는 자동으로 따라온다. 작업 영역에
        # 걸려 오른쪽으로 밀어야 하는 경우(모니터 왼쪽 끝)만 따로 옮긴다.
        try:
            cx, cy = _as_screen_int(window.x), _as_screen_int(window.y)
        except Exception:
            cx, cy = None, None
        if (cx, cy) != (nx, ny):
            try:
                window.move(int(nx), int(ny))
                cx, cy = nx, ny
            except Exception:
                pass

        self.panel_open = want
        self._remember_position(cx if cx is not None else nx, cy if cy is not None else ny)
        self._remember_size(nw, nh)
        return {"ok": True, "open": want, "width": nw, "height": nh}

    def _resize_from_right(self, width: int, height: int) -> bool:
        """오른쪽 끝을 고정한 채 창 크기를 바꾼다(실패하면 왼쪽 고정으로 대신한다)."""
        window = self.window
        if window is None:
            return False
        try:
            from webview.window import FixPoint

            window.resize(int(width), int(height), FixPoint.EAST | FixPoint.NORTH)
            return True
        except Exception:
            pass
        try:
            window.resize(int(width), int(height))
            return True
        except Exception:
            return False

    def apply_on_top(self, value: bool) -> bool:
        self.always_on_top = bool(value)
        save_state(always_on_top=self.always_on_top)
        if self.window is not None:
            try:
                self.window.on_top = self.always_on_top
            except Exception:
                pass
        return self.always_on_top

    def create_window(self):
        import webview

        kwargs = dict(
            js_api=Api(self),
            width=self.width,
            height=self.height,
            min_size=MIN_SIZE,
            frameless=True,
            easy_drag=False,
            resizable=True,
            text_select=True,
            on_top=self.always_on_top,
        )
        # 시작 직전에 한 번 더 확인한다(모니터 구성이 그사이 바뀌었을 수 있다).
        if not is_position_visible(self.x, self.y):
            self.x, self.y = None, None
        if self.x is not None and self.y is not None:
            # 저장된 자리가 가장자리에서 몇 px 떨어져 있으면 붙여서 연다.
            w, h = self.width, self.height
            rect = self._work_rect(self.x, self.y, w, h)
            if rect is not None:
                self.x, self.y = clamp_and_snap_position(self.x, self.y, w, h, rect, SNAP_PX)
            kwargs.update(x=self.x, y=self.y)

        self.window = webview.create_window(
            WINDOW_TITLE, resource_path("web", "index.html"), **kwargs
        )

        moved = getattr(self.window.events, "moved", None)
        if moved is not None:
            try:
                moved += self.on_moved
            except Exception:
                pass
        closing = getattr(self.window.events, "closing", None)
        if closing is not None:
            try:
                closing += self.on_closing
            except Exception:
                pass
        resized = getattr(self.window.events, "resized", None)
        if resized is not None:
            try:
                resized += self.on_resized
            except Exception:
                pass
        return self.window

    def run(self) -> None:
        import webview

        self.create_window()
        webview.start(lambda: self.apply_on_top(self.always_on_top))


class Api:
    """web/index.html 이 window.pywebview.api 로 호출한다.

    pywebview 5.4 는 `dir(js_api)` 를 훑어 public 멤버를 함수 목록으로 만든다
    (webview/util.py 의 inject_pywebview 안 get_functions). 이름이 `_` 로
    시작하지 않는 속성이 있으면 그 객체를 재귀 탐색하는데, 위젯·창·WinForms
    객체까지 파고들다 예외가 나면 finish 스크립트가 주입되지 않아
    `window.pywebview.api` 가 통째로 비어 버린다(계산·닫기 모두 먹통).
    그래서 이 클래스는 메서드 말고 public 속성을 하나도 두지 않는다.
    위젯 참조는 `self._widget` 으로만 보관한다.
    """

    def __init__(self, widget: Widget) -> None:
        self._widget = widget

    def _window(self):
        return getattr(self._widget, "window", None)

    # 창 제어 ----------------------------------------------------------
    def version(self):
        return {"version": APP_VERSION, "repo": REPO}

    def minimize(self):
        """JS 브리지 스레드에서 창을 최소화한다(실패해도 예외를 JS 로 넘기지 않는다)."""
        window = self._window()
        if window is None:
            return False
        try:
            window.minimize()
        except Exception:
            return False
        return True

    def close(self):
        """창을 닫는다.

        destroy() 는 내부적으로 UI 스레드에 Invoke 하므로, JS 응답을 돌려주는
        같은 스레드에서 바로 부르지 않고 50ms 뒤 타이머 스레드에서 닫는다.
        호출은 즉시 True 를 돌려주므로 프라미스가 끊기지 않는다.
        """
        window = self._window()
        if window is None:
            return False
        if getattr(self, "_close_requested", False):
            return True
        self._close_requested = True

        def _destroy() -> None:
            try:
                window.destroy()
            except Exception:
                pass

        timer = threading.Timer(0.05, _destroy)
        timer.daemon = False  # 창이 닫히기 전에 프로세스가 끝나지 않게 한다
        timer.start()
        return True

    def set_on_top(self, value=True):
        return self._widget.apply_on_top(bool(value))

    def get_window_state(self):
        return {"always_on_top": self._widget.always_on_top}

    # 1회 체험 관리 ---------------------------------------------------
    def set_trials_panel(self, open_panel=None):
        """사이드바 펼치기/접기. 인자를 주지 않으면 지금 상태의 반대로 토글한다."""
        return self._widget.set_trials_panel(open_panel)

    def set_korean_ime(self):
        """한글 입력칸(이름·강사명·담당자·비고)에 포커스가 들어올 때 JS 가 부른다.

        비윈도우·실패 시에도 예외 없이 False 를 돌려준다(입력은 그대로 된다).
        """
        return set_korean_ime()

    def trials_list(self):
        store = trials.TrialStore()
        try:
            items = store.load()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"체험 기록을 불러오지 못했습니다. ({exc})"}
        return {
            "ok": True,
            "trials": trials.view_list(items),
            "counts": trials.summarize(items),
            "today": trials.today_iso(),
        }

    def trials_save(self, payload=None):
        store = trials.TrialStore()
        try:
            store.upsert(payload or {})
        except trials.TrialError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"저장하지 못했습니다. ({exc})"}
        return {"ok": True, "trials": trials.view_list(store.load())}

    def trials_delete(self, payload=None):
        trial_id = str((payload or {}).get("id") or "")
        store = trials.TrialStore()
        try:
            removed = store.remove(trial_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"삭제하지 못했습니다. ({exc})"}
        if not removed:
            return {"ok": False, "error": "삭제할 체험 기록을 찾지 못했습니다."}
        return {"ok": True, "trials": trials.view_list(store.load())}

    def trials_toggle(self, payload=None):
        payload = payload or {}
        store = trials.TrialStore()
        try:
            store.toggle(str(payload.get("id") or ""), str(payload.get("field") or ""))
        except trials.TrialError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"변경하지 못했습니다. ({exc})"}
        return {"ok": True, "trials": trials.view_list(store.load())}

    def trials_import(self, payload=None):
        """브리지가 늦게 붙기 전 화면이 localStorage 에 남긴 기록을 trials.json 으로 합친다.

        trials.json 이 우선이고, 이미 있는 건(같은 id 또는 이름·날짜·시간)은 건드리지 않는다.
        """
        records = (payload or {}).get("trials") if isinstance(payload, dict) else None
        store = trials.TrialStore()
        try:
            result = store.import_many(records or [])
        except trials.TrialError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"임시 기록을 옮기지 못했습니다. ({exc})"}
        return {
            "ok": True,
            "trials": trials.view_list(store.load()),
            "moved": result["moved"],
            "skipped": result["skipped"],
        }

    def check_update(self):
        return check_update()

    def open_release(self, url=""):
        target = url if isinstance(url, str) and url.startswith("https://") else RELEASES_URL
        try:
            webbrowser.open(target)
        except Exception:
            return False
        return True

    # 계산 --------------------------------------------------------------
    def presets(self):
        return {
            "ok": True,
            "presets": [
                {
                    "id": p.id,
                    "kind": p.kind,
                    "kind_label": p.kind_label,
                    "sessions": p.sessions,
                    "period_value": p.period_value,
                    "period_unit": p.period_unit,
                    "period_label": p.period_label,
                    "price": p.price,
                    "per_session": p.per_session,
                    "label": p.label,
                }
                for p in calculator.PRESETS
            ],
        }

    def date_calc(self, payload=None):
        payload = payload or {}
        try:
            return calculator.build_expiry_result(
                payload.get("start"),
                payload.get("value"),
                payload.get("unit", "months"),
                payload.get("label", ""),
            )
        except calculator.CalcError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"계산 중 오류가 발생했습니다. ({exc})"}

    def refund_calc(self, payload=None):
        payload = payload or {}
        try:
            return calculator.build_refund_result(
                payload.get("paid"),
                payload.get("used"),
                payload.get("per_session"),
                payload.get("sessions"),
                payload.get("label", ""),
            )
        except calculator.CalcError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"계산 중 오류가 발생했습니다. ({exc})"}

    def copy(self, text):
        return set_clipboard(str(text or ""))


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------


def api_public_members() -> list:
    """pywebview 가 재귀 탐색할 위험이 있는 Api 의 public 비메서드 멤버."""
    class _StandIn:
        window = None
        always_on_top = True

    api = Api(_StandIn())
    return [
        name
        for name in dir(api)
        if not name.startswith("_") and not callable(getattr(api, name, None))
    ]


def api_has_no_public_attributes() -> bool:
    return not api_public_members()


def work_area_check() -> bool:
    """작업 영역(rcWork) 조회가 이 환경에서 실제로 도는지 확인한다(--selftest).

    윈도우에서는 ctypes 구조체·서명이 틀리면 조용히 None 이 되어, 화면 밖 이탈
    방지와 가장자리 자석이 하나도 동작하지 않는다. 패키징한 exe 의 셀프테스트에서
    실제 모니터 작업 영역을 읽어 보게 해 그걸 막는다.
    """
    rect = work_area_rect(100, 100)
    if sys.platform != "win32":
        return rect is None
    if rect is None:
        return False
    left, top, right, bottom = rect
    return right > left and bottom > top


def trials_check() -> bool:
    """체험 기록 저장·정렬·앱글·필터가 이 환경에서 실제로 도는지 확인한다(--selftest).

    패키징한 exe 안에서도 trials.json 쓰기 경로·정렬·토글이 살아 있는지 본다.
    """
    import tempfile

    try:
        with tempfile.TemporaryDirectory() as tmp:
            store = trials.TrialStore(os.path.join(tmp, "trials.json"))
            # 오늘 날짜에 기대지 않도록 먼 미래 날짜로 검사한다(체험전이 지나 미등록으로
            # 보이는 규칙이 켜져 있어도 같은 결과가 나와야 한다).
            old = store.upsert(
                {"kind": "personal", "name": "정하은", "date": "2099-12-07", "time": "11:00", "phone": "010-7740-1290"}
            )
            new = store.upsert(
                {"kind": "group", "name": "박민서", "date": "2099-12-09", "time": "19:00"}
            )
            if [t["name"] for t in store.load()] != ["박민서", "정하은"]:
                return False
            store.toggle(old["id"], "paid")
            store.toggle(old["id"], "status")
            saved = store.get(old["id"])
            if not saved or not saved["paid"] or saved["status"] != trials.STATUS_REGISTERED:
                return False
            if trials.today_count(store.load(), today="2099-12-07") != 1:
                return False
            unpaid = trials.filter_trials(store.load(), status=trials.FILTER_UNPAID, today="2099-12-07")
            if [t["name"] for t in unpaid] != ["박민서"]:
                return False
            # 취소한 건은 저장·조회되고 미입금 목록에서 빠진다.
            cancelled = store.upsert(
                {"kind": "personal", "name": "한지민", "date": "2099-12-10", "time": "10:00", "status": "cancelled"}
            )
            if store.get(cancelled["id"])["status"] != trials.STATUS_CANCELLED:
                return False
            unpaid = trials.filter_trials(store.load(), status=trials.FILTER_UNPAID, today="2099-12-07")
            if any(t["name"] == "한지민" for t in unpaid):
                return False
            store.remove(cancelled["id"])
            store.remove(new["id"])
            # v1.1.7: 브리지가 늦게 붙기 전 localStorage 에 남은 기록을 합치는 길.
            moved = store.import_many(
                [
                    {"name": "임시기록", "date": "2099-12-11", "time": "10:00", "phone": "010-9876-5432"},
                    {"name": "정하은", "date": "2099-12-07", "time": "11:00"},  # 이미 있음
                ]
            )
            if moved != {"moved": 1, "skipped": 1}:
                return False
            return len(store.load()) == 2
    except Exception:
        return False


def selftest(strict: bool = False) -> int:
    from datetime import date

    checks = {
        "만료일 2개월": calculator.calculate_expiry(date(2026, 11, 23), 2, "months") == date(2027, 1, 22),
        "만료일 10주": calculator.calculate_expiry(date(2026, 11, 23), 10, "weeks") == date(2027, 1, 31),
        "환불 12회 5회 사용": calculator.calculate_refund(264_000, 5, 22_000, 12).refund == 127_600,
        "web/index.html": os.path.exists(resource_path("web", "index.html")),
        # Pretendard 를 web/fonts 에 직접 넣어 두었으므로 패키징에도 반드시 들어가야 한다.
        "Pretendard 웹폰트": all(
            os.path.exists(resource_path("web", "fonts", name))
            for name in (
                "Pretendard-Regular.otf", "Pretendard-Medium.woff2", "Pretendard-SemiBold.woff2",
                "Pretendard-Bold.woff2", "Pretendard-ExtraBold.woff2",
            )
        ),
        "버전 비교": is_newer("1.0.1", "1.0.0") and not is_newer("1.0.0", "1.0.0"),
        # 화면 밖·최소화 좌표는 거부하고 화면 안에 80px 이상 보이는 좌표만 받는다.
        "창 위치 검증": (
            is_position_visible(-32000, -32000, screen=(0, 0, 1920, 1080)) is False
            and is_position_visible(100, 100, screen=(0, 0, 1920, 1080)) is True
            and is_position_visible(1840, 100, screen=(0, 0, 1920, 1080)) is True
            and is_position_visible(1900, 100, screen=(0, 0, 1920, 1080)) is False
            and is_position_visible(4000, 100, screen=(0, 0, 1920, 1080)) is False
            and is_position_visible(-1800, 100, screen=(-1920, 0, 1920, 1080)) is True
        ),
        # 창을 작업 영역 밖으로 못 나가게 고정하고, 가장자리 14px 이내면 딱 붙인다.
        "화면 밖 이탈 방지·자석": (
            clamp_and_snap_position(-50, -30, 342, 478, (0, 0, 1920, 1040)) == (0, 0)
            and clamp_and_snap_position(1700, 900, 342, 478, (0, 0, 1920, 1040)) == (1578, 562)
            and clamp_and_snap_position(10, 300, 342, 478, (0, 0, 1920, 1040)) == (0, 300)
            and clamp_and_snap_position(100, 200, 342, 478, (0, 0, 1920, 1040)) == (100, 200)
        ),
        # index.html 이 window.pywebview.api 로 부르는 이름과 Api 메서드가 모두 맞는지 확인한다.
        "JS 브리지 메서드": all(
            callable(getattr(Api, name, None))
            for name in (
                "presets", "date_calc", "refund_calc", "copy", "get_window_state",
                "set_on_top", "minimize", "close", "check_update", "open_release", "version",
                "set_trials_panel", "trials_list", "trials_save", "trials_delete", "trials_toggle",
                "trials_import",
                "set_korean_ime",
            )
        ),
        # 1회 체험 관리 사이드바: 오른쪽 끝을 고정한 펼침·접힘과 화면 안 클램프.
        "사이드바 펼침·접힘": (
            panel_geometry(1000, 300, COLLAPSED_W, COLLAPSED_H, TRIAL_PANEL_WIDTH, True, (0, 0, 1920, 1040)) == (240, 300, 1104, 478)
            and panel_geometry(240, 300, 1104, 478, TRIAL_PANEL_WIDTH, False, (0, 0, 1920, 1040)) == (1000, 300, 344, 478)
            and panel_geometry(100, 300, COLLAPSED_W, COLLAPSED_H, TRIAL_PANEL_WIDTH, True, (0, 0, 1920, 1040)) == (0, 300, 1104, 478)
            and panel_geometry(1900, 300, COLLAPSED_W, COLLAPSED_H, TRIAL_PANEL_WIDTH, True, (0, 0, 1920, 1040)) == (816, 300, 1104, 478)
        ),
        "체험 관리 저장": trials_check(),
        # 취소 상태와 지난 체험 자동 미등록 판정, 비윈도우 한글 IME 안전성
        "체험 상태·한글 입력": (
            trials.STATUS_LABEL.get(trials.STATUS_CANCELLED) == "취소"
            and trials.next_status("none", past=True) == trials.STATUS_CANCELLED
            and trials.next_status("cancelled", past=True) == trials.STATUS_REGISTERED
            and trials.effective_status(
                {"date": "2026-12-01", "time": "10:00", "status": "pre"}, now="2026-12-07T10:00:00"
            )
            == trials.STATUS_NONE
            and trials.effective_status(
                {"date": "2026-12-01", "time": "10:00", "status": "cancelled"}, now="2026-12-07T10:00:00"
            )
            == trials.STATUS_CANCELLED
            and isinstance(set_korean_ime(), bool)
        ),
        "Api public 속성 없음": api_has_no_public_attributes(),
        # 윈도우에서는 실제 모니터 작업 영역을 읽어야 한다(다른 OS 는 None 이 정상).
        "작업 영역 조회": work_area_check(),
    }
    ok = all(checks.values())

    webview_ok = False
    webview_note = ""
    try:
        import webview  # noqa: F401

        webview_ok = True
        webview_note = getattr(webview, "__version__", "unknown")
    except Exception as exc:  # noqa: BLE001
        webview_note = f"{type(exc).__name__}: {exc}"

    for name, passed in checks.items():
        _say(f"  [{'OK' if passed else 'FAIL'}] {name}")
    _say(f"  [{'OK' if webview_ok else 'FAIL'}] pywebview {webview_note}")
    _say(f"  version: {APP_VERSION} | state: {state_path()}")
    _say("selftest: " + ("OK" if ok and (webview_ok or not strict) else "FAIL"))
    return 0 if ok and (webview_ok or not strict) else 1


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest(strict="--strict" in sys.argv)
    Widget().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
