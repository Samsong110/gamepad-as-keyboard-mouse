"""一次性诊断：谁在跑 pad2kb、它是不是管理员、当前前台程序是不是高权限。

只读，不改任何东西。用来回答「为什么光标一进某个程序就卡住」：
UIPI 会静默丢掉普通权限进程发向管理员窗口的 SendInput，连光标都不挪。
"""
import ctypes
import os
import re
import subprocess
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi = ctypes.WinDLL("advapi32")

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


class TOKEN_ELEVATION(ctypes.Structure):
    _fields_ = [("TokenIsElevated", wintypes.DWORD)]


def elevated(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)      # QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        tok = wintypes.HANDLE()
        if not advapi.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
            return None
        try:
            te = TOKEN_ELEVATION()
            n = wintypes.DWORD()
            if not advapi.GetTokenInformation(
                    tok, 20, ctypes.byref(te), ctypes.sizeof(te), ctypes.byref(n)):
                return None
            return bool(te.TokenIsElevated)
        finally:
            kernel32.CloseHandle(tok)
    finally:
        kernel32.CloseHandle(h)


def exe_of(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def hwnd_pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def main():
    print("=" * 62)
    print("pad2kb 权限诊断")
    print("=" * 62)

    me = os.getpid()
    print("本诊断进程      : pid %d  管理员=%s" % (me, elevated(me)))

    # ---- 1. 找 pad2kb 实例（靠窗口标题，bat 里 title 设成了 pad2kb ...）----
    found = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        t = title(hwnd)
        if t and ("pad2kb" in t.lower() or "cursor" in t.lower()
                  or "手柄" in t or "光标特效" in t):
            pid = hwnd_pid(hwnd)
            found.append((pid, t))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)

    print("\n-- 找了标题里带 pad2kb / cursor / 手柄 的窗口 --")
    if not found:
        print("  （一个都没有：pad2kb 可能没在跑，或跑在别的会话）")
    for pid, t in found:
        print("  pid %-6d 管理员=%-5s %-28s %s"
              % (pid, elevated(pid), exe_of(pid) or "?", t))

    # ---- 2. 扫所有 python 进程，看谁像 pad2kb ----
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True)
    txt = out.stdout.decode("gbk", "replace")
    print("\n-- 所有 python 进程 --")
    rows = []
    for line in txt.splitlines():
        m = re.match(r'"([^"]+)","(\d+)"', line)
        if not m:
            continue
        name, pid = m.group(1), int(m.group(2))
        if not re.search(r"python", name, re.I):
            continue
        rows.append((pid, name))
    for pid, name in rows:
        print("  pid %-6d %-14s 管理员=%-5s %s"
              % (pid, name, elevated(pid), exe_of(pid) or "?"))

    # ---- 3. 当前前台 ----
    hwnd = user32.GetForegroundWindow()
    pid = hwnd_pid(hwnd)
    print("\n-- 当前前台窗口 --")
    print("  标题: %s" % title(hwnd))
    print("  进程: pid %d %s  管理员=%s"
          % (pid, exe_of(pid) or "?", elevated(pid)))

    # ---- 4. 直播相关进程的权限 ----
    print("\n-- 直播相关进程 --")
    for name, pid in [(m.group(1), int(m.group(2)))
                      for m in (re.match(r'"([^"]+)","(\d+)"', l) for l in txt.splitlines())
                      if m and re.search(r"finderlive|gameviewer\.exe|weixin\.exe", m.group(1), re.I)]:
        print("  pid %-6d %-22s 管理员=%s" % (pid, name, elevated(pid)))

    print("\n判读：")
    print("  pad2kb 管理员=False + 目标程序管理员=True  -> 就是 UIPI，必须提权重开")


if __name__ == "__main__":
    main()
    if len(sys.argv) > 1 and sys.argv[1] == "--pause":
        input("\n按回车关闭...")
