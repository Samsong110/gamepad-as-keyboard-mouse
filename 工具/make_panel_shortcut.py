# -*- coding: utf-8 -*-
"""在桌面创建「浏览器切换」快捷方式（纯 Python 写 .lnk，不依赖 cscript）。
目标是 browser_panel.bat（打开选窗口小方框）。用法：python make_panel_shortcut.py
"""
import ctypes
import os
import sys

from pylnk3 import for_file  # pylnk3

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)  # 项目根目录（browser_panel.bat 在这里，不在工具/里）
NAME = "浏览器切换"


def desktop_dir():
    try:
        k32 = ctypes.WinDLL("shell32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(260)
        if k32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:
            return buf.value
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def main():
    target = os.path.join(ROOT, "browser_panel.bat")
    icon = os.path.join(ROOT, "icon.ico")
    if not os.path.exists(target):
        print("找不到 %s" % target)
        return 1
    desk = desktop_dir()
    lnk_path = os.path.join(desk, NAME + ".lnk")
    lnk = for_file(
        target,
        description="浏览器切换：选好窗口，左摇杆左右推就能在里面切",
        icon_file=icon if os.path.exists(icon) else "",
        icon_index=0,
        work_dir=ROOT,
    )
    lnk.save(lnk_path)
    print("已创建: %s" % lnk_path)
    print("  目标: %s" % target)
    try:
        SHCNE_ASSOCCHANGED = 0x08000000
        ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
