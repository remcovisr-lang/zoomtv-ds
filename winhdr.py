"""ZoomTV - HDR van Windows aan/uit zetten voor één beeldscherm (zoals Win+Alt+B of 'HDR gebruiken').

Gebruikt de officiële Windows-functies DisplayConfigGetDeviceInfo / DisplayConfigSetDeviceInfo
('advanced color'). Geen beheerdersrechten nodig; alleen het opgegeven scherm verandert.
"""
import sys

AVAILABLE = sys.platform == "win32"

if AVAILABLE:
    import ctypes
    from ctypes import wintypes

    QDC_ONLY_ACTIVE_PATHS = 0x2
    GET_SOURCE_NAME = 1
    GET_ADVANCED_COLOR_INFO = 9
    SET_ADVANCED_COLOR_STATE = 10
    # Windows 11 24H2+: HDR los van 'automatisch kleurbeheer' (ACM). Op die versies betekent 'advanced color
    # aan' (type 9) ook 'ACM aan' - dan leek HDR al aan te staan terwijl het uit stond.
    GET_ADVANCED_COLOR_INFO_2 = 15
    SET_HDR_STATE = 16

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class HEADER(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", LUID),
                    ("id", ctypes.c_uint32)]

    class SOURCE_INFO(ctypes.Structure):
        _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                    ("statusFlags", ctypes.c_uint32)]

    class RATIONAL(ctypes.Structure):
        _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]

    class TARGET_INFO(ctypes.Structure):
        _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                    ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                    ("scaling", ctypes.c_uint32), ("refreshRate", RATIONAL),
                    ("scanLineOrdering", ctypes.c_uint32), ("targetAvailable", wintypes.BOOL),
                    ("statusFlags", ctypes.c_uint32)]

    class PATH_INFO(ctypes.Structure):
        _fields_ = [("sourceInfo", SOURCE_INFO), ("targetInfo", TARGET_INFO), ("flags", ctypes.c_uint32)]

    class MODE_INFO(ctypes.Structure):
        _fields_ = [("raw", ctypes.c_byte * 64)]

    class SOURCE_NAME(ctypes.Structure):
        _fields_ = [("header", HEADER), ("viewGdiDeviceName", wintypes.WCHAR * 32)]

    class COLOR_INFO(ctypes.Structure):
        _fields_ = [("header", HEADER), ("value", ctypes.c_uint32), ("colorEncoding", ctypes.c_uint32),
                    ("bitsPerColorChannel", ctypes.c_uint32)]

    class COLOR_INFO_2(ctypes.Structure):
        _fields_ = [("header", HEADER), ("value", ctypes.c_uint32), ("colorEncoding", ctypes.c_uint32),
                    ("bitsPerColorChannel", ctypes.c_uint32), ("activeColorMode", ctypes.c_uint32)]

    class SET_STATE(ctypes.Structure):
        _fields_ = [("header", HEADER), ("value", ctypes.c_uint32)]

    _u32 = ctypes.windll.user32


def _targets():
    """[(gdi-naam '\\\\.\\DISPLAYn', adapterId, target-id)] van de actieve schermen."""
    n_path, n_mode = ctypes.c_uint32(), ctypes.c_uint32()
    if _u32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_path), ctypes.byref(n_mode)):
        return []
    paths = (PATH_INFO * n_path.value)()
    modes = (MODE_INFO * n_mode.value)()
    if _u32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_path), paths,
                               ctypes.byref(n_mode), modes, None):
        return []
    out = []
    for i in range(n_path.value):
        p = paths[i]
        sn = SOURCE_NAME()
        sn.header.type, sn.header.size = GET_SOURCE_NAME, ctypes.sizeof(SOURCE_NAME)
        sn.header.adapterId, sn.header.id = p.sourceInfo.adapterId, p.sourceInfo.id
        if _u32.DisplayConfigGetDeviceInfo(ctypes.byref(sn.header)):
            continue
        out.append((sn.viewGdiDeviceName, p.targetInfo.adapterId, p.targetInfo.id))
    return out


