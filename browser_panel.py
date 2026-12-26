# -*- coding: utf-8 -*-
"""浏览器切换选窗口小方框（简单版）。

用法：双击桌面「浏览器切换」打开。直接把浏览器窗口（按住标题栏）拖到
这个大框里，松手就加进来了；想去掉就双击它。改动自动保存到
browser_windows.json，pad2kb.py 的左摇杆就按这里面的窗口轮切。
选完最小化就行。
"""
import ctypes
import json
import os
import sys
import tkinter as tk
from ctypes import wintypes
from tkinter import messagebox, ttk

if sys.stdout is None:
    class _NullStream:
        def write(self, s):
            return len(s) if s else 0

        def flush(self):
            pass

        def isatty(self):
            return False

    sys.stdout = _NullStream()
    sys.stderr = _NullStream()

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE_PATH = os.path.join(HERE, "browser_windows.json")
VK_LBUTTON = 0x01
GA_ROOT = 2

user32 = ctypes.windll.user32
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
k32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD)]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]


def exe_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = k32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        k32.CloseHandle(h)


def title_of(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n == 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def fmt(w):
    return w["title"]


class Panel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("浏览器切换")
        self.geometry("460x380")
        try:
            icon = os.path.join(HERE, "icon.ico")
            if os.path.exists(icon):
                self.iconbitmap(icon)
        except Exception:
            pass
        self.attributes("-topmost", True)
        self.selected = []
        # 拖拽跟踪
        self._btn_down = False
        self._drag_source = None
        self._drag_start = (0, 0)
        self._dragging = False
        self._build()
        self.load_saved()
        self._redraw()
        self.after(50, self._poll_drag)

    def _build(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="把浏览器窗口拖到下面的框里，松手就加进来了。",
                  wraplength=420).pack(anchor="w")
        ttk.Label(top, text="不要的双击它就能去掉。选完最小化就行。",
                  wraplength=420).pack(anchor="w")

        mid = ttk.Frame(self, padding=(10, 0, 10, 0))
        mid.pack(fill="both", expand=True)
        self.lb = tk.Listbox(mid, selectmode="browse", font=("Microsoft YaHei", 11))
        self.lb.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.lb.yview)
        sb.pack(side="right", fill="y")
        self.lb.config(yscrollcommand=sb.set)
        self.lb.bind("<Double-Button-1>", self._dbl_remove)

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, text="")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Button(bottom, text="清空", command=self.clear_selected).pack(side="right")
        ttk.Button(bottom, text="最小化", command=self.iconify).pack(side="right", padx=5)

    def load_saved(self):
        if not os.path.exists(SAVE_PATH):
            return
        try:
            data = json.load(open(SAVE_PATH, encoding="utf-8"))
            if isinstance(data, list):
                self.selected = [dict(d) for d in data
                                 if isinstance(d, dict) and "hwnd" in d]
        except Exception:
            self.selected = []

    def _save(self):
        try:
            with open(SAVE_PATH, "w", encoding="utf-8") as f:
                json.dump(self.selected, f, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return
        self._redraw()
        n = len(self.selected)
        self.status.config(
            text=("已选 %d 个窗口" % n) if n else "框里还是空的，拖个浏览器窗口进来")

    def _redraw(self):
        self.lb.delete(0, "end")
        for w in self.selected:
            self.lb.insert("end", fmt(w))
        n = len(self.selected)
        self.status.config(
            text=("已选 %d 个窗口" % n) if n else "框里还是空的，拖个浏览器窗口进来")

    def clear_selected(self):
        self.selected = []
        self._save()

    def _add_hwnd(self, hwnd):
        if not hwnd or not user32.IsWindow(hwnd):
            return
        if not user32.IsWindowVisible(hwnd):
            return
        title = title_of(hwnd)
        if not title:
            return
        if any(s["hwnd"] == int(hwnd) for s in self.selected):
            return
        self.selected.append({"hwnd": int(hwnd), "exe": exe_of(hwnd),
                              "title": title})
        self._save()

    def _dbl_remove(self, event):
        idx = self.lb.nearest(event.y)
        if 0 <= idx < len(self.selected):
            del self.selected[idx]
            self._save()

    def _panel_rect(self):
        try:
            x = self.winfo_rootx()
            y = self.winfo_rooty()
            return (x, y, x + self.winfo_width(), y + self.winfo_height())
        except Exception:
            return (0, 0, 0, 0)

    def _is_self_window(self, hwnd):
        """这个句柄是不是本小方框自己（或它的子窗口）。"""
        if not hwnd:
            return False
        try:
            root = user32.GetAncestor(hwnd, GA_ROOT)
        except Exception:
            root = hwnd
        try:
            return int(root) == int(self.winfo_id())
        except Exception:
            return False

    def _poll_drag(self):
        try:
            pt = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(pt)):
                raise RuntimeError("GetCursorPos failed")
            down = (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0
            x, y = pt.x, pt.y
            if down and not self._btn_down:
                # 刚按下：记下按住的是哪个窗口
                wpt = wintypes.POINT(x, y)
                hwnd = user32.WindowFromPoint(wpt)
                if hwnd:
                    hwnd = user32.GetAncestor(hwnd, GA_ROOT)
                if hwnd and not self._is_self_window(hwnd):
                    self._drag_source = int(hwnd)
                else:
                    self._drag_source = None
                self._drag_start = (x, y)
                self._dragging = False
            elif down and self._drag_source is not None:
                if (abs(x - self._drag_start[0]) > 5
                        or abs(y - self._drag_start[1]) > 5):
                    self._dragging = True
            elif not down and self._btn_down:
                # 刚松开：要是在框里松的、并且确实拖了个窗口，就加进来
                if self._dragging and self._drag_source is not None:
                    rx0, ry0, rx1, ry1 = self._panel_rect()
                    if rx0 <= x <= rx1 and ry0 <= y <= ry1:
                        self._add_hwnd(self._drag_source)
                self._drag_source = None
                self._dragging = False
            self._btn_down = down
        except Exception:
            pass
        self.after(50, self._poll_drag)


if __name__ == "__main__":
    try:
        Panel().mainloop()
    except Exception:
        import traceback
        try:
            with open(os.path.join(HERE, "browser_panel_error.log"),
                      "a", encoding="utf-8") as f:
                traceback.print_exc(file=f)
        except Exception:
            pass
        raise
