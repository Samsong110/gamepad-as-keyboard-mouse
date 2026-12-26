"""录音状态提示 —— 屏幕底部一个不抢焦点的小胶囊。

为什么需要：本地识别这条链路没有微信输入法那个浮窗，按下去屏幕上什么都不动，
用户不知道「到底在不在录」，也就不知道自己该不该继续说。

三条硬约束（每一条都是踩过的）：

1. **绝不抢焦点。** 抢了焦点，pad2kb 注入前的「焦点没变」校验就失效，文字会打到别的窗口。
   做法：CreateWindowEx 时就带 WS_EX_NOACTIVATE，显示用 SW_SHOWNOACTIVATE，
   位移用 SWP_NOACTIVATE。事后补设置是不够的 —— 窗口创建的瞬间就已经激活了。
2. **绝不挡鼠标。** WS_EX_TRANSPARENT，点击直接穿透；WS_EX_TOOLWINDOW 让它不进 Alt+Tab。
3. **绝不拖慢主循环（125 Hz）。** 窗口跑在自己的线程和自己的消息循环里，
   主线程只是改一个状态、投一次消息，不等任何东西。

不用 tkinter 的原因：tk 的窗口必须先创建再改扩展样式，创建那一瞬会激活，
上面第 1 条就保不住；换成 Win32 才能在创建参数里一次写死。
"""

import ctypes
import threading
import time
from ctypes import wintypes as wt

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_LAYERED = 0x00080000

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1

WM_PAINT = 0x000F
WM_TIMER = 0x0113
WM_DESTROY = 0x0002
WM_ERASEBKGND = 0x0014

DT_LEFT = 0x0000
DT_VCENTER = 0x0004
DT_SINGLELINE = 0x0020
DT_NOPREFIX = 0x0800
TRANSPARENT = 1
TIMER_ID = 1

LRESULT = ctypes.c_ssize_t


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                ("right", wt.LONG), ("bottom", wt.LONG)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wt.HDC),
                ("fErase", wt.BOOL),
                ("rcPaint", RECT),
                ("fRestore", wt.BOOL),
                ("fIncUpdate", wt.BOOL),
                ("rgbReserved", ctypes.c_byte * 32)]


WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

