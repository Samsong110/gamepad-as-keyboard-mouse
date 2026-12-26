"""直播用光标特效层 —— 给光标套一圈发光环 + 拖尾 + 点击波纹。

为什么需要：手柄当鼠标用的时候，直播画面里观众根本看不出「人在动鼠标」。
右摇杆一推，光标是瞬移的，没有鼠标那种「手在动」的连续感；
而且小窗口里的箭头本来就很细，录屏压缩之后几乎看不见。

所以做一层叠在光标上的视觉效果：一圈持续的发光环（观众随时能定位），
快速移动时拖一条尾（看出操作方向），点左/右键炸一圈波纹（看出点了哪儿）。

三条硬约束和 voice_ui 一样，一条都不能破：

1. **绝不抢焦点。** 抢了焦点，pad2kb 注入前的「焦点没变」校验就失效。
   → CreateWindowEx 时直接带 WS_EX_NOACTIVATE，显示用 SW_SHOWNOACTIVATE。
2. **绝不挡鼠标。** WS_EX_TRANSPARENT，点击穿透；WS_EX_TOOLWINDOW 不进 Alt+Tab。
3. **绝不拖慢主循环。** 跑在独立进程里，pad2kb 崩了它也不受影响，反之亦然。

渲染为什么用 Pillow + UpdateLayeredWindow，而不是纯 GDI：
GDI 的 Ellipse 没有抗锯齿，圆环在直播压缩下会变成锯齿方块。
Pillow 先 3 倍超采样再缩回去，边缘是干净的。代价是每帧一次位图合成 ——
所以静态部分（发光环本体）只在换色时算一次并缓存，每帧只画拖尾和波纹。

窗口是 300×300 的小窗跟着光标跑，不是全屏窗口。
全屏分层窗口每帧要合成一整屏，4K 下直接卡死；小窗移动几乎不要钱。
"""

import argparse
import ctypes
import json
import math
import os
import sys
import threading
import time
from collections import deque
from ctypes import wintypes as wt

try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:
    sys.exit("需要 Pillow。装法："
             r"%LOCALAPPDATA%\Programs\Python\Python310\python.exe -m pip install pillow")

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------- 常量 ----------------
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_LAYERED = 0x00080000

SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0

WM_DESTROY = 0x0002
PM_REMOVE = 0x0001

SS = 3                 # 超采样倍数：3 倍缩回去边缘最干净
SIZE_BASE = 300        # 1x 下的窗口边长
LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
BILINEAR = getattr(Image, "Resampling", Image).BILINEAR

# 主题：accent 主色（拖尾/光环）、accent2 右键波纹、ring 圆环线
THEMES = {
    "neon":    dict(accent=(56, 245, 255),  accent2=(255, 79, 216),  ring=(190, 252, 255)),
    "ice":     dict(accent=(140, 215, 255), accent2=(255, 255, 255), ring=(226, 244, 255)),
    "gold":    dict(accent=(255, 196, 88),  accent2=(255, 110, 40),  ring=(255, 231, 180)),
    "blood":   dict(accent=(255, 60, 70),   accent2=(255, 160, 60),  ring=(255, 190, 190)),
    "rainbow": dict(accent=(56, 245, 255),  accent2=(255, 79, 216),  ring=(235, 250, 255)),
}

LRESULT = ctypes.c_ssize_t


class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT),
                ("wParam", wt.WPARAM), ("lParam", wt.LPARAM),
                ("time", wt.DWORD), ("pt", POINT),
                ("lPrivate", wt.DWORD)]


