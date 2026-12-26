"""紧急松开：把所有可能卡住的键和鼠标按键都抬起来。

什么时候用：pad2kb 被强制结束（直接关黑窗口、任务管理器结束进程）后，
如果发现鼠标一直处于按下状态、或者按什么键都像在按 Alt，双击「紧急释放.bat」。

无差别发 keyup 是安全的：对一个本来就没按下的键发抬起，系统不会做任何事。
"""
import ctypes
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEUP = 0x0040
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001

EXT_KEYS = {0xA3, 0xA5, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
            0x2D, 0x2E, 0x5B, 0x5C}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class U(ctypes.Union):
    # 必须同时包含两种，否则 64 位下 sizeof(INPUT) 只有 32，SendInput 会拒绝
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", U)]


def _send(inp):
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def keyup(vk):
    inp = INPUT(type=INPUT_KEYBOARD)
    flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXT_KEYS else 0)
    inp.ki = KEYBDINPUT(vk, 0, flags, 0, None)
    return _send(inp)


def mouseup(flag):
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(0, 0, 0, flag, 0, None)
    return _send(inp)


KEYS = [
    0xA4, 0xA5, 0x12,        # 左 Alt / 右 Alt / Alt
    0xA2, 0xA3, 0x11,        # 左 Ctrl / 右 Ctrl / Ctrl
    0xA0, 0xA1, 0x10,        # 左 Shift / 右 Shift / Shift
    0x5B, 0x5C,              # Win / 右 Win
    0x20, 0x0D, 0x1B, 0x09, 0x08,
    0x25, 0x26, 0x27, 0x28,
    0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E,
]

ok = 0
for vk in KEYS:
    ok += 1 if keyup(vk) else 0
for flag in (MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_MIDDLEUP):
    ok += 1 if mouseup(flag) else 0

print("=" * 46)
print(" 已发送 %d 个抬起事件" % ok)
print(" 鼠标和键盘现在应该恢复正常了")
print("=" * 46)
