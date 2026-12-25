"""ZoomTV - verversingssnelheid (Hz) van de monitor opvragen en tijdelijk wijzigen (Windows).

De wijziging is tijdelijk (CDS_FULLSCREEN): Windows zet de oude stand terug zodra ZoomTV stopt,
en ZoomTV zet hem bij afsluiten ook zelf terug.
"""
import vangnet
import sys

ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
DM_PELSWIDTH, DM_PELSHEIGHT, DM_DISPLAYFREQUENCY = 0x80000, 0x100000, 0x400000
CDS_FULLSCREEN, CDS_TEST = 0x4, 0x2
DISP_CHANGE_SUCCESSFUL = 0

AVAILABLE = sys.platform == "win32"

if AVAILABLE:
    import ctypes
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD), ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
            ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
            ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
            ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
            ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
            ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]

    _user32 = ctypes.windll.user32
    _user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW)]
    _user32.ChangeDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW), wintypes.HWND,
                                                 wintypes.DWORD, ctypes.c_void_p]


def monitors():
    """Alle monitoren volgens Windows: [{'device': '\\\\.\\DISPLAY1', 'x','y','w','h' (pixels)}]."""
    if not AVAILABLE:
        return []

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32)]
    out = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM)

    def cb(hmon, hdc, rect, lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out.append({"device": mi.szDevice, "x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top})
        return True
    try:
        _user32.EnumDisplayMonitors(None, None, proc_t(cb), 0)
    except Exception:
        return []
    return out


def device_for(qscreen):
    """Windows-apparaatnaam (\\\\.\\DISPLAYn) bij een Qt-scherm. Qt geeft soms de monitornaam
    (bijv. 'MPG 341QR X36'); dan zoeken we op resolutie in pixels en verversingssnelheid."""
    if qscreen is None:
        return None
    name = qscreen.name() or ""
    if name.startswith("\\\\.\\"):
        return name
    if not AVAILABLE:
        return None
    g, dpr = qscreen.geometry(), qscreen.devicePixelRatio() or 1.0
    pw, ph = round(g.width() * dpr), round(g.height() * dpr)
    mons = monitors()
    cands = [m for m in mons if abs(m["w"] - pw) <= 3 and abs(m["h"] - ph) <= 3] or mons
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]["device"]
    hz = qscreen.refreshRate() or 0
    px, py = round(g.x() * dpr), round(g.y() * dpr)

    def score(m):
        cur = current(m["device"]) or (0, 0, 0)
        return (abs(cur[2] - hz), abs(m["x"] - px) + abs(m["y"] - py))
    return min(cands, key=score)["device"]


def _dm():
    d = DEVMODEW()
    d.dmSize = ctypes.sizeof(DEVMODEW)
    return d


def current(device):
    """(breedte, hoogte, Hz) van de huidige stand, of None."""
    if not AVAILABLE:
        return None
    d = _dm()
    if not _user32.EnumDisplaySettingsW(device, ENUM_CURRENT_SETTINGS, ctypes.byref(d)):
        return None
    return d.dmPelsWidth, d.dmPelsHeight, d.dmDisplayFrequency


def rates(device):
    """Alle Hz-standen die de monitor biedt bij de huidige resolutie (hoog -> laag)."""
    cur = current(device)
    if not cur:
        return []
    w, h, _hz = cur
    found, i = set(), 0
    d = _dm()
    while _user32.EnumDisplaySettingsW(device, i, ctypes.byref(d)):
        if d.dmPelsWidth == w and d.dmPelsHeight == h and d.dmDisplayFrequency > 1:
            found.add(int(d.dmDisplayFrequency))
        i += 1
        if i > 5000:
            break
    return sorted(found, reverse=True)


def set_rate(device, hz):
    """Tijdelijk naar hz schakelen. Geeft True bij succes."""
    cur = current(device)
    if not cur:
        return False
    d = _dm()
    d.dmPelsWidth, d.dmPelsHeight, d.dmDisplayFrequency = cur[0], cur[1], int(hz)
    d.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    if _user32.ChangeDisplaySettingsExW(device, ctypes.byref(d), None, CDS_TEST, None) != DISP_CHANGE_SUCCESSFUL:
        return False
    return _user32.ChangeDisplaySettingsExW(device, ctypes.byref(d), None, CDS_FULLSCREEN, None) == DISP_CHANGE_SUCCESSFUL


def restore(device):
    """Terug naar de stand die in Windows is ingesteld."""
    if AVAILABLE:
        try:
            _user32.ChangeDisplaySettingsExW(device, None, None, 0, None)
        except Exception:
            vangnet.quiet()


def fits(hz, fps):
    """Is hz een (bijna) exact veelvoud van fps? Dan loopt het beeld zonder haperen."""
    import math
    try:
        hz, fps = float(hz), float(fps)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(hz) and math.isfinite(fps)) or hz <= 0 or fps <= 0:
        return False
    k = round(hz / fps)
    return k >= 1 and abs(hz - k * fps) <= 0.006 * hz


def label(hz):
    a, b = fits(hz, 50), fits(hz, 60)
    if a and b:
        return f"{hz} Hz   ✓ perfect voor 25/50 én 30/60 fps"
    if a:
        return f"{hz} Hz   ✓ perfect voor NL-tv (25/50 fps)"
    if b:
        return f"{hz} Hz   ✓ voor 30/60 fps (bijv. VS-zenders, sommige sport)"
    return f"{hz} Hz"


def best_for(fps, available):
    """Hoogste stand die een veelvoud is van fps; anders None."""
    for hz in sorted(available, reverse=True):
        if fits(hz, fps):
            return hz
    return None