# ---- 函数签名必须显式声明 ----
# 不声明时 ctypes 按 32 位 int 传参，64 位下 HWND/HDC/HBITMAP 这类句柄会被截断，
# 报出来是 OverflowError 或者干脆无声失败（窗口建不出来但不报错）。
def _sig(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


_sig(user32.GetCursorPos, wt.BOOL, ctypes.POINTER(POINT))
_sig(user32.GetDC, wt.HDC, wt.HWND)
_sig(user32.ReleaseDC, ctypes.c_int, wt.HWND, wt.HDC)
_sig(user32.RegisterClassW, wt.ATOM, ctypes.POINTER(WNDCLASSW))
_sig(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
_sig(user32.DestroyWindow, wt.BOOL, wt.HWND)
_sig(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.UpdateLayeredWindow, wt.BOOL, wt.HWND, wt.HDC, ctypes.POINTER(POINT),
     ctypes.POINTER(SIZE), wt.HDC, ctypes.POINTER(POINT), wt.DWORD,
     ctypes.POINTER(BLENDFUNCTION), wt.DWORD)
_sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
# 不声明签名的话，64 位下指针参数会被当成 int 截断，调用直接失败（甚至崩）
_sig(user32.SystemParametersInfoW, wt.BOOL, wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT)
_sig(user32.PeekMessageW, wt.BOOL, ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
_sig(user32.TranslateMessage, wt.BOOL, ctypes.POINTER(MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(MSG))
_sig(gdi32.CreateCompatibleDC, wt.HDC, wt.HDC)
_sig(gdi32.CreateDIBSection, wt.HBITMAP, wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
     ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD)
_sig(gdi32.SelectObject, wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
_sig(gdi32.DeleteObject, wt.BOOL, wt.HGDIOBJ)


def _enable_dpi_awareness():
    """不声明 DPI 感知的话，GetCursorPos 给的是被系统缩放的逻辑坐标，
    光标一动特效层就跟真光标错位（本机 125%，错位肉眼可见）。"""
    try:
        # -4 = PER_MONITOR_AWARE_V2，Win10 1703+
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def _system_scale():
    try:
        dpi = user32.GetDpiForSystem()
        if dpi:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _hsv(h, s, v):
    """h: 0..1 → RGB。只给 rainbow 主题用。"""
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


class Renderer:
    """纯画图，不碰窗口。给定光标位置/拖尾/波纹，产出一张 RGBA 帧。"""

    def __init__(self, cfg, dpi_scale):
        self.cfg = cfg
        self.scale = max(0.5, min(3.6, float(cfg.get("scale", 1.0)) * dpi_scale))
        # 画布边长的上限。图形靠 scale 放大，但画布不能跟着无限涨 ——
        # 900×900 一帧要 14 ms，60 fps 直接崩。560 能装下直径 120 px 的环 + 光晕。
        cap = int(cfg.get("size_limit", 560))
        self.size = int(min(SIZE_BASE * self.scale, max(240, cap)))
        self.c = self.size // 2
        self.theme = str(cfg.get("theme", "neon")).lower()
        if self.theme not in THEMES:
            self.theme = "neon"
        self.glow = max(0.3, min(2.5, float(cfg.get("glow", 1.0))))
        self.trail_on = bool(cfg.get("trail", True))
        self.trail_ms = int(cfg.get("trail_ms", 240))
        self.ripple_on = bool(cfg.get("ripple", True))
        self.ripple_ms = int(cfg.get("ripple_ms", 460))
        self.ring_on = bool(cfg.get("ring", True))
        self.spin = bool(cfg.get("spin", True))
        # 准心：在热点位置画四根短线，标出「真正点到哪儿」。
        # 环一大，中间是空的，看着找不到中心 —— 这是用户的原话。
        self.center_on = bool(cfg.get("center", True))
        self.center_len = max(0.6, min(2.0, float(cfg.get("center_len", 1.0))))
        # 极简模式：只留主环 + 准心，去掉外圈淡环和四个斜刻度。
        # 那两样是给"没有准心"的版本做定位用的；有了准心就是纯噪音，
        # 而且小尺寸下挤在一起像一团乱线。
        self.minimal = bool(cfg.get("minimal", True))
        # 光标的「热点」在箭头尖上，视觉重心却在箭头身上（右下）。
        # 早先为了让环"圈住箭头"，把环心往右下挪了 3~5 px；环一大，这个偏移就成了
        # 「环心和箭头对不上」的主要来源，用户直接说找不到中心。
        # 现在环心有准心标着热点，偏移就该是 0 —— 环、准心、热点三者同心，才不会有歧义。
        off = cfg.get("offset") or [0, 0]
        self.ox = float(off[0]) * self.scale
        self.oy = float(off[1]) * self.scale

        self._static_cache = {}
        self._cache_lock = threading.Lock()

    # ---------- 颜色 ----------
    def colors(self, t):
        if self.theme == "rainbow":
            h = (t * 0.09) % 1.0
            return dict(accent=_hsv(h, 0.75, 1.0),
                        accent2=_hsv(h + 0.42, 0.85, 1.0),
                        ring=_hsv(h, 0.18, 1.0))
        return THEMES[self.theme]

    def _cache_key(self, col):
        if self.theme != "rainbow":
            return self.theme
        # 彩虹主题按色相量化 24 档缓存静态层，否则每帧都要重新高斯模糊
        r, g, b = col["accent"]
        return ("rb", int((t_hue(r, g, b) * 24)) % 24)

    # ---------- 静态层（发光环本体，缓存） ----------
    def static_frame(self, col):
        key = self._cache_key(col)
        with self._cache_lock:
            hit = self._static_cache.get(key)
        if hit is not None:
            return hit
        img = self._build_static(col)
        with self._cache_lock:
            self._static_cache[key] = img
        return img

    def _build_static(self, col):
        s = self.scale
        S = self.size * SS
        c = S // 2
        cX = c + self.ox * SS
        cY = c + self.oy * SS
        acc = col["accent"]
        ring = col["ring"]
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

        # 0. 极淡的暗底 —— 只为了让"环内"比环外稍暗一点，形成聚焦感。
        # 一度想用它给白箭头垫底，想多了：Windows 光标自带黑色描边，
        # 白底上也看得见；垫厚了反而在浅色界面上糊出一块脏灰。
        # 极简模式干脆不要：环内要保持透光，别像贴了层磨砂膜。
        if not self.minimal:
            plate = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            Rp = 15 * s * SS
            ImageDraw.Draw(plate).ellipse([cX - Rp, cY - Rp, cX + Rp, cY + Rp],
                                          fill=(6, 10, 14, 26))
            plate = plate.filter(ImageFilter.GaussianBlur(4 * s * SS))
            img = Image.alpha_composite(img, plate)

        # 1. 贴着环的霓虹辉光（画在环的路径上，不是实心圆盘）
        # 实心圆盘那种做法在浅色背景上会糊成一块脏青色，而且盖住箭头；
        # 只让"环"发光，中间留空，才既有存在感又不挡内容。
        # 模糊半径也别给大：9 会让光往里渗 16 px，环内糊成磨砂玻璃。
        bloom = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        Rb = 19 * s * SS
        ImageDraw.Draw(bloom).ellipse([cX - Rb, cY - Rb, cX + Rb, cY + Rb],
                                      outline=acc + (int(118 * self.glow),),
                                      width=max(2, int(6 * SS)))
        bloom = bloom.filter(ImageFilter.GaussianBlur(7 * s * SS))
        img = Image.alpha_composite(img, bloom)

        # 2. 更外圈的散光，扩大可扫范围
        soft = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        Rs = 19 * s * SS
        ImageDraw.Draw(soft).ellipse([cX - Rs, cY - Rs, cX + Rs, cY + Rs],
                                     outline=acc + (int(42 * self.glow),),
                                     width=max(2, int(3 * SS)))
        soft = soft.filter(ImageFilter.GaussianBlur(13 * s * SS))
        img = Image.alpha_composite(img, soft)

        d = ImageDraw.Draw(img)
        if self.ring_on:
            # 3. 主圆环：先画一道深色描边，再压一道亮色细线。
            # 这是"双描边"老办法 —— 亮青在白色界面上跟没画一样，
            # 底下垫一条深色，深浅背景就都能读出这个环。
            R3 = 19 * s * SS
            box = [cX - R3, cY - R3, cX + R3, cY + R3]
            d.ellipse(box, outline=(6, 10, 14, 165), width=max(2, int(3.4 * SS)))
            d.ellipse(box, outline=ring + (245,), width=max(1, int(1.9 * SS)))
            if not self.minimal:
                # 4. 外圈淡环（给一点层次，太亮会盖住内容）
                R4 = 27 * s * SS
                d.ellipse([cX - R4, cY - R4, cX + R4, cY + R4],
                          outline=ring + (58,), width=max(1, int(1.0 * SS)))
                # 5. 四个方位短刻度（直播压缩后圆环容易糊，刻度帮助定位）
                for k in range(4):
                    ang = k * 1.5707963 + 0.7853982
                    x1 = cX + math.cos(ang) * 22 * s * SS
                    y1 = cY + math.sin(ang) * 22 * s * SS
                    x2 = cX + math.cos(ang) * 28 * s * SS
                    y2 = cY + math.sin(ang) * 28 * s * SS
                    d.line([x1, y1, x2, y2], fill=acc + (170,),
                           width=max(1, int(1.7 * SS)))

        # 6. 中心准心 —— 标出真正的点击点（Windows 的光标热点在箭头尖上）。
        # 环放大后环心是空的，光看环没法判断"到底点在哪"，四根短线指过去。
        # 中心留空、只画外段：直接画到热点上会把箭头尖盖住，反而更难看；
        # 线也不要长，长了就成十字靶，压在箭身上显脏。
        if self.center_on:
            r1 = 4.4 * s * SS * self.center_len
            r2 = 11.5 * s * SS * self.center_len
            w0 = max(2, int(2.8 * SS))
            w1 = max(1, int(1.8 * SS))
            for ang in (0.0, 1.5707963, 3.1415926, 4.712389):
                ca = math.cos(ang)
                sa = math.sin(ang)
                p1x, p1y = c + ca * r1, c + sa * r1
                p2x, p2y = c + ca * r2, c + sa * r2
                # 用 accent 而不是 ring：ring 是接近白的，压在白色界面上等于没画。
                # 深色打底 + 高饱和青，深浅背景都读得出来。
                d.line([p1x, p1y, p2x, p2y], fill=(6, 10, 14, 200), width=w0)
                d.line([p1x, p1y, p2x, p2y], fill=acc + (250,), width=w1)

        return img.resize((self.size, self.size), LANCZOS)

    # ---------- 每帧 ----------
    def frame(self, now, cursor, trail, ripples, speed):
        """cursor: (x, y) 绝对坐标；trail: deque[(x, y, t)]；返回 PIL RGBA 图。

        动态层按 1 倍画、画完 BoxBlur(1) 当抗锯齿。
        为什么不按 3 倍超采样：1125→375 的缩放要 9.8 ms，一帧预算才 16.7 ms，
        光缩放就吃掉大半；而 1 倍绘制只要 0.09 ms，BoxBlur(1) 1.6 ms，合计 2.4 ms。
        三层（绘制+模糊+合成）差 5 倍，画质肉眼几乎没差别 —— 圆环本体是缓存里的
        3 倍超采样图，糊的只有拖尾和波纹这两样本来就该柔的东西。
        """
        col = self.colors(now)
        img = self.static_frame(col)
        size = self.size
        c = size // 2
        cX = c + self.ox
        cY = c + self.oy
        cx, cy = cursor
        s = self.scale

        dyn = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(dyn)
        acc = col["accent"]
        acc2 = col["accent2"]

        # 拖尾：越老越细越淡。坐标是绝对坐标，减掉当前光标 = 相对位置，
        # 窗口跟着光标走，于是拖尾看起来就"粘在身后"。
        # 用相邻点连线段而不是一个个点：右摇杆是 125 Hz 小步推进，
        # 只画点会变成一串珠子；连成线才像拖尾。
        if self.trail_on and len(trail) > 1:
            pts = []
            for (tx, ty, ts) in trail:
                age = (now - ts) * 1000.0 / self.trail_ms
                if 0 <= age < 1.0:
                    pts.append((cX + (tx - cx), cY + (ty - cy), 1.0 - age))
            for i in range(len(pts) - 1):
                x1, y1, k1 = pts[i]
                x2, y2, k2 = pts[i + 1]
                k = (k1 + k2) * 0.5
                a = int(160 * k * k)
                if a <= 3:
                    continue
                # 别太粗：0.4 秒拖尾按 12px 画出来是一坨，6px 上下才有"尾迹"感
                w = max(1, int((1.6 + 5.5 * k) * s))
                d.line([x1, y1, x2, y2], fill=acc + (a,), width=w)
            if pts:      # 尾端补个圆头，否则末端是齐口
                x, y, k = pts[0]
                r = (1.2 + 3.4 * k) * s
                d.ellipse([x - r, y - r, x + r, y + r], fill=acc + (int(160 * k * k),))

        # 速度越快，环心越亮（推摇杆冲刺时一眼看出"在甩"）
        if speed > 240:
            boost = min(1.0, (speed - 240) / 900.0)
            r = 23 * s
            d.ellipse([cX - r, cY - r, cX + r, cY + r],
                      fill=acc + (int(45 * boost),))

        # 旋转扫光：两段对向弧沿主环转圈，让环"活着"而不是一张贴图
        if self.spin and self.ring_on:
            R5 = 19 * s
            box = [cX - R5, cY - R5, cX + R5, cY + R5]
            base = (now * 132.0) % 360.0
            w = max(1, int(2.2 * s))
            d.arc(box, base, base + 72, fill=acc2 + (240,), width=w)
            d.arc(box, base + 180, base + 252, fill=acc2 + (240,), width=w)

        # 点击波纹
        if self.ripple_on:
            for (t0, is_right) in ripples:
                e = (now - t0) * 1000.0 / self.ripple_ms
                if e < 0 or e >= 1.0:
                    continue
                cc = acc2 if is_right else acc
                r = (13 + 82 * e) * s
                a = int(240 * (1.0 - e) ** 1.5)
                w = max(1, int(3.0 - 1.6 * e))
                d.ellipse([cX - r, cY - r, cX + r, cY + r], outline=cc + (a,), width=w)
                if e < 0.18:      # 起手一下闪光，只提亮不铺满（铺满会糊住箭头）
                    a2 = int(160 * (1 - e / 0.18))
                    r2 = (11 + 10 * e) * s
                    d.ellipse([cX - r2, cY - r2, cX + r2, cY + r2],
                              outline=cc + (a2,), width=max(1, int(2.6 * s)))

        dyn = dyn.filter(ImageFilter.BoxBlur(1))     # 抗锯齿，比高斯快 2.6 倍
        return Image.alpha_composite(img, dyn)


def t_hue(r, g, b):
    import colorsys
    return colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)[0]


class CursorFx:
    def __init__(self, cfg, verbose=False):
        self.cfg = cfg
        self.verbose = verbose
        self._stop = False
        self._hwnd = None
        self._thread = None
        self._dpi_scale = 1.0

    # ---------- 对外 ----------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="cursor_fx", daemon=True)
        self._thread.start()
        t0 = time.time()
        while self._hwnd is None and time.time() - t0 < 3.0:
            if not self._thread.is_alive():
                break
            time.sleep(0.02)
        return self._hwnd is not None

    def close(self):
        self._stop = True

    # ---------- 内部 ----------
    def _run(self):
        _enable_dpi_awareness()
        self._dpi_scale = _system_scale()
        rend = Renderer(self.cfg, self._dpi_scale)
        size = rend.size
        fps = max(15, min(120, int(self.cfg.get("fps", 60))))
        period = 1.0 / fps

        hinst = kernel32.GetModuleHandleW(None)
        cls = "pad2kb_cursor_fx_v1"
        wc = WNDCLASSW()
        wc.style = 0
        # 直接挂 DefWindowProc：不需要 Python 回调，少一个崩溃点，也不用留引用
        wc.lpfnWndProc = ctypes.cast(user32.DefWindowProcW, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = cls
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:      # 1410 = 已注册
                if self.verbose:
                    print("CURSOR_FX 注册窗口类失败 err=%d" % err, flush=True)
                return

        ex = (WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
              | WS_EX_NOACTIVATE | WS_EX_LAYERED)
        hwnd = user32.CreateWindowExW(ex, cls, "pad2kb cursor fx", WS_POPUP,
                                      0, 0, size, size, None, None, hinst, None)
        if not hwnd:
            if self.verbose:
                print("CURSOR_FX 创建窗口失败 err=%d" % ctypes.get_last_error(), flush=True)
            return

        # 32 位 DIB（BGRA，逐像素 alpha），UpdateLayeredWindow 直接从这块内存读
        hdc_screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(hdc_screen)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = size
        bmi.bmiHeader.biHeight = -size      # 负 = 自上而下，跟 PIL 的行序一致
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), DIB_RGB_COLORS,
                                      ctypes.byref(bits), None, 0)
        if not hbmp:
            if self.verbose:
                print("CURSOR_FX 建 DIB 失败 err=%d" % ctypes.get_last_error(), flush=True)
            user32.ReleaseDC(None, hdc_screen)
            return
        gdi32.SelectObject(mem, hbmp)

        bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        # 任务栏避让：光标压到任务栏上时把整体调淡。
        # 曾经写死 78（约 30% 亮度），本意是别糊住任务栏图标；但环缩小到 57 px 以后
        # 根本盖不住几个图标，反而让用户"一进任务栏光标就不见了"，以为程序卡死。
        # 现在默认不淡（1.0），需要的话在 config 里写 taskbar_alpha（0~1）。
        try:
            taskbar_alpha = float(rend.cfg.get("taskbar_alpha", 1.0))
        except Exception:
            taskbar_alpha = 1.0
        taskbar_alpha = max(0.15, min(1.0, taskbar_alpha))
        tray_top = 1 << 30
        try:
            _wr = wt.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_wr), 0):
                tray_top = _wr.bottom
        except Exception:
            pass
        _tray_check_at = 0.0
        pt_dst = POINT(0, 0)
        pt_src = POINT(0, 0)
        sz = SIZE(size, size)
        pt = POINT()
        self._hwnd = hwnd
        shown = False

        trail = deque(maxlen=40)
        ripples = []
        prev_pos = None
        prev_t = None
        speed = 0.0
        down = {}
        next_t = time.perf_counter()

        try:
            while not self._stop:
                now = time.perf_counter()
                if not user32.GetCursorPos(ctypes.byref(pt)):
                    time.sleep(period)
                    continue
                cx, cy = pt.x, pt.y

                if prev_pos is not None and prev_t is not None:
                    dt = max(1e-3, now - prev_t)
                    dist = ((cx - prev_pos[0]) ** 2 + (cy - prev_pos[1]) ** 2) ** 0.5
                    inst = dist / dt
                    speed = speed * 0.75 + inst * 0.25
                if prev_pos != (cx, cy):
                    trail.append((cx, cy, now))
                while trail and (now - trail[0][2]) * 1000 > rend.trail_ms:
                    trail.popleft()
                prev_pos = (cx, cy)
                prev_t = now

                # 点击检测：pad2kb 是 SendInput 注入真鼠标事件，这里能直接看到
                for vk, right in ((0x01, False), (0x02, True), (0x04, False)):
                    dn = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                    if dn and not down.get(vk, False):
                        ripples.append((now, right))
                    down[vk] = dn
                ripples = [r for r in ripples
                           if (now - r[0]) * 1000 < rend.ripple_ms]

                frame = rend.frame(now, (cx, cy), trail, ripples, speed)
                ctypes.memmove(bits, frame.tobytes("raw", "BGRA"), size * size * 4)

                pt_dst.x = cx - rend.c
                pt_dst.y = cy - rend.c
                # 每 2 秒刷新一次任务栏高度（任务栏可以改大小/自动隐藏）
                if now - _tray_check_at > 2.0:
                    _tray_check_at = now
                    try:
                        _wr = wt.RECT()
                        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_wr), 0):
                            tray_top = _wr.bottom
                    except Exception:
                        pass
                bf.SourceConstantAlpha = (int(255 * taskbar_alpha)
                                          if cy >= tray_top - 6 else 255)
                user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(pt_dst),
                                           ctypes.byref(sz), mem, ctypes.byref(pt_src),
                                           0, ctypes.byref(bf), ULW_ALPHA)
                if not shown:
                    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                    shown = True
                    if self.verbose:
                        print("CURSOR_FX 已启动：主题 %s，%d×%d，%d fps"
                              % (rend.theme, size, size, fps), flush=True)

                # 抽干消息队列，否则窗口会被系统判成"无响应"而变灰
                msg = MSG()
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                    if msg.message == WM_DESTROY:
                        self._stop = True

                next_t += period
                rest = next_t - time.perf_counter()
                if rest > 0.001:
                    time.sleep(rest)
                else:
                    next_t = time.perf_counter()   # 掉帧了就重排，不追帧
        finally:
            try:
                gdi32.DeleteObject(hbmp)
                user32.ReleaseDC(None, hdc_screen)
                if hwnd:
                    user32.DestroyWindow(hwnd)
            except Exception:
                pass
            self._hwnd = None


