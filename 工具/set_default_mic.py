# 用 IPolicyConfig 把系统默认录音设备切换到大疆麦克风（名字从注册表读）
import ctypes
import winreg
from ctypes import byref, c_void_p, c_int, c_uint, c_ushort, c_byte, c_wchar_p, POINTER

ole32 = ctypes.oledll.ole32
ole32.CoInitialize(None)

CLSCTX_INPROC_SERVER = 1
EDataFlow_Capture = 1
DEVICE_STATE_ACTIVE = 1
PKEY_DESC = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
PKEY_FRIENDLY2 = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"


def _read_reg_value(k, name):
    try:
        val, _typ = winreg.QueryValueEx(k, name)
        if isinstance(val, bytes):
            val = val.decode("utf-16-le", "ignore").rstrip("\x00")
        return str(val)
    except OSError:
        return None


def friendly_from_registry(endpoint_id):
    """endpoint_id 形如 {0.0.1.00000000}.{guid}，注册表用最后那段 guid"""
    guid_part = endpoint_id.split(".")[-1]
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture\%s\Properties" % guid_part
        try:
            with winreg.OpenKey(root, path) as k:
                desc = _read_reg_value(k, PKEY_DESC)
                friendly = _read_reg_value(k, PKEY_FRIENDLY2)
                if desc or friendly:
                    return "%s / %s" % (desc or "?", friendly or "?")
        except OSError:
            continue
    return "?"


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", c_ushort),
                ("Data3", c_ushort), ("Data4", c_byte * 8)]


def guid(s):
    g = GUID()
    ole32.CLSIDFromString(s, byref(g))
    return g


CLSID_MMDeviceEnumerator = guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDeviceEnumerator = guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
CLSID_CPolicyConfigClient = guid("{870af99c-171d-4f9e-af0d-e63df40c2bc9}")
IID_IPolicyConfig = guid("{f8679f50-850a-41cf-9c72-430f290290c8}")
HRESULT = ctypes.c_long


def vcall(ptr, index, restype, *argtypes):
    vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])


def main():
    pEnum = c_void_p()
    ole32.CoCreateInstance(byref(CLSID_MMDeviceEnumerator), None,
                           CLSCTX_INPROC_SERVER, byref(IID_IMMDeviceEnumerator), byref(pEnum))
    pColl = c_void_p()
    vcall(pEnum, 3, HRESULT, c_int, c_uint, POINTER(c_void_p))(
        pEnum, EDataFlow_Capture, DEVICE_STATE_ACTIVE, byref(pColl))

    cnt = c_uint()
    vcall(pColl, 3, HRESULT, POINTER(c_uint))(pColl, byref(cnt))

    devices = []
    for i in range(cnt.value):
        pDev = c_void_p()
        vcall(pColl, 4, HRESULT, c_uint, POINTER(c_void_p))(pColl, i, byref(pDev))
        if not pDev:
            continue
        pid = c_wchar_p()
        vcall(pDev, 5, HRESULT, POINTER(c_wchar_p))(pDev, byref(pid))
        devices.append((friendly_from_registry(pid.value), pid.value))

    print("=== 活动录音设备 ===")
    for idx, (name, did) in enumerate(devices, 1):
        print("  %d. %-46s  %s" % (idx, name[:46], did))

    target = next(((n, d) for n, d in devices if "dji mic" in n.lower()), None)
    if not target:
        print("\n没找到名字含 'DJI Mic' 的设备")
        return 2

    print("\n选中: %s" % target[0])
    pPolicy = c_void_p()
    ole32.CoCreateInstance(byref(CLSID_CPolicyConfigClient), None,
                           CLSCTX_INPROC_SERVER, byref(IID_IPolicyConfig), byref(pPolicy))
    if not pPolicy:
        print("无法创建 PolicyConfig")
        return 3

    setdef = vcall(pPolicy, 13, HRESULT, c_wchar_p, c_int)
    ok = 0
    for label, role in [("eConsole 默认设备", 0), ("eMultimedia 多媒体", 1), ("eCommunications 通信", 2)]:
        hr = setdef(pPolicy, target[1], role)
        print("  %-22s -> 0x%08X %s" % (label, hr & 0xFFFFFFFF, "OK" if hr == 0 else "失败"))
        if hr == 0:
            ok += 1
    print("\n%d/3 个角色已切换" % ok)
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