def _find(device):
    if not AVAILABLE or not device:
        return None
    try:
        for name, adapter, tid in _targets():
            if name.lower() == str(device).lower():
                return adapter, tid
    except Exception:
        return None
    return None


def device_of_window(hwnd):
    """Precieze Windows-naam ('\\\\.\\DISPLAYn') van het scherm waarop dit venster staat."""
    if not AVAILABLE:
        return None

    class RECT(ctypes.Structure):
        _fields_ = [("l", wintypes.LONG), ("t", wintypes.LONG), ("r", wintypes.LONG), ("b", wintypes.LONG)]

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32)]
    try:
        _u32.MonitorFromWindow.restype = wintypes.HANDLE
        _u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        hmon = _u32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
        mi = MI()
        mi.cbSize = ctypes.sizeof(MI)
        if _u32.GetMonitorInfoW(wintypes.HANDLE(hmon), ctypes.byref(mi)):
            return mi.szDevice
    except Exception:
        return None
    return None


LAST = ""          # laatste uitleg (voor het foutenlogboek / de diagnose)


def state(device):
    """(ondersteund, aan) voor HDR op dit scherm, of None als het niet op te vragen is."""
    global LAST
    t = _find(device)
    if t is None:
        LAST = f"scherm {device!r} niet gevonden bij de actieve beeldschermen"
        return None
    # eerst de nieuwe vraag (Windows 11 24H2+): echt HDR, los van automatisch kleurbeheer
    c2 = COLOR_INFO_2()
    c2.header.type, c2.header.size = GET_ADVANCED_COLOR_INFO_2, ctypes.sizeof(COLOR_INFO_2)
    c2.header.adapterId, c2.header.id = t[0], t[1]
    r = _u32.DisplayConfigGetDeviceInfo(ctypes.byref(c2.header))
    if r == 0:
        supported = bool(c2.value & (1 << 4))            # highDynamicRangeSupported
        enabled = bool(c2.value & (1 << 5)) or c2.activeColorMode == 2   # HDR aan
        LAST = f"v2: waarde {c2.value:#x}, kleurmodus {c2.activeColorMode}"
        return supported, enabled
    ci = COLOR_INFO()
    ci.header.type, ci.header.size = GET_ADVANCED_COLOR_INFO, ctypes.sizeof(COLOR_INFO)
    ci.header.adapterId, ci.header.id = t[0], t[1]
    r1 = _u32.DisplayConfigGetDeviceInfo(ctypes.byref(ci.header))
    if r1:
        LAST = f"opvragen mislukt (fout {r} / {r1})"
        return None
    LAST = f"v1: waarde {ci.value:#x}"
    return bool(ci.value & 0x1) and not bool(ci.value & 0x8), bool(ci.value & 0x2)


def set_hdr(device, on):
    """HDR van Windows voor dit scherm aan/uit. True als het gelukt is."""
    global LAST
    t = _find(device)
    if t is None:
        LAST = f"scherm {device!r} niet gevonden"
        return False
    res = []
    for kind in (SET_HDR_STATE, SET_ADVANCED_COLOR_STATE):     # nieuw (24H2+) eerst, anders de oude manier
        st = SET_STATE()
        st.header.type, st.header.size = kind, ctypes.sizeof(SET_STATE)
        st.header.adapterId, st.header.id = t[0], t[1]
        st.value = 1 if on else 0
        try:
            r = _u32.DisplayConfigSetDeviceInfo(ctypes.byref(st.header))
        except Exception as e:
            r = str(e)
        res.append(r)
        if r == 0:
            LAST = f"HDR {'aan' if on else 'uit'} gezet (type {kind})"
            return True
    LAST = f"HDR {'aan' if on else 'uit'} zetten mislukt: {res}"
    return False