# ---------------- 离线预览（调主题用） ----------------
def dump_preview(out_dir, cfg):
    """不建窗口，直接把几帧画成 PNG。调色的时候比开直播快得多。"""
    os.makedirs(out_dir, exist_ok=True)
    rend = Renderer(cfg, 1.0)
    base = time.time()
    scale = rend.scale
    # 造一条斜向拖尾 + 一个 0.12s 前的左键波纹 + 一个 0.05s 前的右键波纹
    trail = deque(maxlen=40)
    cx, cy = 400, 300
    for i in range(14):
        trail.append((cx - (14 - i) * 9 * scale, cy - (14 - i) * 6 * scale,
                      base - (14 - i) * 0.016))
    ripples = [(base - 0.12, False), (base - 0.05, True)]
    img = rend.frame(base, (cx, cy), trail, ripples, 600)

    # 贴一张深色底当直播画面参考
    pad = 70
    canvas = Image.new("RGBA", (img.width + pad * 2, img.height + pad * 2),
                       (26, 27, 30, 255))
    canvas.alpha_composite(img, (pad, pad))

    # 画一个示意用的光标箭头（热点在窗口中心），用来判断环有没有圈住箭头
    cx2 = pad + img.width // 2
    cy2 = pad + img.height // 2
    ad = ImageDraw.Draw(canvas)
    ad.polygon([(cx2, cy2), (cx2, cy2 + 19), (cx2 + 5, cy2 + 14),
                (cx2 + 8, cy2 + 21), (cx2 + 11, cy2 + 20),
                (cx2 + 8, cy2 + 13), (cx2 + 14, cy2 + 13)],
               fill=(255, 255, 255, 235), outline=(20, 20, 22, 200))

    p = os.path.join(out_dir, "预览_%s.png" % rend.theme)
    canvas.convert("RGB").save(p)
    return p


