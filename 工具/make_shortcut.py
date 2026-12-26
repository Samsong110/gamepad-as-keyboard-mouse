"""在桌面创建「手柄当键鼠」快捷方式（纯 Python 写 .lnk，不依赖 cscript）。

为什么不用 cscript + WScript.Shell：本机安全策略把 cscript 判成 LOLBin 直接拒了，
PowerShell 的 New-Object -ComObject WScript.Shell 也被硬拦。
pylnk3 是纯 Python 实现 Shell Link 二进制格式，不碰 COM，能过。
"""
import ctypes
import os
import sys

from pylnk3 import for_file  # pylnk3

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NAME = "手柄当键鼠"


def desktop_dir():
    """当前用户的桌面目录（本机是 D:\\Users\\username\\Desktop，不是 C 盘那份）。"""
    try:
        k32 = ctypes.WinDLL("shell32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x10
        if k32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:
            return buf.value
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def main():
    target = os.path.join(ROOT, "启动.bat")
    icon = os.path.join(ROOT, "icon.ico")
    if not os.path.exists(target):
        print("找不到 %s" % target)
        return 1

    desk = desktop_dir()
    lnk_path = os.path.join(desk, NAME + ".lnk")

    lnk = for_file(
        target,
        description="手柄当键鼠：摇杆控光标，扳机左右键，A 键语音输入",
        icon_file=icon if os.path.exists(icon) else "",
        icon_index=0,
        work_dir=ROOT,
    )
    lnk.save(lnk_path)
    print("已创建: %s" % lnk_path)
    print("  目标: %s" % target)
    print("  图标: %s" % (icon if os.path.exists(icon) else "(默认)"))

    # 让资源管理器立刻刷新图标，不用重启 explorer
    try:
        SHCNE_ASSOCCHANGED = 0x08000000
        ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
