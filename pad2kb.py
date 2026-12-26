"""pad2kb - 手柄当键鼠（XInput -> SendInput）

默认布局偏「看片 / 刷网页」：
  左摇杆      滚动：上下 = 垂直滚轮，左右 = 水平滚动
              按住扳机拖拽时，左摇杆改用来移动光标（速度 55%）
  右摇杆      鼠标移动
  L3          复制（Ctrl+C）
  R3          粘贴（Ctrl+V）
  LT / RT     鼠标右键 / 鼠标左键（按住不放，可拖选、拖窗口）
  D-Pad       上下左右 = 键盘方向键（轮盘打开时用来选功能，Y 键确认）
  A / B       语音输入（按住说话） / 呼出画屏轮盘（发鼠标侧键信号）
  X           画笔穿透开关（发 Ctrl+Alt+P 给画屏标注）
  Y           回车（在聊天框里就是「发送」）
  LB / RB     向右删除（Delete） / 向左删除（Backspace），按住连删
  Start       Esc
  Back        Tab
"""

import argparse
import atexit
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

# 本进程的可执行文件名（小写）。用来把「自己」和「用户切的窗口」区分开。
MY_EXE = os.path.basename(sys.executable).lower() if sys.executable else "python.exe"


class _NullStream:
    """吃掉所有输出的假流。

    **为什么要这个**：用 pythonw.exe 跑（开机自启就是这么跑的）时没有控制台，
    `sys.stdout` / `sys.stderr` 是 `None`，此时任何一个 `print()` 都会抛
    `AttributeError: 'NoneType' object has no attribute 'write'`。
    没有窗口的时候这个异常连看都看不见 —— 表现是「开机后什么都没发生」。
    所以必须在任何 print 之前把它们换成能接住写入的东西。
    """

    def write(self, s):
        return len(s) if s else 0

    def flush(self):
        pass

    def isatty(self):
        return False


if sys.stdout is None:
    sys.stdout = _NullStream()
if sys.stderr is None:
    sys.stderr = _NullStream()


class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
XBUTTON1 = 1
XBUTTON2 = 2
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_UNICODE = 0x0004
WHEEL_DELTA = 120

# 这些键在物理键盘上是「扩展键」，发事件时必须带 EXTENDEDKEY 标志，
# 否则被当成左半区那个键（最典型：右 Alt 被识别成左 Alt，输入法收不到）
EXT_KEYS = {
    0xA3, 0xA5,              # 右 Ctrl / 右 Alt
    0x21, 0x22, 0x23, 0x24,  # PageUp / PageDown / End / Home
    0x25, 0x26, 0x27, 0x28,  # 方向键
    0x2D, 0x2E,              # Insert / Delete
    0x5B, 0x5C,              # Win / 右 Win
    0x90, 0x91,              # NumLock / ScrollLock
    0x6F,                    # 小键盘 /
}


def _send_mouse(flags, dx=0, dy=0, data=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(dx, dy, data, flags, 0, None)
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]


def _cursor_pos():
    """读当前光标位置。用来判断『发了移动但光标没动』= 贴到屏幕边了。

    必须在 DPI 感知之后调用（见 main 里的 _enable_dpi_awareness）。
    不声明 DPI 感知时，1920×1080 + 125% 缩放会读成 1536×864 的虚拟坐标，
    每 1 物理像素的移动有一半概率落在同一个小数格子里 —— 于是"没动"被误报成贴边，
    日志里全是 (976,615) 这种明明在屏幕中间却喊贴边的怪记录。
    """
    p = _POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)


class _TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_advapi32 = ctypes.WinDLL("advapi32")


def is_admin():
    """本进程是不是管理员权限。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def pid_elevated(pid):
    """目标进程是不是管理员权限。拿不到（System 进程等）返回 None。"""
    if not pid:
        return None
    h = _k32.OpenProcess(0x1000, False, pid)          # QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        tok = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
            return None
        try:
            te = _TOKEN_ELEVATION()
            n = wintypes.DWORD()
            if not _advapi32.GetTokenInformation(
                    tok, 20, ctypes.byref(te), ctypes.sizeof(te), ctypes.byref(n)):
                return None
            return bool(te.TokenIsElevated)
        finally:
            _k32.CloseHandle(tok)
    finally:
        _k32.CloseHandle(h)


def foreground_elevated():
    """前台窗口属于管理员权限进程吗？

    这是「光标一进某个程序就推不动」的唯一正解判据。
    UIPI 在投递输入时会比对「前台窗口线程的完整性级别」，普通进程往管理员窗口
    发 SendInput 会被**整条静默丢弃** —— 连 MOUSEEVENTF_MOVE 都不挪光标，
    而且官方文档明说返回值不表示被 UIPI 拦。所以不能靠返回值判断，得自己看前台。
    """
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return bool(pid_elevated(pid.value))



# ---- 浏览器轮切（左摇杆左右推，用户 2026-11-07 定：横向滚动基本没用，改切浏览器）----
# Win32 窗口函数原型（句柄是 64 位，必须显式声明，否则 ctypes 按 32 位 int 截断）
user32.EnumWindows.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsIconic.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_k32.GetCurrentThreadId.restype = wintypes.DWORD
_k32.GetCurrentThreadId.argtypes = []
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


def _exe_of_window(hwnd):
    """窗口所属进程的 exe 文件名（小写）。拿不到返回 ''。"""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = _k32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        _k32.CloseHandle(h)


def _browser_windows(browsers):
    """当前打开的浏览器窗口：[hwnd, ...]，每个窗口单独算，按 exe 配置顺序再按 Z 序排。"""
    allw = _all_windows()
    z = {w["hwnd"]: i for i, w in enumerate(allw)}
    want = [b.lower() for b in browsers]
    order = {exe: i for i, exe in enumerate(want)}
    wins = [w["hwnd"] for w in allw if w["exe"] in want]
    wins.sort(key=lambda h: (order.get(_exe_of_window(h), 99),
                             z.get(h, 9999)))
    return wins
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]


def _big_screen_rect():
    """大屏的矩形 (left, top, right, bottom)。

    大屏 = 外接 1080p 那块（Windows 主显示器），不是分辨率最大的那块。
    2560x1440 是笔记本自带屏，物理上小，别往那儿放。
    """
    mons = list_monitors()
    if not mons:
        return (0, 0, 1920, 1080)
    for m in mons:
        if m[5]:
            return (m[1], m[2], m[3], m[4])
    best = max(mons, key=lambda m: (m[3] - m[1]) * (m[4] - m[2]))
    return (best[1], best[2], best[3], best[4])


def _activate_window(hwnd):
    """把窗口带到前台：移到最大那块屏（大屏），最大化，再抢焦点。失败返回 False。"""
    if not hwnd:
        return False
    try:
        left, top, right, bottom = _big_screen_rect()
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        try:
            user32.SetWindowPos(hwnd, None, left, top,
                                right - left, bottom - top, 0x0040)
        except Exception:
            pass
        user32.ShowWindow(hwnd, 3)
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        my_tid = _k32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != my_tid:
            attached = bool(user32.AttachThreadInput(my_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(my_tid, fg_tid, False)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False
def _all_windows():
    """所有可见主窗口：[{hwnd, exe, title}]，按 Z 序。"""
    hwnds = []

    def _cb(hwnd, _lp):
        hwnds.append(hwnd)
        return True

    _cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _cb_keep = _cb_t(_cb)
    user32.EnumWindows(_cb_keep, 0)
    out = []
    for hwnd in hwnds:
        if not user32.IsWindowVisible(hwnd):
            continue
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            continue
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        out.append({"hwnd": hwnd, "exe": _exe_of_window(hwnd),
                    "title": buf.value})
    return out


def _manual_window_list():
    """小方框（browser_panel.py）保存的窗口，解析成当前有效的 hwnd 列表。

    句柄还在就直接用；窗口关了重开过，就按 exe + 标题再找一遍。
    文件不存在 / 为空时返回 []，调用方就回落到自动认浏览器。
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "browser_windows.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            entries = json.load(f)
    except Exception:
        return []
    if not isinstance(entries, list):
        return []
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        hwnd = e.get("hwnd")
        if hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd):
            out.append(int(hwnd))
            continue
        exe = str(e.get("exe", "")).lower()
        title = str(e.get("title", ""))
        if exe:
            cands = [w for w in _all_windows()
                     if w["exe"] == exe and w["hwnd"] not in out]
            if not cands:
                continue
            pick = None
            if title:
                for w in cands:
                    if title in w["title"] or w["title"] in title:
                        pick = w
                        break
            if pick is None:
                pick = cands[0]
            out.append(pick["hwnd"])
    return out