def load_cfg():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "config.json")
    cfg = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        pass
    fx = dict(cfg.get("cursor_fx") or {})
    fx.setdefault("enabled", True)
    return fx


def main():
    ap = argparse.ArgumentParser(description="直播光标特效层")
    ap.add_argument("--theme", help="neon / ice / gold / blood / rainbow")
    ap.add_argument("--dump", metavar="DIR", help="只导出预览图，不开窗口")
    ap.add_argument("--scale", type=float, help="整体大小倍率，默认 1.0")
    ap.add_argument("--dpi", action="store_true", help="打印检测到的缩放比")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    cfg = load_cfg()
    if a.theme:
        cfg["theme"] = a.theme
    if a.scale:
        cfg["scale"] = a.scale

    if a.dpi:
        _enable_dpi_awareness()
        print("系统缩放 %.2fx → 特效层按 %.2f 倍绘制" % (_system_scale(), _system_scale()))
        if not (a.dump or a.theme):
            return

    if a.dump:
        for th in (a.theme,) if a.theme else ("neon", "ice", "gold", "blood", "rainbow"):
            c = dict(cfg)
            c["theme"] = th
            print(dump_preview(a.dump, c))
        return

    if not cfg.get("enabled", True):
        print("config.json 里 cursor_fx.enabled = false，不启动")
        return

    # 单实例守卫：叠两个特效层会变成"双环 + 双倍亮度"，
    # 而且双层逐像素透明窗口很吃 CPU。启动脚本每次都会拉一份，很容易叠。
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    _mutex = k32.CreateMutexW(None, False, "cursor_fx_single_instance")
    if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
        print("光标特效已经在跑了，不重复启动（避免双环叠在一起）")
        return

    fx = CursorFx(cfg, verbose=True)
    if not fx.start():
        print("特效层启动失败（不影响 pad2kb 本身）")
        sys.exit(1)
    print("光标特效运行中，Ctrl+C 停止")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        fx.close()
        time.sleep(0.3)
        print("已停止")


if __name__ == "__main__":
    main()