# ---- 函数签名必须显式声明 ----
# 不声明时 ctypes 按 int（32 位）传参，64 位下 HWND/HRGN 这类指针会被截断，
# 报的是「argument N: OverflowError: int too long to convert」，看起来像参数写错，
# 其实是没告诉 ctypes 这是个指针。
def _sig(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


_sig(user32.DefWindowProcW, LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_sig(user32.RegisterClassW, wt.ATOM, ctypes.POINTER(WNDCLASSW))
_sig(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
_sig(user32.SetWindowRgn, wt.BOOL, wt.HWND, wt.HRGN, wt.BOOL)
_sig(user32.SetLayeredWindowAttributes, wt.BOOL, wt.HWND, wt.DWORD, ctypes.c_ubyte, wt.DWORD)
_sig(user32.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
_sig(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.InvalidateRect, wt.BOOL, wt.HWND, ctypes.POINTER(RECT), wt.BOOL)
_sig(user32.SetTimer, wt.WPARAM, wt.HWND, wt.WPARAM, wt.UINT, wt.LPVOID)
_sig(user32.KillTimer, wt.BOOL, wt.HWND, wt.WPARAM)
_sig(user32.PostMessageW, wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_sig(user32.PostQuitMessage, None, ctypes.c_int)
_sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_sig(user32.BeginPaint, wt.HDC, wt.HWND, ctypes.POINTER(PAINTSTRUCT))
_sig(user32.EndPaint, wt.BOOL, wt.HWND, ctypes.POINTER(PAINTSTRUCT))
_sig(user32.FillRect, ctypes.c_int, wt.HDC, ctypes.POINTER(RECT), wt.HBRUSH)
_sig(user32.DrawTextW, ctypes.c_int, wt.HDC, wt.LPCWSTR, ctypes.c_int,
     ctypes.POINTER(RECT), wt.UINT)
_sig(user32.GetMessageW, wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
_sig(user32.TranslateMessage, wt.BOOL, ctypes.POINTER(wt.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wt.MSG))

_sig(gdi32.CreateSolidBrush, wt.HBRUSH, wt.DWORD)
_sig(gdi32.DeleteObject, wt.BOOL, wt.HANDLE)
_sig(gdi32.Ellipse, wt.BOOL, wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
_sig(gdi32.SelectObject, wt.HANDLE, wt.HDC, wt.HANDLE)
_sig(gdi32.GetStockObject, wt.HANDLE, ctypes.c_int)
_sig(gdi32.SetBkMode, ctypes.c_int, wt.HDC, ctypes.c_int)
_sig(gdi32.SetTextColor, wt.DWORD, wt.HDC, wt.DWORD)
_sig(gdi32.CreateRoundRectRgn, wt.HRGN, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
_sig(gdi32.CreateFontW, wt.HFONT, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
     wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR)

# 颜色是 COLORREF，字节序是 BGR
COL_BG = 0x00201F1E        # #1E1F20
COL_TEXT = 0x00F3F1EE      # #EEF1F3
COL_DOT_REC = 0x003A3AFF   # #FF3A3A 红：正在录音
COL_DOT_THINK = 0x0000B4FF  # #FFB400 黄：识别中


class Indicator:
    """录音指示器。start() 之后可反复 recording() / thinking() / hide()。"""

    W = 220
    H = 48

    def __init__(self, enabled=True, verbose=False):
        self.enabled = bool(enabled)
        self.verbose = verbose
        self._hwnd = None
        self._thread = None
        self._proc = None          # 必须留住引用，否则回调会被回收导致崩溃
        self._font = None
        self._font_small = None
        self._state = "hidden"     # hidden / recording / thinking
        self._since = time.time()
        self._dead = False

    # ---------- 对外 ----------
    def start(self):
        """建好窗口并隐藏，最多等 2 秒。失败就当没有这个功能，绝不影响主功能。"""
        if not self.enabled:
            return False
        self._thread = threading.Thread(target=self._run, name="indicator", daemon=True)
        self._thread.start()
        t0 = time.time()
        while self._hwnd is None and time.time() - t0 < 2.0:
            if not self._thread.is_alive():
                break
            time.sleep(0.01)
        ok = self._hwnd is not None
        if not ok and self.verbose:
            print("INDICATOR 启动失败，语音提示不可用（不影响语音本身）", flush=True)
        return ok

    def recording(self):
        self._apply("recording")

    def thinking(self):
        self._apply("thinking")

    def hide(self):
        self._apply("hidden")

    def close(self):
        self._dead = True
        hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)

    # ---------- 内部 ----------
    def _apply(self, state):
        """可以从任意线程调用：只改状态、投消息，不等窗口线程。"""
        if not self.enabled or not self._hwnd:
            return
        hwnd = self._hwnd
        now = time.time()
        if state != "hidden" and self._state == state:
            return
        self._state = state
        self._since = now
        try:
            if state == "hidden":
                user32.KillTimer(hwnd, TIMER_ID)
                user32.ShowWindow(hwnd, SW_HIDE)
            else:
                sw = user32.GetSystemMetrics(0)
                sh = user32.GetSystemMetrics(1)
                x = max(0, (sw - self.W) // 2)
                y = max(0, sh - self.H - 96)
                user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, 0, 0,
                                    SWP_NOSIZE | SWP_NOACTIVATE)
                user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)   # 关键：不激活
                user32.SetTimer(hwnd, TIMER_ID, 200, None)   # 让秒数动起来
                user32.InvalidateRect(hwnd, None, False)
        except Exception as e:
            if self.verbose:
                print("INDICATOR 更新失败: %s" % e, flush=True)

    def _run(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
        except Exception:
            hinst = None
        cls = "pad2kb_indicator_v1"
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p)
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = cls
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:      # 1410 = 类已注册，可以继续
                if self.verbose:
                    print("INDICATOR 注册窗口类失败 err=%d" % err, flush=True)
                return

        ex = (WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
              | WS_EX_NOACTIVATE | WS_EX_LAYERED)
        hwnd = user32.CreateWindowExW(ex, cls, "pad2kb indicator", WS_POPUP,
                                      0, 0, self.W, self.H, None, None, hinst, None)
        if not hwnd:
            if self.verbose:
                print("INDICATOR 创建窗口失败 err=%d" % ctypes.get_last_error(), flush=True)
            return

        # 圆角 + 轻微半透明
        rgn = gdi32.CreateRoundRectRgn(0, 0, self.W + 1, self.H + 1, 16, 16)
        user32.SetWindowRgn(hwnd, rgn, True)
        user32.SetLayeredWindowAttributes(hwnd, 0, 238, 0x02)   # LWA_ALPHA

        # 负高度 = 字符高度；1=DEFAULT_CHARSET
        self._font = gdi32.CreateFontW(-17, 0, 0, 0, 500, 0, 0, 0,
                                       1, 0, 0, 4, 0, "Microsoft YaHei UI")
        self._font_small = gdi32.CreateFontW(-14, 0, 0, 0, 400, 0, 0, 0,
                                             1, 0, 0, 4, 0, "Microsoft YaHei UI")

        self._hwnd = hwnd   # 从这里开始，其它线程可以调 _apply()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_PAINT:
                self._paint(hwnd)
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_TIMER:
                user32.InvalidateRect(hwnd, None, False)
                return 0
            if msg == WM_DESTROY:
                user32.KillTimer(hwnd, TIMER_ID)
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _paint(self, hwnd):
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        if not hdc:
            return
        try:
            whole = RECT(0, 0, self.W, self.H)
            brush = gdi32.CreateSolidBrush(COL_BG)
            user32.FillRect(hdc, ctypes.byref(whole), brush)
            gdi32.DeleteObject(brush)

            state = self._state
            if state == "recording":
                dot = COL_DOT_REC
                text = self._elapsed_text()
            elif state == "thinking":
                dot = COL_DOT_THINK
                text = "识别中…"
            else:
                return

            # 圆点：必须把画刷和画笔「选进」DC，否则用的是默认的白色画刷
            old_pen = gdi32.SelectObject(hdc, gdi32.GetStockObject(8))    # NULL_PEN
            dbrush = gdi32.CreateSolidBrush(dot)
            old_brush = gdi32.SelectObject(hdc, dbrush)
            gdi32.Ellipse(hdc, 18, self.H // 2 - 7, 32, self.H // 2 + 7)
            gdi32.SelectObject(hdc, old_brush)
            gdi32.SelectObject(hdc, old_pen)
            gdi32.DeleteObject(dbrush)

            # 文字
            gdi32.SetBkMode(hdc, TRANSPARENT)
            gdi32.SetTextColor(hdc, COL_TEXT)
            old = gdi32.SelectObject(hdc, self._font)
            tr = RECT(42, 0, self.W - 12, self.H)
            user32.DrawTextW(hdc, text, -1, ctypes.byref(tr),
                             DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_NOPREFIX)
            gdi32.SelectObject(hdc, old)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    def _elapsed_text(self):
        sec = time.time() - self._since
        if sec < 1.0:
            return "正在聆听"
        if sec < 60:
            return "正在聆听 · %d 秒" % int(sec)
        return "正在聆听 · %d 分 %d 秒" % (int(sec) // 60, int(sec) % 60)


if __name__ == "__main__":
    # 自测：录音 3 秒 -> 识别中 2 秒 -> 隐藏
    import sys
    ind = Indicator(verbose=True)
    if not ind.start():
        print("启动失败")
        sys.exit(1)
    print("窗口已就绪，显示 3 秒（去看屏幕底部中间）")
    ind.recording()
    time.sleep(3)
    ind.thinking()
    time.sleep(2)
    ind.hide()
    print("已隐藏，1 秒后退出")
    time.sleep(1)