def cycle_browser(direction, browsers):
    """在浏览器窗口之间轮切。direction: 'next' / 'prev'。

    优先用小方框（browser_panel.py）手动选的窗口；没有才按 config 的 browsers
    自动认（每个窗口单独算）。当前前台不是目标窗口时，next 从第一个开始，
    prev 从最后一个开始。只有一个窗口时直接把它带到前台；一个都没开时什么都不做。
    """
    manual = _manual_window_list()
    if manual:
        wins = manual
    else:
        if not browsers:
            return False
        wins = _browser_windows(browsers)
    if not wins:
        return False
    if len(wins) == 1:
        return _activate_window(wins[0])
    fg = user32.GetForegroundWindow()
    if fg in wins:
        idx = wins.index(fg)
    else:
        idx = -1 if direction == "next" else 0
    step = 1 if direction == "next" else -1
    return _activate_window(wins[(idx + step) % len(wins)])
class _MONITORINFO(ctypes.Structure):
    """MONITORINFOEX：比 MONITORINFO 多一个 szDevice，GetMonitorInfoW 能直接填。

    声明成同一个结构体给两处用 —— 之前 list_monitors 里另立了一个局部类，
    而 GetMonitorInfoW 的 argtypes 已经绑在 _MONITORINFO 上，于是每块屏都抛
    ArgumentError（ctypes 参数类型不认），日志里"显示器 2 块"根本打不出来。
    """
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


def list_monitors():
    """[(名字, 左, 上, 右, 下, 主屏?)]。多屏时贴边判断和日志都靠它。"""
    out = []
    MON = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                             ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def _cb(hmon, hdc, lprc, lp):
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out.append((mi.szDevice, r.left, r.top, r.right, r.bottom,
                        bool(mi.dwFlags & 1)))
        return True

    try:
        user32.EnumDisplayMonitors(0, 0, MON(_cb), 0)
    except Exception:
        pass
    return out


# 64 位下不声明 argtypes 会把句柄截成 32 位，拿回来是个野指针
user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL


def _enable_dpi_awareness():
    """声明物理像素坐标。不声明的话 GetCursorPos 返回被 125% 缩放过的值，
    贴边判断会大面积误报（数据见 _cursor_pos 的注释）。"""
    try:
        # -4 = PER_MONITOR_AWARE_V2，Win10 1703+
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        if shcore.SetProcessDpiAwareness(2) == 0:      # 2 = PER_MONITOR_DPI_AWARE
            return True
    except Exception:
        pass
    try:
        return bool(user32.SetProcessDPIAware())
    except Exception:
        return False


def _at_screen_edge(pt):
    """光标是否真的顶在所有显示器拼起来的虚拟桌面边界上（1 px 容差）。

    以前靠『发完移动光标的坐标没变』推贴边，这个判据在 DPI 缩放、指针加速、
    前台程序吞输入三种情况下都会误报，所以必须回到边界本身来判断。

    也不能只看光标所在的那块显示器：副屏摆在主屏左边时，两屏交界处
    （x = 主屏左边 = -1 那种）会被当成"到头了"，其实再推就过屏了。
    虚拟桌面是各显示器的最小外接矩形，它外面才是真的没地方去。
    """
    try:
        left = user32.GetSystemMetrics(76)      # SM_XVIRTUALSCREEN
        top = user32.GetSystemMetrics(77)       # SM_YVIRTUALSCREEN
        w = user32.GetSystemMetrics(78)         # SM_CXVIRTUALSCREEN
        h = user32.GetSystemMetrics(79)         # SM_CYVIRTUALSCREEN
        if w <= 0 or h <= 0:
            return False
        return (pt[0] <= left or pt[0] >= left + w - 1
                or pt[1] <= top or pt[1] >= top + h - 1)
    except Exception:
        return False


def _send_key(vk, up=False, extended=None):
    if extended is None:
        extended = vk in EXT_KEYS
    flags = 0
    if up:
        flags |= KEYEVENTF_KEYUP
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, 0, flags, 0, None)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def tap_key(vk):
    _send_key(vk, False)
    _send_key(vk, True)


def _tap_combo(vks):
    for vk in vks:
        _send_key(vk, False)
    for vk in reversed(vks):
        _send_key(vk, True)


WIDTH_UP_VKS = (0xA2, 0xA4, 0xDD)   # Ctrl+Alt+] 笔粗+（画屏热键）
WIDTH_DN_VKS = (0xA2, 0xA4, 0xDB)   # Ctrl+Alt+[ 笔粗-


def send_unicode_text(text, per_char_delay=0.002):
    """把文字当作「键盘打出来的字符」直接注入，完全不经过输入法和剪贴板。

    这是绕开输入法的关键：KEYEVENTF_UNICODE 让系统认为这些字符是键盘产生的，
    目标窗口收到的是正常的 WM_CHAR，所以任何接受键盘的地方都能吃下，
    包括禁用了输入法上下文的指纹浏览器、沙盒程序。
    """
    # 转成 UTF-16 code unit 序列（中文/emoji 都在 BMP 或代理对里）
    raw = text.encode("utf-16-le")
    units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    for unit in units:
        down = INPUT(type=INPUT_KEYBOARD)
        down.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, None)
        user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
        up = INPUT(type=INPUT_KEYBOARD)
        up.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None)
        user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
        if per_char_delay:
            time.sleep(per_char_delay)


def click(flags_down, flags_up):
    _send_mouse(flags_down)
    _send_mouse(flags_up)


def foreground_exe():
    """当前前台窗口的进程名，小写，例如 weixin.exe；取不到返回空串。

    为什么要这个：同一个回车键，在微信里是「发送」，在 Word 里是「换行」，
    在搜索框里是「开始搜索」。语音说完自动回车这件事，只该在聊天窗里干。
    """
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = kernel32.OpenProcess(0x1000, False, pid.value)   # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = os.path.basename(buf.value).lower()
            # 自己的进程一律报空串：录音浮窗属于本进程，万一它成了前台，
            # 会被误判成「用户切走了窗口」，白白丢掉这次识别结果。
            if name == MY_EXE:
                return ""
            return name
        return ""
    finally:
        kernel32.CloseHandle(h)


class _PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_ulong),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def game_running(games):
    """有没有游戏在跑：枚举全部进程，看 exe 名是不是在 games 集合里。

    为什么要这个：用户玩游戏时手柄要恢复成普通手柄（游戏自己读 XInput），
    pad2kb 再往里发键盘鼠标就会和游戏打架。所以检测到游戏就停掉全部映射，
    游戏一关就自动恢复。不用用户手动开关。
    返回正在跑的那个游戏 exe 名，没跑返回空串。
    """
    if not games:
        return ""
    try:
        snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if snap == wintypes.HANDLE(-1).value:
            return ""
        try:
            pe = _PROCESSENTRY32()
            pe.dwSize = ctypes.sizeof(pe)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                name = pe.szExeFile.lower()
                if name in games:
                    return name
                ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
            return ""
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        return ""


# 鼠标键动作 -> (按下标志, 松开标志)
BTN_MOUSE = {
    "mouse_left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    "mouse_right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    # 鼠标侧键（X1=后退键）：画屏标注 ScreenPen 靠这个信号呼出/收起轮盘（muse 2026-11-05 加）
    "mouse_x1": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
    "mouse_x2": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
}


