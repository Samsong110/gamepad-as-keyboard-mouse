"""autostart - 把手柄映射器装成「登录即静默启动」的计划任务

为什么要计划任务，而不是往「启动」文件夹扔快捷方式：

1. **必须提权。** 视频号直播伴侣（finderlive.exe）、网易UU远程（GameViewer.exe）
   都是管理员权限跑的。普通权限的 pad2kb 往它们发输入会被 UIPI 整条丢掉，
   连光标都不挪。计划任务带 RunLevel=HighestAvailable 就能在开机时**静默拿到
   管理员权限**，不用每次点 UAC。
2. **不能有窗口。** 计划任务直接起 `pythonw.exe`，没有控制台；
   如果经过 .bat 或 cmd /c，任务计划程序会新建一个控制台，按触发周期闪黑窗。

平时它就是个哑的常驻进程：没有窗、没有托盘、不碰键鼠，只在手柄真的发来输入时
才产生事件。

用法（都要管理员权限，脚本会自己检查）：
    python autostart.py install     装上并立刻启动一次
    python autostart.py uninstall   删掉
    python autostart.py status      看有没有装、上次几点跑、上次结果
    python autostart.py run         现在手动跑一次（不改安装状态）
"""

import os
import subprocess
import sys
import tempfile
import time

TASK_NAME = "pad2kb"
CREATE_NO_WINDOW = 0x08000000
HERE = os.path.dirname(os.path.abspath(__file__))
PYW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
TARGET = os.path.join(HERE, "pad2kb.py")
LOG_DIR = os.path.join(HERE, "日志")


def _log(msg):
    """同时打印和落盘 —— 安装窗口一关，用户就没法回头看了。"""
    print(msg, flush=True)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "autostart.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _run(args):
    """跑一个控制台命令，吞掉输出。CREATE_NO_WINDOW 必须有，否则会闪黑窗。"""
    try:
        p = subprocess.run(args, capture_output=True, creationflags=CREATE_NO_WINDOW)
    except FileNotFoundError:
        return -1, "找不到 %s" % args[0]
    except PermissionError as e:
        return -1, "被安全策略拦下（%s）" % e
    except OSError as e:
        return -1, "%s: %s" % (type(e).__name__, e)
    out = (p.stdout or b"") + (p.stderr or b"")
    try:
        text = out.decode("gbk", "replace")
    except Exception:
        text = out.decode("utf-8", "replace")
    return p.returncode, text.strip()


def _sid():
    """当前用户的 SID。用 SID 而不是「域\\用户名」：中文用户名在 XML 里
    偶尔会被 schtasks 读歪，SID 没有这个问题。"""
    rc, out = _run(["whoami", "/user", "/fo", "csv", "/nh"])
    if rc == 0 and out:
        for part in out.split(","):
            part = part.strip().strip('"')
            if part.upper().startswith("S-1-"):
                return part
    return "%s\\%s" % (os.environ.get("USERDOMAIN", "."),
                       os.environ.get("USERNAME", ""))


def _xml():
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>pad2kb</Author>
    <Description>Gamepad as keyboard/mouse. Silent resident process, no window, no tray. Starts at logon with admin rights so it can drive elevated windows (WeChat Channels live companion, UU Remote).</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>%(sid)s</UserId>
      <Delay>PT20S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>%(sid)s</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%(pyw)s</Command>
      <Arguments>&quot;%(target)s&quot;</Arguments>
      <WorkingDirectory>%(cwd)s</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
""" % {"sid": _sid(), "pyw": PYW, "target": TARGET, "cwd": HERE}


def install():
    if not os.path.exists(PYW):
        _log("ERROR 找不到 pythonw.exe：%s" % PYW)
        _log("      它应该和 python.exe 在同一个目录。没装 Python 3.10？")
        return 1
    if not os.path.exists(TARGET):
        _log("ERROR 找不到 pad2kb.py：%s" % TARGET)
        return 1

    _log("任务名 : %s" % TASK_NAME)
    _log("解释器 : %s  (无控制台)" % PYW)
    _log("脚本   : %s" % TARGET)
    _log("权限   : HighestAvailable（开机即管理员，不用点 UAC）")
    _log("触发   : 登录后 20 秒")

    fd, path = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        # schtasks /xml 要 UTF-16 带 BOM，声明了 UTF-16 却不带 BOM 会报「格式无效」
        with open(path, "w", encoding="utf-16") as f:
            f.write(_xml())
        rc, out = _run(["schtasks", "/create", "/tn", TASK_NAME, "/xml", path, "/f"])
    finally:
        try:
            os.remove(path)
        except Exception:
            pass

    if rc != 0:
        if rc < 0:
            _log("ERROR 调不动 schtasks：%s" % out)
            _log("      如果这是安全软件拦的，把 schtasks.exe 放行后再试。")
        elif "拒绝访问" in out or "Access is denied" in out:
            _log("ERROR 建立任务被拒绝 —— 需要管理员权限。")
            _log("      请右键 开机自启-安装.bat → 以管理员身份运行。")
        else:
            _log("ERROR 建立任务失败（rc=%d）：%s" % (rc, out))
        return 1

    _log("OK 任务已建立")
    rc, out = _run(["schtasks", "/run", "/tn", TASK_NAME])
    if rc == 0:
        _log("OK 已立刻启动一次（后台静默，没有窗口）")
        _log("   如果之前手动开着映射器，那份会被顶掉，它那个窗口 3 秒后自己关。")
    else:
        _log("提示 现在没能立刻启动（rc=%d）%s，下次登录会自动起。" % (rc, out))
    _log("完成。以后不用管它了；要停/要改，跑 开机自启-卸载.bat。")
    return 0


def uninstall():
    rc, out = _run(["schtasks", "/delete", "/tn", TASK_NAME, "/f"])
    if rc != 0:
        if "找不到" in out or "cannot find" in out.lower():
            _log("任务本来就没装。")
            return 0
        _log("ERROR 删除失败（rc=%d）：%s" % (rc, out))
        return 1
    _log("OK 已删除开机自启任务（当前正在跑的那份不受影响，关掉窗口即可）")
    return 0


def status():
    rc, out = _run(["schtasks", "/query", "/tn", TASK_NAME, "/v", "/fo", "LIST"])
    if rc < 0:
        _log("查不了任务状态：%s" % out)
        _log("（安全软件把 schtasks 拦了的话，放行后再试）")
        return 1
    if rc != 0:
        if "拒绝访问" in out or "Access is denied" in out:
            _log("查询被拒绝 —— 用管理员跑一次 开机自启-状态.bat（右键以管理员身份运行）。")
            _log("原样输出：%s" % out)
            return 1
        _log("没装开机自启。要装就跑 开机自启-安装.bat。")
        return 0
    keep = ("任务名", "状态", "上次运行时间", "上次结果", "要运行的任务",
            "TaskName", "Status", "Last Run Time", "Last Result", "Task To Run")
    for line in out.splitlines():
        if any(k in line for k in keep):
            _log("  " + line.strip())
    return 0


def run_now():
    rc, out = _run(["schtasks", "/run", "/tn", TASK_NAME])
    _log("启动%s %s" % ("成功" if rc == 0 else "失败", out))
    return 0 if rc == 0 else 1


def main():
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if cmd == "install":
        return install()
    if cmd == "uninstall":
        return uninstall()
    if cmd == "run":
        return run_now()
    if cmd == "status":
        return status()
    print("usage: autostart.py install|uninstall|status|run")
    return 2


if __name__ == "__main__":
    sys.exit(main())