VK = {
    "space": 0x20,
    "enter": 0x0D,
    "esc": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "pageup": 0x21,
    "pagedown": 0x22,
    "browser_back": 0xA6,
    "browser_forward": 0xA7,
    "vol_up": 0xAF,
    "vol_down": 0xAE,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "delete": 0x2E,
    # 修饰键（配 hold_ 前缀用，如 hold_alt_r = 按住右 Alt）
    "alt_l": 0xA4,
    "alt_r": 0xA5,   # 微信输入法语音输入 = 长按右 Alt
    "ctrl_l": 0xA2,
    "ctrl_r": 0xA3,
    "shift_l": 0xA0,
    "shift_r": 0xA1,
    "win": 0x5B,
    "f5": 0x74,
    "f11": 0x7A,
    "mute": 0xAD,
    "media_play": 0xB3,
    "next_track": 0xB0,
    "prev_track": 0xB1,
}

# 字母键（给 combo 组合键用，如 combo:ctrl_l+alt_l+p）
for _i in range(26):
    VK[chr(ord("a") + _i)] = 0x41 + _i

# 动作名前缀 hold_ ：按住期间保持按下，松开才抬起
HOLD_PREFIX = "hold_"


_click_blocked_warned = False

# 前台是不是「够不着」的高权限窗口。由主循环每 200 ms 刷一次，
# press_action 也读它 —— 因为 UIPI 拦截时 SendInput 的返回值不可信。
_UIPI_BLOCKED = False


def press_action(action, held_map):
    """动作开始。鼠标键和 hold_ 类会一直保持按下，直到 release_action。"""
    global _click_blocked_warned
    if not action:
        return
    flags = BTN_MOUSE.get(action)
    if flags:
        # 点击没有 SetCursorPos 那种替代路径：前台是管理员权限窗口时会被
        # UIPI 整条拦掉，表面上"按了没反应"。这里必须说清楚，否则很难猜。
        n = _send_mouse(flags[0], data=flags[2])
        if n == 0 or _UIPI_BLOCKED:
            if not _click_blocked_warned:
                print("WARN 点击没有送进去：前台是管理员权限的窗口"
                      "（视频号直播伴侣 finderlive / UU远程 GameViewer）。"
                      "请用「启动.bat」以管理员重开本程序。", flush=True)
                _click_blocked_warned = True
        else:
            _click_blocked_warned = False
        held_map[action] = ("mouse", flags)
        return
    if action.startswith("combo:"):
        # 组合键：按下时依次压下全部键，松开时逆序抬起（muse 2026-11-05）
        vks = []
        for part in action[len("combo:"):].split("+"):
            part = part.strip().lower()
            vk = VK.get(part)
            if vk is None and part.startswith("0x"):
                try:
                    vk = int(part, 16)
                except ValueError:
                    vk = None
            if vk is not None:
                vks.append(vk)
        for vk in vks:
            _send_key(vk, False)
        if vks:
            held_map[action] = ("combo", vks)
        return
    if action.startswith(HOLD_PREFIX):
        vk = VK.get(action[len(HOLD_PREFIX):])
        if vk is not None:
            _send_key(vk, False)
            held_map[action] = ("key", vk)
        return
    if action in VK:
        tap_key(VK[action])


def release_action(action, held_map):
    """动作结束。返回 True 表示确实抬起了某个按住的东西。"""
    got = held_map.pop(action, None)
    if not got:
        return False
    kind, payload = got
    if kind == "mouse":
        _send_mouse(payload[1], data=payload[2])
    elif kind == "combo":
        for vk in reversed(payload):
            _send_key(vk, True)
    else:
        _send_key(payload, True)
    return True

DEFAULT_BINDINGS = {
    # A = 语音键（按住说话）。原来 A 是鼠标左键，但 RT 已经是左键，重复了；
    # R3（按下右摇杆）空出来不用 —— 推摇杆时太容易误按，一按就开始录音。
    "A": "hold_alt_r",
    "B": "mouse_x1",   # 呼出/收起画屏标注轮盘（鼠标侧键信号，muse 2026-11-05）
    "X": "combo:ctrl_l+alt_l+o",   # 画屏标注穿透/作画切换（muse 2026-11-05）
    "Y": "enter",
    "L3": "combo:ctrl_l+c",   # 复制（muse 2026-11-07）
    "R3": "combo:ctrl_l+v",   # 粘贴（muse 2026-11-07）
    "LB": "delete",
    "RB": "backspace",
    "LT": "mouse_right",
    "RT": "mouse_left",
    "DPAD_UP": "up",
    "DPAD_DOWN": "down",
    "DPAD_LEFT": "left",
    "DPAD_RIGHT": "right",
    "START": "esc",
    "BACK": "tab",
}

BTN_BITS = [
    (0x0001, "DPAD_UP"),
    (0x0002, "DPAD_DOWN"),
    (0x0004, "DPAD_LEFT"),
    (0x0008, "DPAD_RIGHT"),
    (0x0010, "START"),
    (0x0020, "BACK"),
    (0x0040, "L3"),
    (0x0080, "R3"),
    (0x0100, "LB"),
    (0x0200, "RB"),
    (0x1000, "A"),
    (0x2000, "B"),
    (0x4000, "X"),
    (0x8000, "Y"),
]

DEFAULTS = {
    "slot": 1,
    "deadzone": 0.18,
    "curve": 1.9,
    "max_speed": 13.0,
    "fine_scale": 0.28,
    "drag_speed_scale": 0.55,
    "scroll_max": 0.35,
    "scroll_curve": 1.9,
    "hscroll_max": 0.3,
    "hscroll_curve": 1.9,
    "invert_scroll_y": False,
    "invert_scroll_x": False,
    "trigger_threshold": 100,
    # 左摇杆左右切浏览器：按这个顺序轮切（exe 小写）。
    "browsers": ["msedge.exe", "chrome.exe", "RoxyBrowser.exe"],
    # 左摇杆推到多远才切一次（0~1，归一化值）。
    "browser_cycle_threshold": 0.7,
    "tick_ms": 8,
    "voice_action": "hold_alt_r",
    # 语音走哪条链路：
    #   "ime"   = 长按右 Alt 交给微信输入法（即时、有浮窗，但只在接受输入法的窗口生效）
    #   "local" = 自己录音 + 本地识别 + 直接注入字符（慢 1~2 秒，但任何窗口都能用）
    "voice_engine": "local",
    "voice_mic": "dji mic",
    "voice_model": "models/faster-whisper-small",
    "voice_language": "zh",
    # whisper 的中文语料以繁体为主，只给 language="zh" 它会往繁体输出。
    # 这段提示词是给模型的上下文，明确要求简体（顺带把标点带出来）。
    # 想关掉就设成空字符串。
    "voice_prompt": "以下是普通话的句子，简体中文，带标点符号。",
    # 出字后再做一次繁转简兜底（模型偶尔还是会漏繁体）
    "voice_simplify": True,
    # 识别精度：1=最快但最容易读错，3=折中，5=最准但慢一倍
    "voice_beam": 3,
    # 录音期间在屏幕底部显示「正在聆听」小浮窗（不抢焦点、不挡鼠标）
    "voice_indicator": True,
    # 语音松手后自动回车发送。留空列表 = 所有程序都发；
    # 想只在某些程序里发，就写进去（例如 ["weixin.exe","qq.exe"]）。
    "voice_auto_send": False,
    "voice_send_delay_ms": 1200,
    "voice_send_apps": [],
    # 这些动作按住不放时自动连发（键盘上按住删除键就是连删，手柄不该只删一个字）。
    # 想连发的动作名写在这里，例如 ["backspace", "delete", "up", "down"]。
    "repeat_actions": ["backspace", "delete"],
    "repeat_delay_ms": 400,   # 第一次按下后等多久开始连发（和键盘的「重复延迟」同一个意思）
    "repeat_hz": 22,          # 连发频率
    "bindings": DEFAULT_BINDINGS,
}


def load_config(path):
    cfg = dict(DEFAULTS)
    if path:
        with open(path, "r", encoding="utf-8") as f:
            user = json.load(f)
        cfg.update({k: v for k, v in user.items() if k != "bindings"})
        b = dict(DEFAULT_BINDINGS)
        b.update(user.get("bindings", {}))
        cfg["bindings"] = b
    return cfg


def pick_slot(xi, preferred):
    """优先用配置里的槽位；如果它一动不动而别的槽位在动，就跟着换。"""
    if preferred is not None and preferred >= 0:
        return preferred
    return 0


def _pad_active(s):
    """这一帧里真有输入吗。Game Bar 合成的空壳槽位永远是全零，
    只靠 packetNumber 变化会把它误认成手柄。"""
    g = s.Gamepad
    return bool(g.wButtons or g.bLeftTrigger or g.bRightTrigger
                or abs(g.sThumbLX) > 2000 or abs(g.sThumbLY) > 2000
                or abs(g.sThumbRX) > 2000 or abs(g.sThumbRY) > 2000)


def _scan_once(xi, probe, exclude=None):
    """扫 slot 0~3，找到"活着"的那个手柄，返回 (slot, state)；没有就 None。

    判据是「数据包号在变」或「这一帧有非零读数」。Game Bar 那个空壳槽位是
    6 秒零变化 + 全零读数，能分开。

    **无线（2.4G / 蓝牙）务必走这个方法。** 手柄休眠、换电池、走出接收范围后
    重连，Windows 会重新枚举，XInput 把它塞到当时第一个空槽位 —— 编号不固定。
    启动时扫一次不够，运行中掉线也得再扫，否则程序会死等一个再也不出现的槽位，
    表现就是"窗口开着，推摇杆没反应"。
    """
    for s in range(4):
        if exclude is not None and s == exclude:
            continue
        t = XINPUT_STATE()
        if xi.XInputGetState(s, ctypes.byref(t)) != 0:
            probe.pop(s, None)
            continue
        prev = probe.get(s)
        probe[s] = t.dwPacketNumber
        if prev is not None and (t.dwPacketNumber != prev or _pad_active(t)):
            return s, t
    return None


class _Tee:
    """把 stdout/stderr 同时写进文件。控制台那份照旧，用户还能看。"""

    def __init__(self, stream, fh):
        self._stream = stream
        self._fh = fh

    def write(self, s):
        if self._stream is not None:
            try:
                self._stream.write(s)
            except Exception:
                pass
        try:
            self._fh.write(s)
            self._fh.flush()
        except Exception:
            pass
        return len(s) if s else 0

    def flush(self):
        for x in (self._stream, self._fh):
            try:
                if x is not None:
                    x.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def _start_logging(log_dir):
    """日志/run-YYYY-MM-DD.log，追加写。失败就静默放弃，不能因为写日志起不来。"""
    try:
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "run-%s.log" % time.strftime("%Y-%m-%d"))
        fh = open(path, "a", encoding="utf-8", buffering=1)
        fh.write("\n%s ========== pad2kb 启动 pid=%d 管理员=%s ==========\n"
                 % (time.strftime("%H:%M:%S"), os.getpid(), is_admin()))
        sys.stdout = _Tee(sys.stdout, fh)
        sys.stderr = _Tee(sys.stderr, fh)
        print("日志: %s" % path, flush=True)
        return path
    except Exception:
        return None


def main():
    global _UIPI_BLOCKED
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--seconds", type=float, default=0, help="0 = run forever")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--no-elevate", action="store_true",
                    help="不提权（调试用；这样进不了管理员权限的窗口）")
    ap.add_argument("--elevated-try", action="store_true",
                    help=argparse.SUPPRESS)   # 内部用：标记「已经提过一次了」
    args = ap.parse_args()
    # 启动.bat 提权被用户取消时会设这个，别再问第二遍 —— 一次启动只该弹一个 UAC
    if os.environ.get("PAD2KB_NO_ELEVATE") == "1":
        args.no_elevate = True

    # 控制台输出同时落一份文件。用户报"又不行了"的时候，控制台窗口早关了，
    # 没有日志就只能靠猜。按天一个文件，出问题直接把当天的发过来。
    _start_logging(os.path.join(os.path.dirname(os.path.abspath(__file__)), "日志"))

    # 没显式给 --config 就自动找同目录的 config.json。
    # 以前默认 None，等于**根本不读配置文件** —— 用户改 config.json 里的手感参数
    # 不会生效，还以为是"配置项没用"。启动.bat 也没传 --config，所以一直踩这个。
    if args.config is None:
        _guess = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
        if os.path.exists(_guess):
            args.config = _guess

    # 第一件事就声明 DPI 感知：之后所有 GetCursorPos 拿到的才是物理像素。
    # 顺序不能反 —— 进程一旦读过一次光标位置，Windows 就会锁死它的 DPI 上下文。
    _dpi_ok = _enable_dpi_awareness()

    # 单实例守卫。两个 pad2kb 同时跑，每个都会按摇杆发一份移动事件，
    # 表现是"鼠标突然快一倍、按键重复触发"，很难联想到是开了两份。
    #
    # 但光"直接退出"会坑人：用户上次双击 启动.bat，提权后的管理员实例撞上
    # 还在跑的旧普通实例，新实例一声不响地退了，剩下的还是那个进不了直播伴侣的
    # 旧进程 —— 用户以为"点了是也没用"。所以这里改成「喊旧实例优雅退出，接手」。
    _k32.CreateMutexW.restype = wintypes.HANDLE
    _k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL,
                                  wintypes.LPCWSTR]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.SetEvent.restype = wintypes.BOOL
    _k32.SetEvent.argtypes = [wintypes.HANDLE]
    _k32.ResetEvent.restype = wintypes.BOOL
    _k32.ResetEvent.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    # 手动重置事件：旧实例循环里轮询它，看到置位就抬起所有按键再退出
    #
    # 名字后缀只给测试用：设了 PAD2KB_INSTANCE 就换一套互斥/事件名，
    # 这样能在不影响用户正开着的那份的前提下试跑（否则测试一启动就会把它顶掉，
    # 用户看到的是"映射器突然没了"）。平时不设，名字就是默认那套。
    _inst = os.environ.get("PAD2KB_INSTANCE", "").strip()
    _suffix = ("_" + _inst) if _inst else ""
    _quit_evt = _k32.CreateEventW(None, True, False, "pad2kb_quit_event" + _suffix)
    # bInitialOwner=True：互斥对象"被持有"才代表进程活着。进程一退出（哪怕被强杀），
    # 内核自动释放，后面那个 WaitForSingleObject 才会返回 —— 这是接手的关键。
    _instance_mutex = _k32.CreateMutexW(None, True, "pad2kb_single_instance" + _suffix)
    if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
        print("已经有一个 pad2kb 在跑，正在请它退出…", flush=True)
        _k32.SetEvent(_quit_evt)
        # 等它抬起按键、释放互斥。返回值必须同时认两种：
        #   0   = WAIT_OBJECT_0，对方正常放了互斥；
        #   128 = WAIT_ABANDONED，对方进程是被终止的，内核把互斥交还给我们。
        # 只认 0 会把「已经接手成功」误判成「上一个没退出」（实测就是这么回事）。
        _w = _k32.WaitForSingleObject(_instance_mutex, 4000)
        if _w not in (0, 0x80):
            print("上一个 pad2kb 没有退出（可能按着键卡住了）。", flush=True)
            print("请手动关掉那个窗口，或者双击 紧急释放.bat 之后再启动。", flush=True)
            return 1
        print("上一个实例已退出，本次接手。", flush=True)

    # 复位退出事件。它是**手动重置**事件：一旦被置位就一直保持置位，
    # 不会自己弹回来。以前没有这一句，于是只要发生过一次"被新实例顶掉"，
    # 之后每次启动都会在第一圈循环里看到"收到重启请求"然后立刻退出 ——
    # 用户看到的是窗口一闪就没 / 双击了没反应，而且极难联想到是上一次的残留。
    _k32.ResetEvent(_quit_evt)

    # ---- 自动提权 ----
    # 用户报过两次同一个现象：光标一进「视频号直播伴侣」或「网易UU远程」就推不动。
    # 两次都是同一个原因 —— 那些程序以管理员权限运行，Windows 的 UIPI 会把
    # 普通进程发的 SendInput 整条丢掉。用户记不住「必须从这个 bat 启动」，
    # 所以干脆让程序自己看见就提权，别指望人记住。
    self_admin = is_admin()
    if (not self_admin and not args.no_elevate
            and not args.elevated_try and os.name == "nt"):
        print("当前是普通权限。视频号直播伴侣（finderlive.exe）、网易UU远程"
              "（GameViewer.exe）都是管理员权限跑的，Windows 会拦掉普通进程的"
              "鼠标键盘注入 —— 光标在那儿推不动、点击没反应。", flush=True)
        print("正在请求管理员权限，UAC 弹窗请点「是」…", flush=True)
        try:
            import subprocess
            _params = subprocess.list2cmdline(sys.argv) + " --elevated-try"
            # 先放掉互斥，否则新进程立刻撞上"已有实例"直接退出
            _k32.CloseHandle(_instance_mutex)
            _rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, _params, os.getcwd(), 1)
        except Exception as e:
            _rc = 0
            print("提权调用失败: %s: %s" % (type(e).__name__, e), flush=True)
        if int(_rc) > 32:
            print("已交给管理员实例，本窗口即将关闭。", flush=True)
            return 0
        print("提权被取消，继续用普通权限跑：那些窗口里光标能移但点击无效。",
              flush=True)
        _instance_mutex = _k32.CreateMutexW(None, True, "pad2kb_single_instance" + _suffix)
    self_admin = is_admin()

    cfg = load_config(args.config)
    slot = int(cfg["slot"])
    dz = float(cfg["deadzone"])
    curve = float(cfg["curve"])
    max_speed = float(cfg["max_speed"])
    fine = float(cfg["fine_scale"])
    drag_scale = float(cfg["drag_speed_scale"])
    scroll_max = float(cfg["scroll_max"])
    scroll_curve = float(cfg["scroll_curve"])
    hscroll_max = float(cfg["hscroll_max"])
    hscroll_curve = float(cfg["hscroll_curve"])
    inv_sy = -1.0 if cfg["invert_scroll_y"] else 1.0
    inv_sx = -1.0 if cfg["invert_scroll_x"] else 1.0
    browsers = [str(b).lower() for b in (cfg.get("browsers") or [])]
    browser_cycle_threshold = float(cfg.get("browser_cycle_threshold", 0.7))
    # ---- 游戏识别：玩游戏时停掉全部手柄映射，恢复成普通手柄 ----
    # 原理：游戏自己读 XInput，pad2kb 再发键盘鼠标会和游戏打架。
    # 每隔几秒扫一次进程，命中 games 列表就暂停映射，游戏关了自动恢复。
    _gd = cfg.get("game_detect") or {}
    game_enabled = bool(_gd.get("enabled", True))
    game_list = set(str(g).lower() for g in (_gd.get("games") or []))
    game_check_interval = float(_gd.get("check_interval_s", 2.0))
    if game_enabled:
        print("游戏识别已开启：%d 个游戏进程，%s 秒扫一次"
              % (len(game_list), game_check_interval), flush=True)
    trig_th = int(cfg["trigger_threshold"])
    voice_action = cfg.get("voice_action", "hold_alt_r")
    auto_send = bool(cfg.get("voice_auto_send", False))
    send_delay = float(cfg.get("voice_send_delay_ms", 1200)) / 1000.0
    send_apps = set(a.lower() for a in cfg.get("voice_send_apps") or [])
    voice_engine = str(cfg.get("voice_engine", "ime")).lower()
    repeat_set = set(a.lower() for a in cfg.get("repeat_actions") or [])
    repeat_delay = float(cfg.get("repeat_delay_ms", 400)) / 1000.0
    repeat_period = 1.0 / max(1.0, float(cfg.get("repeat_hz", 22)))
    bindings = cfg["bindings"]

    # ---- 本地识别（不经过输入法，任何窗口都能用）----
    voice_local = None
    if voice_engine == "local":
        try:
            import voice_local as _vl
            voice_local = _vl.LocalVoice(
                mic_keyword=cfg.get("voice_mic", ""),
                model_path=cfg.get("voice_model"),
                language=cfg.get("voice_language", "zh"),
                prompt=cfg.get("voice_prompt"),
                simplify=cfg.get("voice_simplify", True),
                beam_size=cfg.get("voice_beam", 3),
                log=lambda m: print("VOICE " + m, flush=True),
            )
            voice_local.warmup()   # 后台加载模型，别让用户按下去才等
            # 把生效的识别参数打出来：出繁体的时候第一件事就是确认提示词到底有没有带上
            print("识别参数: 提示词=%r beam=%s 繁转简=%s"
                  % (voice_local.prompt, voice_local.beam_size, voice_local.simplify),
                  flush=True)
        except Exception as e:
            print("本地语音模块不可用，退回输入法模式: %s: %s"
                  % (type(e).__name__, e), flush=True)
            voice_engine = "ime"
            voice_local = None
    print("语音链路: %s" % ("本地识别（任何窗口可用）" if voice_local else "微信输入法（长按右 Alt）"),
          flush=True)
    _vkeys = [n for n, a in bindings.items() if a == voice_action]
    print("语音键: %s（按住说话，松开出字）" % ("/".join(_vkeys) if _vkeys else "未绑定"),
          flush=True)

    # ---- 录音状态浮窗 ----
    # 本地识别没有输入法那个小浮窗，按下去屏幕上什么都不动，用户不知道自己该不该继续说。
    # 只在本地模式启用：输入法模式它自己有浮窗，再来一个会重复。
    indicator = None
    if voice_local is not None and cfg.get("voice_indicator", True):
        try:
            import voice_ui as _vu
            indicator = _vu.Indicator(verbose=args.verbose)
            if not indicator.start():
                indicator = None
        except Exception as e:
            print("录音浮窗不可用（不影响语音）: %s: %s" % (type(e).__name__, e), flush=True)
            indicator = None
    if indicator is not None:
        print("录音提示: 屏幕底部会显示「正在聆听」", flush=True)
        atexit.register(indicator.close)

    try:
        xi = ctypes.windll.LoadLibrary("xinput1_4.dll")
    except OSError:
        xi = ctypes.windll.LoadLibrary("xinput1_3.dll")

    st = XINPUT_STATE()
    wait_t0 = time.time()
    _hint_at = 0.0
    _probe = {}          # slot -> 上一次的 dwPacketNumber，用来发现"哪个槽位在动"

    # ---- 开机先静默找槽位 ----
    # 2026-11-03 踩的坑：config.json 里写死 slot 1，可手柄插上后枚举成了 slot 0，
    # 程序就一直"等待手柄"，用户看到的是"又不行了"。手柄切模式（X/P/S、
    # 有线/2.4G/蓝牙）会重新枚举，槽位不是固定值，死守某个数字迟早出事。
    if xi.XInputGetState(slot, ctypes.byref(st)) != 0:
        _scan_end = time.time() + 2.0
        while time.time() < _scan_end:
            _hit = _scan_once(xi, _probe)
            if _hit is not None:
                slot, st = _hit
                print("手柄在 XInput slot %d（config.json 里写的是别的槽位），已自动切过去"
                      % slot, flush=True)
                break
            time.sleep(0.15)

    while xi.XInputGetState(slot, ctypes.byref(st)) != 0:
        # 手柄没连就等下去，别像以前那样 30 秒后 return 2 自己退出 ——
        # 用户常常先开程序再开手柄（2.4G 接收器插上还要几秒才枚举出来），
        # 窗口一关他会以为程序坏了。真的槽位不对也靠这行提示看出来。
        if args.seconds and (time.time() - wait_t0) > args.seconds + 6:
            print("ERROR: slot %d 没有连上手柄" % slot, flush=True)
            print("hint: 真手柄通常在 slot 1；slot 0 可能是 GameBar 的幽灵设备", flush=True)
            return 2
        # 顺手扫其它槽位。手柄切模式（X/P/S、有线/蓝牙/2.4G）会重新枚举，
        # 槽位不一定是配置里那个 —— 死守 1 的表现就是"程序在跑，手柄没反应"。
        _hit = _scan_once(xi, _probe, exclude=slot)
        if _hit is not None:
            slot, st = _hit
            print("发现 XInput slot %d 有输入，自动改用它" % slot, flush=True)
        if xi.XInputGetState(slot, ctypes.byref(st)) == 0:
            break
        if time.time() - _hint_at > 5:
            _hint_at = time.time()
            print("等待手柄（XInput slot %d）… 打开手柄、推一下摇杆或按个键，"
                  "我在找它。2.4G 接收器只跑 X 模式。" % slot, flush=True)
        time.sleep(0.3)

    print("pad2kb running on XInput slot %d" % slot, flush=True)
    # 把 DPI 状态和屏幕尺寸打出来：以后"贴边/推不动"的排查第一步就看这行，
    # 坐标空间对不上（1536×864 那种）说明 DPI 感知没生效，日志会大面积误报。
    _sw = user32.GetSystemMetrics(0)
    _sh = user32.GetSystemMetrics(1)
    print("DPI 感知: %s ｜ 主屏 %dx%d ｜ 光标 %s"
          % ("已开启" if _dpi_ok else "失败(坐标会被缩放，贴边判断不可信)",
             _sw, _sh, _cursor_pos()), flush=True)
    _mons = list_monitors()
    if len(_mons) > 1:
        # 多屏时"屏幕"是两个矩形，副屏在主屏左边就是负坐标。
        # 以前日志里只有主屏尺寸，看到 (-1221, 626) 这种坐标会以为是坏值。
        print("显示器 %d 块: %s" % (len(_mons), " ｜ ".join(
            "%s%s (%d,%d)-(%d,%d)" % (m[0], "(主)" if m[5] else "",
                                      m[1], m[2], m[3], m[4]) for m in _mons)),
              flush=True)
    # 权限状态放在最显眼的位置：这是「推不动」最常见的原因，
    # 不该等用户碰到才去猜。
    if self_admin:
        print("权限: 管理员 ✓ （所有窗口都能控制，包括视频号直播伴侣 / UU远程）",
              flush=True)
    else:
        print("权限: 普通 ✗ 视频号直播伴侣 / UU远程 / 任务管理器 里光标推不动、"
              "点击无效（UIPI）。请关掉后用 启动.bat 重新启动并点「是」。",
              flush=True)
    print("退出请按 Ctrl+C。直接关窗口可能导致按键卡住；卡住了就双击 紧急释放.bat", flush=True)

    period = float(cfg["tick_ms"]) / 1000.0
    idle_since = 0.0          # 连续没输入的起点；0 = 刚刚还有动作
    acc_x = 0.0
    acc_y = 0.0
    # 堵死检测用的状态（只在 --verbose 下维护）
    stall_ref = None          # 这一轮"没动"的参考坐标
    stall_since = 0.0         # 从什么时候开始没动
    stall_reported = set()    # 已经报过的坐标，同一处只报一次
    frozen_reported = False
    blocked_reported = False
    # UIPI 状态：前台是不是够不着的高权限窗口，每 200 ms 刷新一次。
    # 不能每帧都查（OpenProcess 有系统调用开销，125 Hz 下没必要）。
    uipi_check_at = 0.0
    # 游戏识别状态：每隔 game_check_interval 秒扫一次进程。
    # 检测到游戏就进入游戏模式（停掉全部映射，手柄恢复成普通手柄），
    # 游戏关了自动恢复。不用用户手动开关。
    game_check_at = 0.0
    game_mode = False
    game_name = ""
    # 无线手柄会掉线重连：休眠、换电池、走出接收范围。断线期间每隔一会儿
    # 重扫一遍槽位（重连后编号可能变），并节流打印，别刷屏。
    dc_at = 0.0
    dc_warned = False
    pen_on = False         # 画笔状态跟踪：B 按下=开、X 按下=关（手柄侧记账）
    sb_dir = None          # 肩键调粗细：当前方向
    sb_at = 0.0            # 肩键调粗细：上次步进时间
    width_dir = None       # 右摇杆调粗细：当前方向
    width_at = 0.0         # 右摇杆调粗细：上次步进时间
    stick_nav_dir = None   # 左摇杆轮盘导航：当前方向（B 按住时）
    stick_nav_at = 0.0     # 左摇杆轮盘导航：上次步进时间
    browser_cycle_armed = True   # 左摇杆切浏览器：推满才切一次，回中才重新待命
    acc_scroll_y = 0.0
    acc_scroll_x = 0.0
    last_move_mode = ""
    scrolled_once = False
    prev_buttons = 0xFFFF
    prev_trig = {"LT": False, "RT": False}
    # 按住连发：按钮名 -> [vk, 下一次该发的时刻]
    repeaters = {}
    # 语音松手后要发自动回车的时间点；0 = 没有待发送
    pending_send_at = 0.0
    # 按下语音键那一刻的窗口进程。松手 1 秒后再查前台是不可靠的：
    # 输入法的录音浮窗可能抢焦点，或者用户中途切了窗口。
    voice_target = ""
    # 按住状态：action -> (kind, payload)。断线 / 退出时必须全部抬起，
    # 否则鼠标卡在按下、或右 Alt 卡住导致键盘说话模式不退出。
    held_actions = {}
    # 本地语音：正在录音 / 识别结果待注入
    local_recording = False
    pending_texts = []

    def on_recognized(text):
        """识别线程回调。这里只往队列里放，注入由主线程做（注入要 125 Hz 之外单独处理）。"""
        pending_texts.append(text)
        if indicator is not None:
            indicator.hide()      # 识别完了，浮窗收起；紧接着主线程就把文字打出去

    def release_held(reason=""):
        for action in list(held_actions.keys()):
            release_action(action, held_actions)
            if reason:
                print("SAFETY: released %s (%s)" % (action, reason), flush=True)
        for k in prev_trig:
            prev_trig[k] = False

    atexit.register(release_held)

    start = time.time()

    def axis_norm(raw):
        v = raw / 32767.0
        sign = -1.0 if v < 0 else 1.0
        a = abs(v)
        if a <= dz:
            return 0.0
        return sign * ((a - dz) / (1.0 - dz))

    # 退出原因：True 表示是「被新实例顶掉」。返回码 7 让 启动.bat 知道
    # 这个窗口不是出错退的，可以直接关掉 —— 否则用户会看到一个停在
    # 「请按任意键继续」的黑窗口，以为程序还在跑。
    takeover_exit = False

    while True:
        if args.seconds and (time.time() - start) > args.seconds:
            print("done (time limit)", flush=True)
            break

        # 被新实例顶掉（用户又双击了一次 启动.bat）：别硬抢，安静退出，
        # 退出前 atexit 会把按着的键都抬起来。
        if _k32.WaitForSingleObject(_quit_evt, 0) == 0:
            print("收到重启请求，正在退出（先松开所有按着的键）…", flush=True)
            takeover_exit = True
            break

        if xi.XInputGetState(slot, ctypes.byref(st)) != 0:
            release_held("pad disconnected")
            repeaters.clear()
            if local_recording and voice_local is not None:
                local_recording = False
                voice_local.stop_async(lambda t: None)   # 断线了，这次录音丢掉
                if indicator is not None:
                    indicator.hide()
            # 无线重连不一定回到原来的槽位：Windows 重新枚举后，XInput 会把它
            # 塞进当时第一个空槽位。只盯着老槽位就会一直等不到（推摇杆没反应，
            # 而且手柄明明亮着）。所以断线期间也要扫全 0~3。
            _hit = _scan_once(xi, _probe)
            if _hit is not None:
                slot, st = _hit
                dc_at = 0.0
                dc_warned = False
                print("手柄回来了，这次在 XInput slot %d" % slot, flush=True)
                continue
            if not dc_warned:
                print("手柄断线（无线休眠 / 换电池 / 走出接收范围），"
                      "正在自动重连，手柄唤醒后直接就能用…", flush=True)
                dc_warned = True
                dc_at = time.time()
            elif time.time() - dc_at > 20:
                dc_at = time.time()
                print("仍在等待手柄重连（XInput slot %s）…" % slot, flush=True)
            time.sleep(0.25)
            continue

        # ---- 游戏识别：玩游戏时停掉全部映射 ----
        # 每隔 game_check_interval 秒扫一次进程。检测到游戏就进入游戏模式：
        # 先把按着的键都抬起来，然后跳过这一轮的全部输入处理 —— 手柄的
        # XInput 信号游戏自己会读，pad2kb 不再往里发键盘鼠标，就不打架了。
        # 游戏关了自动恢复映射。游戏列表在 config.json 的 game_detect.games 里。
        if game_enabled:
            _t_now = time.time()
            if _t_now >= game_check_at:
                game_check_at = _t_now + game_check_interval
                _found = game_running(game_list)
                if _found and not game_mode:
                    game_mode = True
                    game_name = _found
                    release_held("检测到游戏 %s，暂停映射" % _found)
                    repeaters.clear()
                    print("游戏模式：检测到 %s，映射已暂停，手柄恢复成普通手柄"
                          % _found, flush=True)
                elif not _found and game_mode:
                    game_mode = False
                    print("游戏已退出（%s），映射恢复" % game_name, flush=True)
                    game_name = ""
            if game_mode:
                time.sleep(0.05)
                continue

        g = st.Gamepad
        lx = axis_norm(g.sThumbLX)
        ly = axis_norm(g.sThumbLY)
        rx = axis_norm(g.sThumbRX)
        ry = axis_norm(g.sThumbRY)

        # ---- UIPI 前台检查 ----
        # 视频号直播伴侣（finderlive.exe）、网易UU远程（GameViewer.exe）都以管理员
        # 权限运行。普通权限的 pad2kb 往它们发 SendInput 会被整条丢掉，而且
        # SendInput 的返回值**不保证**反映拦截（官方文档原话），所以不能等它返回 0，
        # 得自己看前台窗口是谁。
        _t_now = time.time()
        if _t_now >= uipi_check_at:
            uipi_check_at = _t_now + 0.2
            _new_blocked = (not self_admin) and foreground_elevated()
            if _new_blocked != _UIPI_BLOCKED:
                _UIPI_BLOCKED = _new_blocked
                if _new_blocked:
                    print("UIPI 前台是管理员权限窗口（视频号直播伴侣 / UU远程）："
                          "Windows 会拦掉本进程的鼠标注入，SetCursorPos 也一样拦 —— "
                          "这里推不动光标。请关掉本窗口，用 启动.bat 重新启动并点「是」。",
                          flush=True)
                else:
                    print("UIPI 已离开高权限窗口，恢复正常注入", flush=True)

        # L3 已改成复制（Ctrl+C，2026-11-07），精调（按住 L3 降速到 28%）随之取消。
        # 如以后想恢复精调，改回 fine_mode = bool(g.wButtons & 0x0040) 即可。
        fine_mode = False
        scale = fine if fine_mode else 1.0
        b_held = bool(g.wButtons & 0x2000)   # B 按住中＝轮盘显示中

        # 语音键按住期间冻结摇杆：说话时手会把摇杆压歪一点，
        # 光标一飘就把正在编辑的输入框拖花了。
        # 本地识别这条路径不进 held_actions，所以还要看 local_recording，
        # 否则「按住 A 说话」时左拇指搭在摇杆上会让页面一直滚。
        frozen = (voice_action in held_actions) or local_recording
        if frozen and not frozen_reported and (rx or ry or lx or ly):
            print("FROZEN 摇杆被冻结：语音键还按着或录音没收尾，松开就恢复", flush=True)
            frozen_reported = True
        elif not frozen:
            frozen_reported = False
        if frozen:
            acc_x = 0.0
            acc_y = 0.0
            acc_scroll_x = 0.0
            acc_scroll_y = 0.0

        # ---- 拖拽模式 ----
        # 有鼠标键被按住时（RT 按住 = 左键按住，用于拖选文字/拖窗口），
        # 光标改由左摇杆控制：右手食指按着扳机时，拇指再推右摇杆会互相打架。
        dragging = any(k in BTN_MOUSE for k in held_actions)
        pen_mode = pen_on and not b_held   # 画笔状态（轮盘没开）：左摇杆移动、右摇杆调粗细
        if dragging and not b_held:
            mvx, mvy = (lx, ly) if (lx or ly) else (rx, ry)
            mv_scale = scale * drag_scale
        elif pen_mode:
            mvx, mvy = (lx, ly) if (lx or ly) else (rx, ry)
            mv_scale = scale
        else:
            mvx, mvy = rx, ry
            mv_scale = scale

        # ---- 光标移动 ----
        if (mvx or mvy) and not frozen:
            vx = (abs(mvx) ** curve) * (1 if mvx > 0 else -1) * max_speed * mv_scale
            vy = (abs(mvy) ** curve) * (1 if mvy > 0 else -1) * max_speed * mv_scale
            acc_x += vx
            acc_y += vy
            dx = int(acc_x)
            dy = int(acc_y)
            if dx or dy:
                acc_x -= dx
                acc_y -= dy
                # 堵死检测：不在单拍里比位置。
                # SendInput 只是把事件塞进输入队列，系统那个处理线程（RIT）不一定
                # 在它返回时就挪好光标，单拍比较会出一堆假警报（明明在屏幕中间喊贴边）。
                # 改成看 400 ms 窗口：这么久光标一点没动，才是真的推不动。
                if _UIPI_BLOCKED:
                    # 前台够不着。别发 SendInput 了（发了也是白发，而且官方文档
                    # 明确说返回值不表示被 UIPI 拦 —— 2026-11-03 实测：向
                    # 视频号直播伴侣发移动，返回 1「成功」，光标位移 0）。
                    #
                    # SetCursorPos 也试一下，但别抱希望：它同样受 UIPI 限制
                    # （MSDN 原话：permitted to set the cursor position only if
                    # they have the same or higher integrity level as the
                    # foreground window）。实测一样挪不动。留着只是因为零成本，
                    # 万一某些系统版本放行。
                    #
                    # 真正能解的只有一件事：本程序也以管理员权限运行。
                    _p = _cursor_pos()
                    user32.SetCursorPos(_p[0] + dx, _p[1] - dy)
                else:
                    _n = _send_mouse(MOUSEEVENTF_MOVE, dx, int(-dy))
                    if _n == 0:
                        # 返回值确实报错时的兜底（前台检查还没刷新那 200 ms 的保险）
                        _p = _cursor_pos()
                        user32.SetCursorPos(_p[0] + dx, _p[1] - dy)
                        if not blocked_reported:
                            print("WARN SendInput 被拦（返回 0）：前台是管理员权限的窗口"
                                  "（视频号直播伴侣 / UU远程）；请用 启动.bat 以管理员重开",
                                  flush=True)
                            blocked_reported = True
                    else:
                        blocked_reported = False

                # 堵死检测（只在 --verbose 下做）
                if args.verbose:
                    _after = _cursor_pos()
                    _tnow = time.perf_counter()
                    if stall_ref is None or _after != stall_ref:
                        stall_ref = _after
                        stall_since = _tnow
                    elif _tnow - stall_since >= 0.4:
                        # 真堵住了：分两种情况报，免得用户以为程序坏了
                        edge = _at_screen_edge(_after)
                        if stall_ref not in stall_reported:
                            if edge:
                                print("EDGE 光标贴边 %s：推了 0.4 秒没动，屏幕到头了"
                                      "（往回推就出来）" % (_after,), flush=True)
                            else:
                                print("WARN 推不动 %s：不在屏幕边界却 0.4 秒没挪，"
                                      "前台程序可能吞了鼠标输入" % (_after,), flush=True)
                            stall_reported.add(stall_ref)
                            if len(stall_reported) > 64:
                                stall_reported.clear()   # 别无限长，够用就行
                        stall_since = _tnow
                else:
                    stall_ref = None
                mode = "L-drag" if dragging else "R"
                if args.verbose and last_move_mode != mode:
                    print("STICK(%s) -> cursor moved (%d,%d)" % (mode, dx, -dy), flush=True)
                    last_move_mode = mode

        # ---- 左摇杆 -> 轮盘导航（B 按住、轮盘显示期间，用户 2026-11-05 定）----
        wheel_nav = b_held and not frozen
        if wheel_nav:
            if max(abs(lx), abs(ly)) > 0.55:
                if abs(lx) >= abs(ly):
                    _d = "right" if lx > 0 else "left"
                else:
                    _d = "up" if ly > 0 else "down"
                _now = time.time()
                if _d != stick_nav_dir or _now - stick_nav_at >= 0.30:
                    tap_key(VK[_d])   # 每 0.3 秒一步，不要太快
                    stick_nav_dir = _d
                    stick_nav_at = _now
            else:
                stick_nav_dir = None

        # ---- 肩键 -> 画笔粗细（画笔状态时 LB 减 / RB 加，用户 2026-11-05 定）----
        if pen_mode:
            repeaters.pop("LB", None)   # 防删除/退格连发在画笔状态下失控
            repeaters.pop("RB", None)
            if not frozen:
                _sb = None
                if g.wButtons & 0x0200:
                    _sb = "up"
                elif g.wButtons & 0x0100:
                    _sb = "down"
                if _sb:
                    _now = time.time()
                    if _sb != sb_dir or _now - sb_at >= 0.15:
                        _tap_combo(WIDTH_UP_VKS if _sb == "up" else WIDTH_DN_VKS)
                        sb_dir = _sb
                        sb_at = _now
                else:
                    sb_dir = None

        # ---- 左摇杆 -> 滚动（拖拽期间让位给光标移动）----
        if ly and not frozen and not dragging and not wheel_nav and not pen_mode:
            acc_scroll_y += (abs(ly) ** scroll_curve) * (1 if ly > 0 else -1) * scroll_max
            ticks = int(acc_scroll_y)
            if ticks:
                acc_scroll_y -= ticks
                _send_mouse(MOUSEEVENTF_WHEEL, 0, 0, int(ticks * WHEEL_DELTA * inv_sy))
                if args.verbose and not scrolled_once:
                    print("LSTICK -> wheel %+d" % (ticks * inv_sy), flush=True)
                    scrolled_once = True

        # ---- 左摇杆左右 -> 切浏览器（横向滚动基本没用，用户 2026-11-07 定）----
        # 推满才切一次，推住不连切；摇杆回中（<0.3）才重新待命。
        if not frozen and not dragging and not wheel_nav and not pen_mode:
            if abs(lx) >= browser_cycle_threshold:
                if browser_cycle_armed:
                    _d = "next" if lx > 0 else "prev"
                    if cycle_browser(_d, browsers):
                        if args.verbose:
                            print("LSTICK -> browser %s" % _d, flush=True)
                    browser_cycle_armed = False
            elif abs(lx) < 0.3:
                browser_cycle_armed = True

        pressed = g.wButtons & ~prev_buttons
        released = prev_buttons & ~g.wButtons
        if pressed & 0x2000:   # B：轮盘开盘同时画笔开
            pen_on = True
        if pressed & 0x4000:   # X：只关画笔
            pen_on = False
        # 待发送期间又按了任意键，说明用户要自己操作，撤掉这次自动回车
        if pressed:
            pending_send_at = 0.0
        for bit, name in BTN_BITS:
            action = bindings.get(name)
            if not action:
                continue
            if pen_mode and name in ("LB", "RB"):
                if released & bit:
                    repeaters.pop(name, None)
                continue   # 画笔状态：肩键归粗细控制
            is_voice = (action == voice_action)
            if pressed & bit:
                if is_voice:
                    voice_target = foreground_exe()
                started_local = False
                if is_voice and voice_local is not None:
                    ok, info = voice_local.start()
                    if ok:
                        local_recording = True
                        started_local = True
                        if indicator is not None:
                            indicator.recording()
                        if args.verbose:
                            print("BTN %s DOWN -> 本地录音（%s）" % (name, info), flush=True)
                    else:
                        print("VOICE 录音启动失败（%s），这次改用输入法" % info, flush=True)
                if not started_local:
                    if args.verbose:
                        print("BTN %s DOWN -> %s" % (name, action), flush=True)
                    press_action(action, held_actions)
                    # 删除键之类：按一下走 press_action 已经发过一次，这里排上连发
                    if action in repeat_set and action in VK:
                        repeaters[name] = [VK[action], time.time() + repeat_delay, 0]
            if released & bit:
                repeaters.pop(name, None)
                if is_voice and local_recording:
                    local_recording = False
                    if indicator is not None:
                        indicator.thinking()      # 识别那 1~2 秒也要有反馈，否则像是没反应
                    voice_local.stop_async(on_recognized)
                    if args.verbose:
                        print("BTN %s UP   -> 停止录音，识别中" % name, flush=True)
                else:
                    was_held = release_action(action, held_actions)
                    if was_held and args.verbose:
                        print("BTN %s UP   -> %s" % (name, action), flush=True)
                    if was_held and auto_send and is_voice:
                        pending_send_at = time.time() + send_delay
                        if args.verbose:
                            print("VOICE 说完，%.1f 秒后自动回车" % send_delay, flush=True)
        prev_buttons = g.wButtons

        for trg, val in (("LT", g.bLeftTrigger), ("RT", g.bRightTrigger)):
            now = val >= trig_th
            action = bindings.get(trg)
            if now and not prev_trig[trg]:
                if args.verbose and action:
                    print("TRG %s DOWN -> %s (raw %d)" % (trg, action, val), flush=True)
                press_action(action, held_actions)
            elif not now and prev_trig[trg]:
                if release_action(action, held_actions) and args.verbose:
                    print("TRG %s UP   -> %s" % (trg, action), flush=True)
            prev_trig[trg] = now

        # ---- 按住连发 ----
        # 键盘上按住删除键会连续删，手柄按一下只删一个字，会很难用。
        if repeaters:
            now_t = time.time()
            for nm, item in list(repeaters.items()):
                vk, due, fired = item
                if now_t < due:
                    continue
                tap_key(vk)
                # 按固定节拍往后排；卡顿后不补发，避免一次涌出一长串
                item[1] = max(due + repeat_period, now_t + repeat_period)
                item[2] = fired + 1
                if args.verbose and fired == 0:
                    print("REPEAT %s 开始连发（%.0f Hz）" % (nm, 1.0 / repeat_period), flush=True)

        # ---- 本地识别的文字注入 ----
        # 识别要 1~2 秒，这段时间里用户可能已经切到别的窗口。
        # 打到错误的地方比「没输入」糟糕得多，所以焦点变了就放弃这一次。
        while pending_texts:
            text = pending_texts.pop(0)
            if not text:
                if args.verbose:
                    print("VOICE 没有识别到文字", flush=True)
                continue
            exe = foreground_exe()
            if voice_target and exe and exe != voice_target:
                print("VOICE 跳过注入：焦点已切到 %s（说话时是 %s）"
                      % (exe, voice_target), flush=True)
                continue
            send_unicode_text(text)
            print("VOICE 已输入 %d 字 -> %s" % (len(text), exe or "?"), flush=True)

        # ---- 语音说完的自动回车 ----
        # 延迟到这里才发，是因为「松手」和「文字真正上屏」之间有一段时间：
        # 输入法要把最后几个字识别完、加好标点。立刻回车会把半句话发出去。
        if pending_send_at and time.time() >= pending_send_at:
            pending_send_at = 0.0
            exe = foreground_exe()
            if voice_action in held_actions:
                if args.verbose:
                    print("AUTO SEND 跳过：语音键还按着", flush=True)
            elif not voice_target:
                if args.verbose:
                    print("AUTO SEND 跳过：取不到前台窗口", flush=True)
            elif send_apps and voice_target not in send_apps:
                if args.verbose:
                    print("AUTO SEND 跳过：说话时前台是 %s，不在白名单里"
                          % voice_target, flush=True)
            elif exe and exe != voice_target and not exe.startswith("wetype"):
                if args.verbose:
                    print("AUTO SEND 跳过：回车前焦点已切到 %s" % exe, flush=True)
            else:
                tap_key(VK["enter"])
                if args.verbose:
                    print("AUTO SEND -> enter  (%s)" % voice_target, flush=True)

        # 空闲降频：连续 1 秒完全没有输入，就把节拍从 8 ms 降到 30 ms（约 33 Hz）。
        # 用户要的是「平时就是默认状态」—— 手柄搁在桌上不动时，这个常驻进程
        # 不该一直占着一个核空转。一旦有任何读数立刻回到 8 ms，手感不变。
        _busy = bool(g.wButtons or lx or ly or rx or ry
                     or g.bLeftTrigger or g.bRightTrigger)
        if _busy:
            idle_since = 0.0
        elif not idle_since:
            idle_since = time.time()
        if idle_since and (time.time() - idle_since) > 1.0:
            time.sleep(0.03)
        else:
            time.sleep(period)

    return 7 if takeover_exit else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
