"""DirectShow-speler voor ZoomTV DS: LAV Splitter Source -> LAV Video -> madVR, LAV Audio -> Windows-geluid.

DSPlayer gedraagt zich naar ZoomTV toe zoals CachedPlayer (de laag om mpv): dezelfde aanroepen (play, command,
player["x"] lezen en zetten, cached(), hold()). Alle DirectShow-werk gebeurt in één eigen thread (een 'STA' met
eigen berichtenpomp), net zoals mpv zijn eigen thread heeft: het venster van ZoomTV blijft zo altijd vlot, ook als
een stream seconden nodig heeft om te openen.

Waarden die ZoomTV vaak opvraagt (tijd, duur, pauze, sporen, ...) houdt de speler-thread bij in een gedeeld
geheugen; lezen daaruit wacht dus nooit."""
import base64
import ctypes
import gc
import math
import os
import queue
import re
import threading
import time
import traceback
import zlib
from ctypes import POINTER, Structure, byref, c_double, c_longlong, c_void_p, c_wchar
from ctypes.wintypes import DWORD, LPCWSTR, ULONG

CLSID_FilterGraph = "{E436EBB3-524F-11CE-9F53-0020AF0BA770}"
CLSID_LAVSplitterSource = "{B98D13E7-55DB-4385-A33D-09FD1BA26338}"
CLSID_LAVVideo = "{EE30215D-164F-4A92-A4EB-9D4C13390F9F}"
CLSID_LAVAudio = "{E8E73B6B-4CB3-44A4-BE99-4F7BCB96E491}"
CLSID_madVR = "{E1A8B82A-32CE-4B0D-BE0D-AA68C772E423}"
CLSID_EVR = "{FA10746C-9B63-4B6C-BC49-FC300EA5F256}"
CLSID_MPCVR = "{71F080AA-8661-4093-B15E-4F6903E77D0A}"
# Beeldweergave: sleutel -> (CLSID, naam). 'EVR+' (EVR custom presenter) zit alleen ingebouwd in MPC-HC/ProgDVB en
# is niet los te gebruiken; MPC Video Renderer is de losse, nieuwere tegenhanger.
RENDERERS = {"madvr": (CLSID_madVR, "madVR"), "mpcvr": (CLSID_MPCVR, "MPC Video Renderer"),
             "evr": (CLSID_EVR, "EVR (Windows)")}
PINDIR_OUTPUT = 1
WS_CHILD, WS_CLIPSIBLINGS, WS_CLIPCHILDREN = 0x40000000, 0x04000000, 0x02000000
EC_COMPLETE, EC_USERABORT, EC_ERRORABORT = 1, 2, 3
AM_SEEKING_AbsolutePositioning, AM_SEEKING_NoPositioning = 1, 0
AM_SEEKING_CanSeekAbsolute = 1
State_Stopped, State_Paused, State_Running = 0, 1, 2

_ifaces = None


def _com():
    """DirectShow-interfaces pas aanmaken als ze nodig zijn (in de speler-thread, ná CoInitialize)."""
    global _ifaces
    if _ifaces is not None:
        return _ifaces
    import comtypes
    import comtypes.client
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class IPin(IUnknown):
        _iid_ = GUID("{56A86891-0AD4-11CE-B03A-0020AF0BA770}")

    class IEnumPins(IUnknown):
        _iid_ = GUID("{56A86892-0AD4-11CE-B03A-0020AF0BA770}")

    class IBaseFilter(IUnknown):
        _iid_ = GUID("{56A86895-0AD4-11CE-B03A-0020AF0BA770}")

    class IEnumFilters(IUnknown):
        _iid_ = GUID("{56A86893-0AD4-11CE-B03A-0020AF0BA770}")

    class IGraphBuilder(IUnknown):
        _iid_ = GUID("{56A868A9-0AD4-11CE-B03A-0020AF0BA770}")

    class IFileSourceFilter(IUnknown):
        _iid_ = GUID("{56A868A6-0AD4-11CE-B03A-0020AF0BA770}")

    class IMediaSeeking(IUnknown):
        _iid_ = GUID("{36B73880-C2C8-11CF-8B46-00805F6CEF60}")

    class IAMStreamSelect(IUnknown):
        _iid_ = GUID("{C1960960-17F5-11D1-ABE1-00A0C905F375}")

    class IMFGetService(IUnknown):
        _iid_ = GUID("{FA993888-4383-415A-A930-DD472A8CF6F7}")

    class IMFVideoDisplayControl(IUnknown):
        _iid_ = GUID("{A490B1E4-AB84-4D31-A1B2-181E03B1077A}")

    IMFGetService._methods_ = [
        COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID)), (["in"], POINTER(GUID)),
                  (["out"], POINTER(POINTER(IMFVideoDisplayControl))))]
    IMFVideoDisplayControl._methods_ = [
        COMMETHOD([], HRESULT, "GetNativeVideoSize", (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetIdealVideoSize", (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetVideoPosition", (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetVideoPosition", (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetAspectRatioMode", (["in"], DWORD)),
        COMMETHOD([], HRESULT, "GetAspectRatioMode", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetVideoWindow", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetVideoWindow", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "RepaintVideo"),
    ]

    class IQualProp(IUnknown):                          # hoeveel beelden echt getekend zijn (madVR, MPC VR en EVR)
        _iid_ = GUID("{1BD0ECB0-F8E2-11CE-AAC6-0020AF0B99A3}")
        _methods_ = [COMMETHOD([], HRESULT, n, (["out"], POINTER(ctypes.c_int))) for n in
                     ("get_FramesDroppedInRenderer", "get_FramesDrawn", "get_AvgFrameRate", "get_Jitter", "get_AvgSyncOffset", "get_DevSyncOffset")]

    class IMadVRExternalPixelShaders(IUnknown):         # mvrInterfaces.h (MPC-HC)
        _iid_ = GUID("{B6A6D5D4-9637-4C7D-AAAE-BC0B36F5E433}")
        _methods_ = [COMMETHOD([], HRESULT, "ClearPixelShaders", (["in"], ctypes.c_int)),
                     COMMETHOD([], HRESULT, "AddPixelShader", (["in"], ctypes.c_char_p), (["in"], ctypes.c_char_p),
                               (["in"], ctypes.c_int), (["in"], c_void_p))]

    class IMadVRCommand(IUnknown):
        _iid_ = GUID("{5E9599D1-C5DB-4A84-98A9-09BC5F8F1B79}")
        _methods_ = [COMMETHOD([], HRESULT, "SendCommand", (["in"], ctypes.c_char_p)),
                     COMMETHOD([], HRESULT, "SendCommandBool", (["in"], ctypes.c_char_p), (["in"], ctypes.c_bool)),
                     COMMETHOD([], HRESULT, "SendCommandInt", (["in"], ctypes.c_char_p), (["in"], ctypes.c_int))]

    class IExFilterConfig(IUnknown):                    # MPC Video Renderer
        _iid_ = GUID("{37CBDF10-D65E-4E5A-8F37-40E0C8EA1695}")
        _methods_ = [COMMETHOD([], HRESULT, n, (["in"], ctypes.c_char_p), (["in"], c_void_p)) for n in
                     ("Flt_GetBool", "Flt_GetInt", "Flt_GetInt64", "Flt_GetDouble")] + \
                    [COMMETHOD([], HRESULT, n, (["in"], ctypes.c_char_p), (["in"], c_void_p), (["in"], c_void_p)) for n in
                     ("Flt_GetString", "Flt_GetBin")] + \
                    [COMMETHOD([], HRESULT, "Flt_SetBool", (["in"], ctypes.c_char_p), (["in"], ctypes.c_bool)),
                     COMMETHOD([], HRESULT, "Flt_SetInt", (["in"], ctypes.c_char_p), (["in"], ctypes.c_int)),
                     COMMETHOD([], HRESULT, "Flt_SetInt64", (["in"], ctypes.c_char_p), (["in"], c_longlong)),
                     COMMETHOD([], HRESULT, "Flt_SetDouble", (["in"], ctypes.c_char_p), (["in"], c_double)),
                     COMMETHOD([], HRESULT, "Flt_SetString", (["in"], ctypes.c_char_p), (["in"], c_void_p), (["in"], ctypes.c_int)),
                     COMMETHOD([], HRESULT, "Flt_SetBin", (["in"], ctypes.c_char_p), (["in"], c_void_p), (["in"], ctypes.c_int))]

    class AM_MEDIA_TYPE(Structure):
        _fields_ = [("major", GUID), ("sub", GUID), ("fixed", ctypes.c_int), ("temporal", ctypes.c_int),
                    ("size", ULONG), ("format", GUID), ("unk", c_void_p), ("cb", ULONG), ("pb", c_void_p)]

    class FILTER_INFO(Structure):
        _fields_ = [("achName", c_wchar * 128), ("pGraph", c_void_p)]

    IPin._methods_ = [
        COMMETHOD([], HRESULT, "Connect", (["in"], POINTER(IPin)), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "ReceiveConnection", (["in"], POINTER(IPin)), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "Disconnect"),
        COMMETHOD([], HRESULT, "ConnectedTo", (["out"], POINTER(POINTER(IPin)))),
        COMMETHOD([], HRESULT, "ConnectionMediaType", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "QueryPinInfo", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "QueryDirection", (["out"], POINTER(ctypes.c_int))),
        COMMETHOD([], HRESULT, "QueryId", (["out"], POINTER(ctypes.c_wchar_p))),
    ]
    IEnumPins._methods_ = [
        COMMETHOD([], HRESULT, "Next", (["in"], ULONG), (["out"], POINTER(POINTER(IPin))), (["out"], POINTER(ULONG))),
        COMMETHOD([], HRESULT, "Skip", (["in"], ULONG)),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "Clone", (["out"], POINTER(POINTER(IEnumPins)))),
    ]
    IBaseFilter._methods_ = [
        COMMETHOD([], HRESULT, "GetClassID", (["out"], POINTER(GUID))),
        COMMETHOD([], HRESULT, "Stop"),
        COMMETHOD([], HRESULT, "Pause"),
        COMMETHOD([], HRESULT, "Run", (["in"], c_longlong)),
        COMMETHOD([], HRESULT, "GetState", (["in"], DWORD), (["out"], POINTER(ctypes.c_int))),
        COMMETHOD([], HRESULT, "SetSyncSource", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetSyncSource", (["out"], POINTER(c_void_p))),
        COMMETHOD([], HRESULT, "EnumPins", (["out"], POINTER(POINTER(IEnumPins)))),
        COMMETHOD([], HRESULT, "FindPin", (["in"], LPCWSTR), (["out"], POINTER(POINTER(IPin)))),
        COMMETHOD([], HRESULT, "QueryFilterInfo", (["in"], POINTER(FILTER_INFO))),
    ]
    IEnumFilters._methods_ = [
        COMMETHOD([], HRESULT, "Next", (["in"], ULONG), (["out"], POINTER(POINTER(IBaseFilter))), (["out"], POINTER(ULONG))),
        COMMETHOD([], HRESULT, "Skip", (["in"], ULONG)),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "Clone", (["out"], POINTER(POINTER(IEnumFilters)))),
    ]
    IGraphBuilder._methods_ = [
        COMMETHOD([], HRESULT, "AddFilter", (["in"], POINTER(IBaseFilter)), (["in"], LPCWSTR)),
        COMMETHOD([], HRESULT, "RemoveFilter", (["in"], POINTER(IBaseFilter))),
        COMMETHOD([], HRESULT, "EnumFilters", (["out"], POINTER(POINTER(IEnumFilters)))),
        COMMETHOD([], HRESULT, "FindFilterByName", (["in"], LPCWSTR), (["out"], POINTER(POINTER(IBaseFilter)))),
        COMMETHOD([], HRESULT, "ConnectDirect", (["in"], POINTER(IPin)), (["in"], POINTER(IPin)), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "Reconnect", (["in"], POINTER(IPin))),
        COMMETHOD([], HRESULT, "Disconnect", (["in"], POINTER(IPin))),
        COMMETHOD([], HRESULT, "SetDefaultSyncSource"),
        COMMETHOD([], HRESULT, "Connect", (["in"], POINTER(IPin)), (["in"], POINTER(IPin))),
        COMMETHOD([], HRESULT, "Render", (["in"], POINTER(IPin))),
        COMMETHOD([], HRESULT, "RenderFile", (["in"], LPCWSTR), (["in"], LPCWSTR)),
    ]
    IFileSourceFilter._methods_ = [
        COMMETHOD([], HRESULT, "Load", (["in"], LPCWSTR), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetCurFile", (["out"], POINTER(ctypes.c_wchar_p)), (["in"], c_void_p)),
    ]
    LL = POINTER(c_longlong)
    IMediaSeeking._methods_ = [
        COMMETHOD([], HRESULT, "GetCapabilities", (["out"], POINTER(DWORD))),
        COMMETHOD([], HRESULT, "CheckCapabilities", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "QueryPreferredFormat", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetTimeFormat", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "IsUsingTimeFormat", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetTimeFormat", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetDuration", (["out"], LL)),
        COMMETHOD([], HRESULT, "GetStopPosition", (["out"], LL)),
        COMMETHOD([], HRESULT, "GetCurrentPosition", (["out"], LL)),
        COMMETHOD([], HRESULT, "ConvertTimeFormat", (["in"], c_void_p), (["in"], c_void_p), (["in"], c_longlong),
                  (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetPositions", (["in"], LL), (["in"], DWORD), (["in"], LL), (["in"], DWORD)),
        COMMETHOD([], HRESULT, "GetPositions", (["out"], LL), (["out"], LL)),
        COMMETHOD([], HRESULT, "GetAvailable", (["out"], LL), (["out"], LL)),
        COMMETHOD([], HRESULT, "SetRate", (["in"], c_double)),
        COMMETHOD([], HRESULT, "GetRate", (["out"], POINTER(c_double))),
        COMMETHOD([], HRESULT, "GetPreroll", (["out"], LL)),
    ]
    IAMStreamSelect._methods_ = [
        COMMETHOD([], HRESULT, "Count", (["out"], POINTER(DWORD))),
        COMMETHOD([], HRESULT, "Info", (["in"], ctypes.c_long), (["in"], c_void_p), (["in"], POINTER(DWORD)),
                  (["in"], POINTER(DWORD)), (["in"], POINTER(DWORD)), (["in"], POINTER(ctypes.c_wchar_p)),
                  (["in"], c_void_p), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "Enable", (["in"], ctypes.c_long), (["in"], DWORD)),
    ]
    quartz = comtypes.client.GetModule("quartz.dll")
    class IBasicVideo2(quartz.IBasicVideo):
        _iid_ = GUID("{329BB360-F6EA-11D1-9038-00A0C9697298}")
        _methods_ = [COMMETHOD([], HRESULT, "GetPreferredAspectRatio", (["out"], POINTER(ctypes.c_long)),
                               (["out"], POINTER(ctypes.c_long)))]

    _ifaces = dict(IMadVRExternalPixelShaders=IMadVRExternalPixelShaders, IMadVRCommand=IMadVRCommand,
                   IExFilterConfig=IExFilterConfig, IBasicVideo2=IBasicVideo2,
                   IQualProp=IQualProp, comtypes=comtypes, GUID=GUID, IUnknown=IUnknown, IPin=IPin, IBaseFilter=IBaseFilter,
                   IGraphBuilder=IGraphBuilder, IFileSourceFilter=IFileSourceFilter, IMediaSeeking=IMediaSeeking,
                   IAMStreamSelect=IAMStreamSelect, FILTER_INFO=FILTER_INFO, AM_MEDIA_TYPE=AM_MEDIA_TYPE, quartz=quartz,
                   IMFGetService=IMFGetService, IMFVideoDisplayControl=IMFVideoDisplayControl)
    return _ifaces


ZOOM0 = {"mode": 0, "strength": 30, "crop": 5, "video-zoom": 0.0, "video-pan-x": 0.0, "video-pan-y": 0.0}
BARS_MODE = 5                       # zoomstand "zwarte balken weghalen"

# Superzoom: zelfde formule en zelfde scherpe (Catmull-Rom) bemonstering als de mpv-shader van ZoomTV.
_SZ_BODY = """
#define A %(a).5f
#define C %(c).5f
float4 crw(float t) {
    float t2 = t * t, t3 = t2 * t;
    return float4(-0.5*t3 + t2 - 0.5*t, 1.5*t3 - 2.5*t2 + 1.0, -1.5*t3 + 2.0*t2 + 0.5*t, 0.5*t3 - 0.5*t2);
}
float4 zoomed(float2 pos, float2 size) {
    float x = pos.x * 2.0 - 1.0;
    float xs = A * x + (1.0 - A) * x * x * x;
    float2 p = float2(xs * 0.5 + 0.5, 0.5 + (pos.y - 0.5) * (1.0 - C)) * size - 0.5;
    float2 f = floor(p);
    float4 wx = crw(p.x - f.x), wy = crw(p.y - f.y);
    float2 m = size - 1.0;
    float4 c = 0;
    [unroll] for (int j = 0; j < 4; j++) {
        float4 r = 0;
        [unroll] for (int i = 0; i < 4; i++)
            r += wx[i] * TEX((clamp(f + float2(i - 1, j - 1), 0.0, m) + 0.5) / size);
        c += wy[j] * r;
    }
    return c;
}
"""
# Lichte versie voor tijdens het schuiven: veel sneller te vertalen, dus geen zichtbaar gat bij het verwisselen.
_SZ_LIGHT = """
float4 zoomed(float2 pos, float2 size) {
    float x = pos.x * 2.0 - 1.0;
    float2 p = float2((%(a).5f * x + %(b).5f * x * x * x) * 0.5 + 0.5, 0.5 + (pos.y - 0.5) * %(d).5f) * size - 0.5;
    float2 f = floor(p), w = p - f, m = size - 1.0;
    float2 u = (clamp(f, 0.0, m) + 0.5) / size, v = (clamp(f + 1.0, 0.0, m) + 0.5) / size;
    return lerp(lerp(TEX(u), TEX(float2(v.x, u.y)), w.x), lerp(TEX(float2(u.x, v.y)), TEX(v), w.x), w.y);
}
"""
# madVR: de stand zit in de maat van het beeld (een paar pixels groter dan het venster) en niet in de shader zelf. Schuiven
# verandert dan alleen die maat; de shader blijft staan. Verwisselen gaf bij elke stap een flits (tests/schuiftest.py).
SZ_A_STEPS, SZ_C_STEPS = 200, 100               # 1 pixel breder = 0,005 sterker; 1 pixel hoger = 1% bijsnijden
_SZ_VAR = _SZ_BODY.replace("#define A %(a).5f\n#define C %(c).5f\n", "#define WIN float2(%(w)d.0, %(h)d.0)\n") \
    .replace("    float x = pos.x", "    float A = 1.0 + (size.x - WIN.x) / %(sa)d.0, C = (size.y - WIN.y) / %(sc)d.0;\n"
             "    pos = pos * size / WIN;\n    float x = pos.x")
SZ_DX9 = """sampler s0 : register(s0);
float4 p0 : register(c0);
#define TEX(uv) tex2Dlod(s0, float4(uv, 0, 0))
%(body)s
float4 main(float2 tex : TEXCOORD0) : COLOR { return zoomed(tex, p0.xy); }
"""
SZ_DX11 = """Texture2D t0_ : register(t0);
SamplerState s0_ : register(s0);
cbuffer K : register(b0) { float2 pxy; float2 wh; uint counter; float clock_; float r1; float r2; };
#define TEX(uv) t0_.SampleLevel(s0_, uv, 0)
%(body)s
struct PS_INPUT { float4 Pos : SV_POSITION; float2 Tex : TEXCOORD; };
float4 main(PS_INPUT i) : SV_Target { return zoomed(i.Tex, wh); }
"""


def sz_code(key, light, dx11):
    if key[0] == "maat":
        body = _SZ_VAR % {"w": key[1], "h": key[2], "sa": SZ_A_STEPS, "sc": SZ_C_STEPS}
        return (SZ_DX9 % {"body": body}).encode()
    a, c = key
    body = (_SZ_LIGHT if light else _SZ_BODY) % {"a": a, "b": 1 - a, "c": c, "d": 1 - c}
    return ((SZ_DX11 if dx11 else SZ_DX9) % {"body": body}).encode()


def sz_params(win_aspect, vid_aspect, z):
    """(helling in het midden, bijsnijden) voor Superzoom, of None als het beeld al (bijna) even breed is."""
    crop = max(0, min(20, int(z["crop"]))) / 100.0
    va = vid_aspect / (1.0 - crop)
    k = win_aspect / va
    a = max(1.0, min(1.45, 1.0 + (k - 1.0) * max(0.0, min(1.0, z["strength"] / 100.0))))
    return None if k <= 1.01 and crop == 0 else (a, crop)       # sterkte 0 = gelijkmatig uitrekken, geen sprong naar Normaal


def zoom_rect(w, h, va, z):
    """Waar het hele beeld komt (x, y, breedte, hoogte; mag buiten het venster vallen)."""
    mode, wa = z["mode"], w / h
    if mode == 4 or (mode == 1 and sz_params(wa, va, z)):
        rw, rh = float(w), float(h)
    else:
        fit = min(w / va, h)
        cover = max(w / va, h)
        rh = {2: cover, 3: (fit + cover) / 2}.get(mode, fit)
        rw = rh * va
    if mode == BARS_MODE and z.get("bars"):      # het stuk zonder balken precies passend maken
        l, t, r, b = z["bars"]
        aw, ah = 1 - l - r, 1 - t - b
        va2 = va * aw / ah
        ph = min(w / va2, h)                     # maat van het stuk zonder balken
        rw, rh = ph * va2 / aw, ph / ah
        f = 2.0 ** z["video-zoom"]
        rw, rh = rw * f, rh * f
        return (w / 2 - (l + aw / 2) * rw + z["video-pan-x"] * rw, h / 2 - (t + ah / 2) * rh + z["video-pan-y"] * rh, rw, rh)
    f = 2.0 ** z["video-zoom"]
    rw, rh = rw * f, rh * f
    return (w - rw) / 2 + z["video-pan-x"] * rw, (h - rh) / 2 + z["video-pan-y"] * rh, rw, rh


def _pack(x):
    """Ondertitel van een zender als JSON: plaatjes ingepakt"""
    return {**x, "objs": [[*o[:4], base64.b64encode(zlib.compress(o[4], 1)).decode("ascii"), o[5]] for o in x["objs"]]} if "objs" in x else x


def _unpack(x):
    return {**x, "objs": [(*o[:4], zlib.decompress(base64.b64decode(o[4])), o[5] + [0] * (256 - len(o[5]))) for o in x["objs"]]} \
        if "objs" in x else x


def find_bars(data, w, h, bpp, stride):
    """Eén plaatje bekijken: (staand, liggend), elk (hoogstens zo groot is de balk, zeker?), als deel van het beeld.
    None = te donker. 'Zeker' = aan beide kanten even groot en er begint meteen over een flinke breedte beeld;
    een logo of donkere filmscène haalt dat niet."""
    px = bpp // 8

    def lit(a, b, st):                           # blauw, groen en rood: een diepblauwe zee is geen zwarte balk
        ch = [data[a + i:b:st] for i in range(3)]
        return sum(x > 28 or y > 28 or z > 28 for x, y, z in zip(*ch)) / max(1, len(ch[2]))
    step = max(1, w // 240) * px

    def row(y):
        return lit(y * stride, y * stride + w * px, step)
    rows = [row(y) for y in range(h)]
    top = next((i for i, d in enumerate(rows) if d > 0.02), h)
    bot = next((i for i, d in enumerate(reversed(rows)) if d > 0.02), h)
    if top + bot > h * 0.75:
        return None
    rstep = max(1, (h - top - bot) // 180) * stride

    def col(x):
        return lit(top * stride + x * px, (h - bot) * stride, rstep)
    left = next((x for x in range(w) if col(x) > 0.02), w)
    right = next((x for x in range(w) if col(w - 1 - x) > 0.02), w)
    if left + right > w * 0.75:
        return None

    def side(m, n, size, far, at):
        near = max(3, size // 100)
        busy = min(max(at(m + i) for i in range(near)), max(at(size - 1 - n - i) for i in range(near)))
        return min(m, n) / size, abs(m - n) <= size * 0.012 and min(m, n) <= size * far and busy >= 0.3
    return side(left, right, w, 0.14, col), side(top, bot, h, 0.19, lambda y: rows[y])


class BarWatch:
    """Onthoudt wat find_bars achter elkaar vindt. Weghalen: pas als dezelfde balk twee keer zeker gezien is en intussen
    niet tegengesproken. Terug naar het hele beeld: meteen zodra er beeld in de 'balk' staat (reclame, 16:9-stuk)."""

    def __init__(self):
        self.now, self.seen = [0.0, 0.0], [[], []]
        self.n = 0                              # aantal bruikbare plaatjes

    def feed(self, found):
        """-> True als de uitsnede verandert"""
        if found is None:
            return False
        self.n += 1
        old = list(self.now)
        for k, (most, sure) in enumerate(found):
            self.seen[k] = [v for v in self.seen[k] if v <= most + 0.006]
            if self.now[k] > most + 0.006:
                self.now[k] = 0.0
            if sure and most >= 0.01:
                self.seen[k] = (self.seen[k] + [most])[-4:]
                same = [v for v in self.seen[k] if abs(v - most) <= 0.006]
                if len(same) >= 2 and most > self.now[k] + 0.006:
                    self.now[k] = round(max(same), 4)
        return self.now != old

    def bars(self):
        x, y = self.now
        return (x, y, x, y)


class _Graph:
    """Eén geopende stream/film (leeft alleen in de speler-thread)."""

    def __init__(self, url, owner, size, log, renderer="madvr", zoom=None, ready=None, sound=None):
        self.owner = owner
        self.zoom, self.shader_key, self.win = dict(zoom or ZOOM0), None, (1, 1)
        self.shaders = self.cmd = None
        self.shader_light, self.shader_t, self.light, self.put_at = False, 0.0, True, None
        self.by_size, self.grab_how, self.place_t = True, None, 0.0
        self.evr = self.evr_hwnd = None
        X = _com()
        cc = X["comtypes"]
        self.log = log
        self.url = url
        t0 = time.time()
        g = cc.CoCreateInstance(X["GUID"](CLSID_FilterGraph), interface=X["IGraphBuilder"],
                                clsctx=cc.CLSCTX_INPROC_SERVER)
        src = self._make(CLSID_LAVSplitterSource, "LAV Splitter Source", required=True)
        g.AddFilter(src, "LAV Splitter Source")
        # Eerst de bron openen (kan bij een trage provider seconden duren), pás daarna het beeldvenster
        # aanmaken: zo hangt er tijdens het wachten nog geen kindvenster aan het venster van ZoomTV.
        src.QueryInterface(X["IFileSourceFilter"]).Load(url, None)
        self.open_s = time.time() - t0
        if ready is not None:
            ready()                                     # bv. wachten tot Windows klaar is met HDR aanzetten
        rend = None
        for key in [renderer] + [k for k in RENDERERS if k != renderer]:      # niet aanwezig? dan de volgende
            rend = self._make(*RENDERERS[key])
            if rend is not None:
                break
        self.renderer = key if rend is not None else ""
        self.rend = rend
        for f, name in ((self._make(CLSID_LAVVideo, "LAV Video Decoder"), "LAV Video Decoder"),
                        (rend, RENDERERS[key][1]), (self._make(CLSID_LAVAudio, "LAV Audio Decoder"), "LAV Audio Decoder")):
            if f is not None:
                g.AddFilter(f, name)
        if self.renderer == "evr":
            self._evr_window(rend, size)
        try:
            if self.renderer == "madvr":
                self.shaders = rend.QueryInterface(X["IMadVRExternalPixelShaders"])
                self.cmd = rend.QueryInterface(X["IMadVRCommand"])
                # anders verdwijnen balk en menu's achter het beeld in volledig scherm
                self.cmd.SendCommandBool(b"disableExclusiveMode", True)
                self.cmd.SendCommandBool(b"disableSeekbar", True)
            elif self.renderer == "mpcvr":
                self.shaders = rend.QueryInterface(X["IExFilterConfig"])
        except Exception as e:
            log(f"DS: extra functies van {self.renderer} niet beschikbaar ({e})")
        sound = sound or {}
        self.sound_dev = self.tap = None
        if sound.get("dev"):                            # gekozen geluidsapparaat; is het weg, dan het standaardapparaat
            try:
                import dsaudio
                self.sound_dev = dsaudio.make_renderer(X, sound["dev"])
                if self.sound_dev is not None:
                    g.AddFilter(self.sound_dev, sound["dev"][:100])
                else:
                    log(f"DS: geluidsapparaat '{sound['dev']}' is er nu niet: standaardapparaat gebruikt")
            except Exception as e:
                self.sound_dev = None
                log(f"DS: geluidsapparaat '{sound['dev']}' lukt niet ({e!r}): standaardapparaat gebruikt")
        en = src.EnumPins()
        self.pins = []
        while True:
            p, n = en.Next(1)
            if not n:
                break
            if p.QueryDirection() != PINDIR_OUTPUT:
                continue
            if p.QueryId().lower().startswith("sub"):
                continue                                 # ondertitels tekenen we zelf (dssubs.py)
            ok = True
            try:
                g.Render(p)
            except Exception as e:
                ok = False
                log(f"DS: uitgang {p.QueryId()} niet aangesloten ({e})")
            self.pins.append(f"{p.QueryId()}={'ja' if ok else 'nee'}")
        self.graph, self.src = g, src
        if sound.get("norm") or sound.get("night") or sound.get("delay"):
            self._add_tap(X, sound)
        self.has_video = any(x.lower().startswith("video") for x in self.pins)
        q = X["quartz"]
        self.mc = g.QueryInterface(q.IMediaControl)
        self.ev = g.QueryInterface(q.IMediaEventEx)
        self.ms = g.QueryInterface(X["IMediaSeeking"])
        try:
            self.audio = g.QueryInterface(q.IBasicAudio)
        except Exception:
            self.audio = None
        try:
            self.bv = g.QueryInterface(q.IBasicVideo)
        except Exception:
            self.bv = None
        try:
            self.ss = src.QueryInterface(X["IAMStreamSelect"])
        except Exception:
            self.ss = None
        self.vw = None
        try:
            if self.evr is not None:
                raise StopIteration                     # EVR tekent in ons eigen kindvenster
            self.vw = g.QueryInterface(q.IVideoWindow)
            self.vw.Owner = owner
            for k, v in (("WindowStyle", WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN), ("MessageDrain", owner)):
                try:
                    setattr(self.vw, k, v)
                except Exception:
                    pass                                # MPC Video Renderer kent deze twee niet
            self.place(*size)
            try:
                self.vw.Visible = -1
            except Exception:
                pass
        except StopIteration:
            self.place(*size)
        except Exception as e:
            log(f"DS: geen beeldvenster ({e})")
            self.vw = None
        try:
            caps = self.ms.GetCapabilities()
        except Exception:
            caps = 0
        self.seekable = bool(caps & AM_SEEKING_CanSeekAbsolute)
        log(f"DS: geopend in {self.open_s:.1f} s, uitgangen: {', '.join(self.pins)}, filters: {' | '.join(self.filter_names())}")
        self.diag("na openen")

    def _add_tap(self, X, sound):
        """Geluid onderweg aanpassen (dsaudio.Tap). Lukt dat niet, dan speelt alles gewoon door zonder."""
        try:
            import dsaudio
            out, en = None, self.graph.EnumFilters()
            while out is None:                          # de geluidsuitgang: waar LAV Audio op uitkomt
                f, n = en.Next(1)
                if not n:
                    break
                info = X["FILTER_INFO"]()
                f.QueryFilterInfo(byref(info))
                if info.pGraph:
                    ctypes.cast(info.pGraph, POINTER(X["IUnknown"]))
                if info.achName == "LAV Audio Decoder":
                    pins = f.EnumPins()
                    while True:
                        p, k = pins.Next(1)
                        if not k:
                            break
                        if p.QueryDirection() == PINDIR_OUTPUT:
                            out = p
            if out is None:
                return
            tap = dsaudio.Tap(X, sound, self.log)
            tap.insert(self.graph, out)
            self.tap = tap
            self.log(f"DS: geluid aanpassen aan: {', '.join(k for k in ('norm', 'night', 'delay') if sound.get(k))} {tap.fmt}")
        except Exception as e:
            self.log(f"DS: geluid aanpassen lukt niet: {e!r}")

    def _evr_window(self, rend, size):
        """EVR heeft geen eigen venster: zelf een kindvenster maken (uitgeschakeld: muis gaat naar ZoomTV DS)."""
        X = _com()
        u = ctypes.windll.user32
        u.CreateWindowExW.restype = c_void_p
        u.CreateWindowExW.argtypes = [DWORD, LPCWSTR, LPCWSTR, DWORD] + [ctypes.c_int] * 4 + [c_void_p] * 4
        style = WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN | 0x10000000 | 0x08000000 | 0x4     # zichtbaar, uit, zwart
        self.evr_hwnd = u.CreateWindowExW(0, "Static", None, style, 0, 0, max(1, size[2]), max(1, size[3]),
                                          self.owner, None, None, None)
        G = X["GUID"]
        self.evr = rend.QueryInterface(X["IMFGetService"]).GetService(
            byref(G("{1092A86C-AB1A-459A-A336-831FBC4D11FF}")), byref(X["IMFVideoDisplayControl"]._iid_))
        self.evr.SetVideoWindow(self.evr_hwnd)
        self.evr.SetAspectRatioMode(0)                  # wij rekenen de plaats van het beeld zelf uit

    def video_size(self):
        if self.evr is not None:
            sz = (ctypes.c_long * 2)()
            self.evr.GetNativeVideoSize(sz, None)
            return int(sz[0]), int(sz[1])
        try:
            return int(self.bv.SourceWidth), int(self.bv.SourceHeight)
        except Exception:
            w, h = self.bv.GetVideoSize()
            return int(w), int(h)

    def gamma(self):
        """'pq' (HDR10), 'hlg' of 'bt.1886' (gewoon beeld), zoals LAV Video het aan de weergave meldt; '' = onbekend."""
        X = _com()
        en = self.rend.EnumPins()
        pin, n = en.Next(1)
        if not n:
            return ""
        mt = X["AM_MEDIA_TYPE"]()
        pin.ConnectionMediaType(ctypes.addressof(mt))
        ctl = None
        if mt.format == X["GUID"]("{F72A76A0-EB0A-11D0-ACE4-0000C0CC16BA}") and mt.cb >= 72 and mt.pb:   # VIDEOINFOHEADER2
            ctl = DWORD.from_address(mt.pb + 64).value
        if mt.pb:
            ctypes.windll.ole32.CoTaskMemFree(c_void_p(mt.pb))
        if ctl is None:
            return ""
        tf = ctl >> 27 & 31 if ctl & 0x80 else 0
        return "pq" if tf == 15 else "hlg" if tf in (16, 18) else "bt.1886"

    def grab(self):
        """Huidig beeld als (bytes, breedte, hoogte, bits, bytes per regel), bovenste regel eerst; None = lukt niet."""
        X = _com()

        def method(obj, i, *types):
            vt = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
            fn = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(vt[i])
            return lambda *a: fn(ctypes.cast(obj, c_void_p), *a)
        if self.renderer == "madvr":
            # GetCurrentImage geeft bij madVR het venster; dit het filmbeeld zelf (50%, snelste instellingen).
            un = self.rend.QueryInterface(X["IUnknown"])
            fg, p = c_void_p(), c_void_p()
            iid = X["GUID"]("{B0F34BA5-5EFD-4762-A07F-FF9046B4566C}")                 # IMadVRFrameGrabber
            if method(un, 0, c_void_p, c_void_p)(byref(iid), byref(fg)) < 0 or not fg:
                return None
            try:                                        # niet elke combinatie lukt altijd (HDR): onthouden wat werkt
                for how in [self.grab_how] if self.grab_how else [(50, 0xBC), (50, 0xFC), (1, 0xBC), (1, 0xFC), (720, 0x84), (0, 0x84)]:
                    hr = method(fg, 3, *[DWORD] * 6, c_void_p, c_void_p)(*how, 1, 1, 1, 0, byref(p), None)
                    if hr >= 0 and p:
                        self.grab_how = how if how[0] else None
                        break
            finally:
                method(fg, 2)()
            if hr < 0 or not p:
                raise RuntimeError(f"madVR gaf geen beeld (0x{hr & 0xFFFFFFFF:08X})")
            if how != (50, 0xBC) and how != getattr(self, "how_told", None):
                self.how_told = how
                self.log(f"DS: madVR gaf pas beeld op manier {how}")
            head = ctypes.string_at(p, 40)
            w, h, bpp = (int.from_bytes(head[i:j], "little", signed=True) for i, j in ((4, 8), (8, 12), (14, 16)))
            data = ctypes.string_at(p.value + 40, ((w * bpp // 8 + 3) & ~3) * abs(h))
            lf = ctypes.windll.kernel32.LocalFree
            lf.argtypes, lf.restype = [c_void_p], c_void_p
            lf(p)
        elif self.evr is not None:
            bih, bits, n, ts = (ctypes.c_ubyte * 40)(40), c_void_p(), DWORD(), c_longlong()
            hr = method(self.evr, 12, c_void_p, c_void_p, c_void_p, c_void_p)(byref(bih), byref(bits), byref(n), byref(ts))
            if hr < 0 or not bits:
                return None
            head, data = bytes(bih), ctypes.string_at(bits, n.value)
            ctypes.windll.ole32.CoTaskMemFree(bits)
        else:
            f, n = method(self.bv, 36, c_void_p, c_void_p), ctypes.c_long(0)          # IBasicVideo::GetCurrentImage
            if f(byref(n), None) < 0 or n.value < 100:
                return None
            buf = ctypes.create_string_buffer(n.value)
            if f(byref(n), buf) < 0:
                return None
            head, data = buf.raw[:40], buf.raw[40:]
        w, h = int.from_bytes(head[4:8], "little", signed=True), int.from_bytes(head[8:12], "little", signed=True)
        bpp = int.from_bytes(head[14:16], "little")
        stride = (w * bpp // 8 + 3) & ~3
        if w < 32 or abs(h) < 32 or bpp not in (24, 32) or len(data) < stride * abs(h):
            return None
        return data, w, h, bpp, stride

    def bars(self):
        """Zwarte balken in het huidige beeld, zie find_bars."""
        im = self.grab()
        if im is None:
            raise RuntimeError("beeld opvragen lukt niet")
        data, w, h, bpp, stride = im
        return find_bars(data, w, abs(h), bpp, stride)       # op de kop of niet maakt niet uit: links/rechts en boven/onder gelijk

    def aspect(self):
        """Beeldverhouding zoals bedoeld (SD-zenders hebben geen vierkante pixels)."""
        try:
            if self.evr is not None:
                a, b = (ctypes.c_long * 2)(), (ctypes.c_long * 2)()
                self.evr.GetNativeVideoSize(a, b)
                w, h = b[0], b[1]
            else:
                w, h = self.bv.QueryInterface(_com()["IBasicVideo2"]).GetPreferredAspectRatio()
            if w > 0 and h > 0 and 0.3 < w / h < 5:
                return w / h
        except Exception:
            pass
        w, h = self.video_size()
        return w / h

    def set_zoom(self, z):
        self.zoom = dict(z)
        self.layout()

    def layout(self):
        """Beeld in het venster plaatsen volgens de zoomstand, en de Superzoom-shader aan/uit zetten."""
        w, h = self.win
        try:
            va = self.aspect()
        except Exception:
            return                                      # beeldmaat nog niet bekend; poll() probeert het opnieuw
        z = self.zoom
        if z["mode"] == 1 and self.shaders is None:     # EVR kent geen shaders: gewoon normaal beeld
            z = {**z, "mode": 0}
        x, y, rw, rh = zoom_rect(w, h, va, z)
        sz = sz_params(w / h, va, z) if z["mode"] == 1 else None
        key = sz and (round(sz[0], 3), sz[1])
        if sz and self.renderer == "madvr" and self.by_size and (x, y, rw, rh) == (0, 0, w, h):
            key = ("maat", w, h)
            rw, rh = w + round((sz[0] - 1) * SZ_A_STEPS), h + round(sz[1] * SZ_C_STEPS)
        try:
            if self.evr is not None:                    # EVR: zelf uitsnijden wat buiten het venster valt
                l, t, r, b = max(x, 0), max(y, 0), min(x + rw, w), min(y + rh, h)
                src = (ctypes.c_float * 4)((l - x) / rw, (t - y) / rh, (r - x) / rw, (b - y) / rh)
                self.evr.SetVideoPosition(src, (ctypes.c_long * 4)(round(l), round(t), round(r), round(b)))
            else:
                at = (round(x), round(y), max(1, round(rw)), max(1, round(rh)), w, h)
                if at != self.put_at:                   # zelfde plek nog eens zetten laat het beeld ook opnieuw opbouwen
                    self.bv.SetDestinationPosition(*at[:4])
                    self.put_at = at
        except Exception as e:
            self.log(f"DS: beeld plaatsen: {e}")
        self.laid = (w, h, round(va, 4))
        if key == self.shader_key or self.shaders is None:
            return
        # Kort na elkaar (schuif, venster dat groter wordt): licht; settle() zet daarna de scherpe versie.
        now = time.time()
        self._put_shader(key, bool(self.light and key and key[0] != "maat" and self.shader_key and now - self.shader_t < 0.6))

    def settle(self):
        """Schuif staat stil: van de lichte naar de scherpe Superzoom. Venster staat stil: beeld opnieuw passend maken."""
        if self.place_t and time.time() - self.place_t > 0.12:
            self.place_t = 0.0
            self.layout()
        if self.shader_light and time.time() - self.shader_t > 0.5:
            self._put_shader(self.shader_key, False)

    def _put_shader(self, key, light):
        t = time.perf_counter()
        self.shader_light, self.shader_t = light, time.time()
        try:
            if self.renderer == "madvr":
                self.shaders.ClearPixelShaders(1)
                if key:
                    self.shaders.AddPixelShader(sz_code(key, light, False), b"ps_3_0", 1, None)
            else:
                self.shaders.Flt_SetBool(b"cmd_clearPostScaleShaders", True)
                if key:
                    code = sz_code(key, light, True)
                    name = "Superzoom".encode("utf-16-le")
                    buf = b"NAME" + len(name).to_bytes(4, "little") + name + b"CODE" + len(code).to_bytes(4, "little") + code
                    self.shaders.Flt_SetBin(b"cmd_addPostScaleShader", ctypes.cast(ctypes.create_string_buffer(buf), c_void_p),
                                            len(buf))
            self.shader_key = key
            self.log(f"DS: Superzoom {'aan ' + str(key) if key else 'uit'}{' (licht)' if light else ''} "
                     f"in {(time.perf_counter() - t) * 1000:.0f} ms")
        except Exception as e:
            self.shader_key = key                       # niet eindeloos opnieuw proberen
            self.log(f"DS: Superzoom-shader mislukt ({e})")

    def drawn(self):
        """Aantal beelden dat de weergave echt getekend heeft, of None als dat niet te vragen is."""
        try:
            if getattr(self, "_qual", None) is None:
                self._qual = self.rend.QueryInterface(_com()["IQualProp"])
            return int(self._qual.get_FramesDrawn())
        except Exception:
            return None

    def diag(self, when):
        """Waar staat het madVR-venster? (voor 'geen beeld'-gevallen)"""
        try:
            user32 = ctypes.windll.user32
            parts = []
            if self.vw is not None:
                try:
                    parts.append(f"vw {self.vw.GetWindowPosition()} zichtbaar={self.vw.Visible}")
                except Exception as e:
                    parts.append(f"vw ? ({e})")
            try:
                parts.append("bron %dx%d" % self.video_size())
            except Exception:
                parts.append("bron ?")
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            pid = os.getpid()

            class RECT(Structure):
                _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

            def cb(h, _):
                p = DWORD()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(h), byref(p))
                if p.value == pid:
                    r = RECT()
                    user32.GetWindowRect(ctypes.c_void_p(h), byref(r))
                    cls = ctypes.create_unicode_buffer(64)
                    user32.GetClassNameW(ctypes.c_void_p(h), cls, 64)
                    parts.append(f"venster {cls.value} {r.r - r.l}x{r.b - r.t} zichtbaar={bool(user32.IsWindowVisible(ctypes.c_void_p(h)))}")
                return True
            user32.EnumChildWindows(ctypes.c_void_p(self.owner), WNDENUMPROC(cb), None)
            self.log(f"DS: {when}: " + " · ".join(parts))
        except Exception as e:
            self.log(f"DS: diag mislukt ({e})")

    def _make(self, clsid, name, required=False):
        X = _com()
        cc = X["comtypes"]
        try:
            return cc.CoCreateInstance(X["GUID"](clsid), interface=X["IBaseFilter"], clsctx=cc.CLSCTX_INPROC_SERVER)
        except Exception as e:
            if required:
                raise RuntimeError(f"{name} ontbreekt (installeer het K-Lite Codec Pack): {e}")
            self.log(f"DS: {name} niet beschikbaar ({e})")
            return None

    def filter_names(self):
        X = _com()
        names = []
        en = self.graph.EnumFilters()
        while True:
            f, n = en.Next(1)
            if not n:
                break
            info = X["FILTER_INFO"]()
            f.QueryFilterInfo(byref(info))
            if info.pGraph:
                ctypes.cast(info.pGraph, POINTER(X["IUnknown"]))   # extra referentie weer vrijgeven
            names.append(info.achName)
        return names

    def place(self, x, y, w, h):
        w, h = max(1, int(w)), max(1, int(h))
        self.win = (w, h)
        try:
            if self.evr is not None:
                ctypes.windll.user32.MoveWindow(c_void_p(self.evr_hwnd), int(x), int(y), w, h, True)
            elif self.vw is not None:
                self.vw.SetWindowPosition(int(x), int(y), w, h)
        except Exception:
            pass
        if self.shader_key and self.shader_key[0] == "maat":
            self.place_t = time.time()                  # venster wordt versleept/vergroot: pas bij rust (settle)
        else:
            self.layout()
        if self.evr is not None:
            try:
                self.evr.RepaintVideo()
            except Exception:
                pass                                    # mag pas na het eerste beeld

    def close(self):
        for step, fn in (("stoppen", lambda: self.mc.Stop()), ("verbergen", lambda: setattr(self.vw, "Visible", 0)),
                         ("losmaken", lambda: setattr(self.vw, "Owner", 0))):
            STEP[0] = step                          # blijft madVR hier hangen, dan staat in het logboek waarbij
            try:
                fn()
            except Exception:
                pass
        if self.tap is not None:
            r = self.tap.loud.report()
            if r and (self.tap.loud.norm or self.tap.loud.night):
                self.log(f"DS: geluid gemiddeld {r[0]:.0f} dB, na aanpassen {r[1]:.0f} dB")
            if self.tap.delay:
                self.log(f"DS: geluid {self.tap.delay / 1e4:+.0f} ms, {self.tap.skipped} blokjes overgeslagen, {self.tap.errors} fouten")
            self.tap.close()
        self.tap = self.sound_dev = None
        STEP[0] = "opruimen"
        self.mc = self.ev = self.ms = self.audio = self.bv = self.ss = self.vw = self.src = self.graph = None
        self.evr = self.shaders = self.cmd = self._qual = self.rend = None
        gc.collect()
        if self.evr_hwnd:
            ctypes.windll.user32.DestroyWindow(c_void_p(self.evr_hwnd))
            self.evr_hwnd = None
        STEP[0] = ""

    # ---- sporen (LAV Splitter: IAMStreamSelect, namen beginnen met "V:", "A:" of "S:")
    def tracks(self):
        out = []
        if self.ss is None:
            return out
        try:
            n = self.ss.Count()
        except Exception:
            return out
        ids = {"video": 0, "audio": 0, "sub": 0}
        for i in range(n):
            flags, lcid, group = DWORD(), DWORD(), DWORD()
            name = ctypes.c_wchar_p()
            try:
                self.ss.Info(i, None, byref(flags), byref(lcid), byref(group), byref(name), None, None)
            except Exception:
                continue
            text = name.value or ""
            if name.value is not None:
                ctypes.windll.ole32.CoTaskMemFree(ctypes.cast(name, c_void_p))
            kind = {"V": "video", "A": "audio"}.get(text[:1]) if text[1:2] == ":" else None
            if kind is None:
                continue                                  # bv. 'edities' of de splitter-groep zelf
            ids[kind] += 1
            label = text[2:].strip()
            lang = ""
            if "[" in label and "]" in label:
                lang = label[label.rfind("[") + 1:label.rfind("]")]
            out.append({"id": ids[kind], "type": kind, "selected": bool(flags.value & 1), "title": label,
                        "lang": lang, "codec": "", "ss_index": i})
        return out

    def select(self, kind, tid, tracks):
        if self.ss is None:
            return
        for t in tracks:
            if t["type"] == kind and t["id"] == tid:
                try:
                    self.ss.Enable(t["ss_index"], 1)
                except Exception as e:
                    self.log(f"DS: spoor kiezen mislukt ({e})")


class Refill:
    """Live loopt de buffer leeg (provider levert te traag, of de klok van de geluidskaart loopt iets sneller dan die van de zender):
    zonder ingrijpen blijft het beeld dan haperen, want elk beeld komt net te laat. Dus: één keer even stilzetten tot er weer
    een voorraadje is. feed() geeft 'stop' (nu stilzetten), 'door' (weer spelen) of None."""
    LOW, MOST = 0.15, 9.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.low, self.since, self.last, self.want, self.hist = 0, 0.0, 0.0, 3.0, []

    def came(self, now):
        """(zoveel s geleden, zoveel s tv sindsdien binnengekomen)"""
        return (now - self.hist[0][0], self.hist[-1][1] - self.hist[0][1]) if self.hist else (0.0, 0.0)

    def feed(self, now, margin, end, done, paused):
        if not self.hist or now - self.hist[-1][0] >= 1:
            self.hist = [h for h in self.hist if now - h[0] < 20] + [(now, end)]
        if self.since:
            if margin >= self.want or done or now - self.since > self.MOST:
                self.since, self.low, self.last = 0.0, 0, now
                return "door"
            return None
        self.low = self.low + 1 if margin < self.LOW and not done and not paused else 0
        if self.low < 2:
            return None
        self.want = min(8.0, self.want + 2.0) if self.last and now - self.last < 120 else 3.0       # gauw weer leeg: meer voorraad
        self.since = now
        return "stop"


class _Engine:
    """Draait in het aparte speler-proces (dshost.py): voert opdrachten uit en meldt de stand terug."""

    def __init__(self, owner, send, log):
        self.owner, self.send, self.log = owner, send, log
        self.g = None
        self.size = (0, 0, 1, 1)
        self.state = {"idle-active": True, "pause": False, "volume": 100, "mute": False, "speed": 1.0}
        self.opts = {}
        self._sent = {}
        self._last_pos, self._last_pos_t, self._tracks_t = None, time.time(), 0
        import tsrelay
        self.relay = tsrelay.Relay(log)
        self.renderer = "madvr"
        self.zoom = dict(ZOOM0)
        self._local = None
        self.rec, self.rec_path, self.rec_url, self._cur = None, "", None, (None,)     # opname: tsrelay.Writer, bestand, zender
        self._bars, self._bars_t, self._bars_n = BarWatch(), 0.0, 0
        self.refill, self._lag_t = Refill(), 0.0
        self._level_t = 0.0
        self.sound = {}                             # geluidsapparaat, gelijk volume, nachtmodus, vertraging
        self.hdr_kind = ""
        self.hdr_on, self._hdr_ev, self._hdr_asked, self._hdr_at = False, threading.Event(), False, 0.0
        self.abort = lambda: False       # host_main zet hier: 'er staat al een nieuwere zender klaar'

    def set(self, **kw):
        self.state.update(kw)

    def flush(self):
        diff = {k: v for k, v in self.state.items() if self._sent.get(k, "\0") != v}
        if diff:
            self._sent.update(diff)
            self.send({"state": diff})

    # ---- opnemen
    def record(self, path, ago=None):
        """Opname starten (path) of stoppen (""). ago: zoveel seconden vóór live beginnen; None = vanaf wat je nu ziet."""
        if self.rec is not None:
            self.rec.stop()
        old, self.rec, self.rec_path = self.rec, None, path or ""
        self.rec_url = None
        self.set(**{"ds-rec-error": "", "ds-rec-from": None})
        if path:
            self._rec_start(ago, old)

    def _rec_start(self, ago=None, after=None):
        lv = self.relay.item
        if self.g is None or lv is None:
            return                                   # begint zodra de zender open is
        url, self.rec_url = self.rec_url, self._cur[0]
        if url not in (None, self.rec_url):          # er is iets anders gestart: nooit twee zenders in één opname
            self.rec, self.rec_path = None, ""
            self.set(**{"ds-rec-error": "er werd iets anders gestart"})
            return
        t, r = None, lv.range() if hasattr(lv, "range") else None
        if r is not None:
            now = self.state.get("time-pos")
            t = max(r[0], r[1] - ago if ago is not None else r[1] if now is None else now)
        self.rec = lv.record(self.rec_path, t, after) if hasattr(lv, "record") else None
        if self.rec is None:
            self.set(**{"ds-rec-error": "deze zender kan niet via de speler worden opgenomen (geen gewone tv-stream)"})
        else:
            self.set(**{"ds-rec-from": round(r[1] - t, 1) if r else 0.0})
            self.log(f"DS: opname gestart, {r[1] - t if r else 0:.0f} s terug")

    # ---- HDR van Windows alvast goed zetten, vóór het beeld er is
    def hdr_hint(self, seq, kind):
        """De kop van de film vertelt al of het HDR is: ZoomTV zet Windows om terwijl LAV nog aan het openen is."""
        # Uit de stream zelf: geldt voor de hele film/zender. "sdr?" = de film zegt niets: Windows alvast op gewoon beeld (anders gebeurde dat
        # pas na 15 s, en dan stonden beide schermen 5 s stil, 25-12-2026 15:50), maar blijkt het toch HDR, dan mag dat nog.
        self.hdr_kind = {"sdr": "bt.1886", "sdr?": ""}.get(kind, kind)
        self.log(f"DS: beeldtype uit de stream: {'niet opgegeven, waarschijnlijk gewoon' if kind == 'sdr?' else kind}")
        if kind == "sdr" and not self.hdr_on:
            return
        self._hdr_ev.clear()
        self._hdr_asked = True
        self.send({"hdr": [seq, kind]})

    def hdr_done(self, on, changed):
        """(leesthread) Windows staat goed."""
        self.hdr_on = bool(on)
        if changed:
            self._hdr_at = time.time()
        self._hdr_ev.set()

    def _hdr_wait(self):
        if self._hdr_asked:
            self._hdr_asked = False
            t = time.time()
            self._hdr_ev.wait(12)                   # het andere scherm moet soms eerst loslaten
            time.sleep(max(0.0, min(0.6, self._hdr_at + 0.6 - time.time())))      # monitor even laten omschakelen
            self.log(f"DS: HDR van Windows vooraf goedgezet, extra wachten {time.time() - t:.1f} s")

    # ---- zwarte balken
    def _check_bars(self):
        """Zoomstand 'zwarte balken weghalen': geregeld kijken. Zie BarWatch."""
        now = time.time()
        if self.zoom.get("mode") != BARS_MODE or self.state.get("pause") or now < self._bars_t or self.g is None:
            return
        if self.g.evr is not None and any(self.zoom.get("bars") or ()):
            return                                   # EVR toont dan alleen nog het uitgesneden stuk: niets meer te meten
        t = time.perf_counter()
        try:
            b = self.g.bars()
        except Exception as e:
            self._bars_n += 1
            self._bars_t = now + (1.5 if self._bars_n < 5 else 30)
            if self._bars_n == 5:                    # net na het openen lukt het soms nog niet
                self.log(f"DS: zwarte balken (poging {self._bars_n}): {e}")
            if self._bars_n >= 5:
                self.set(**{"ds-bars": "fout"})
            return
        took = time.perf_counter() - t
        self._bars_t = now + (1.0 if self._bars.n < 4 else max(3.0, took * 20))
        if self._bars.feed(b):
            new = self._bars.bars()
            self.zoom["bars"] = new
            self.g.set_zoom(self.zoom)
            self.log(f"DS: zwarte balken links/rechts {new[0] * 100:.1f}%, boven/onder {new[1] * 100:.1f}%, "
                     f"kijken duurde {took * 1000:.0f} ms")
        if self._bars.n >= 4 or any(self._bars.now):
            self.set(**{"ds-bars": list(self._bars.bars())})

    def _reset_bars(self):
        self._bars, self._bars_t, self._bars_n = BarWatch(), time.time() + 1.0, 0
        self.zoom.pop("bars", None)
        self.set(**{"ds-bars": None})

    # ---- live: pauzeren en terugspoelen
    def live(self):
        """De live-buffer als er een gewone live zender speelt, anders None."""
        it = self.relay.item
        return it if getattr(it, "index", None) is not None else None

    def reopen(self, t=None):
        """Zelfde zender/film opnieuw in beeld zetten vanaf t, zonder de provider opnieuw te bellen."""
        if self._local is None:
            return
        lv, paused = self.live(), bool(self.state.get("pause"))
        if lv is not None:
            if not lv.seek(self.state.get("time-pos") or 0 if t is None else t):
                return
        elif t is None:
            t = self.state.get("time-pos") if self.g is None or self.g.seekable else None
        if self.g is not None:
            self.g.close()
            self.g = None
        try:
            self.g = _Graph(self._local, self.owner, self.size, self.log, self.renderer, self.zoom, sound=self.sound)
        except Exception as e:
            self.log(f"DS: opnieuw openen mislukt: {e}")
            self.close()
            return
        self._started(paused)
        if lv is not None:
            self.set(**{"time-pos": lv.play_t})
        elif t:
            self.cmd(("seek", str(t), "absolute"))

    def suspend(self):
        """Beeld even loslaten (Windows gaat HDR aan- of uitzetten); de provider blijft gewoon doorlopen."""
        if self.g is not None:
            self._resume_t = self.state.get("time-pos")
            self.set(**{"ds-opening": True, "paused-for-cache": False})
            self.g.close()
            self.g = None
            self._suspended = True
        self.set(**{"ds-suspended": True})

    def resume(self):
        if getattr(self, "_suspended", False):
            self._suspended = False
            self.reopen(self._resume_t)
            self.set(**{"ds-opening": False})
        self.set(**{"ds-suspended": False})

    def close(self):
        self._local, self._suspended = None, False
        self._reset_bars()
        if self.rec is not None:
            self.rec.stop()                          # schrijft zelf nog weg wat er al binnen was
        self.relay.close()               # eerst de provider los (1 verbinding), dan pas de graaf stoppen
        if self.g is not None:
            self.g.close()
            self.g = None
        self.set(**{"idle-active": True, "core-idle": True, "time-pos": None, "duration": None,
                    "paused-for-cache": False, "track-list": [], "video-params": None,
                    "demuxer-cache-state": None, "demuxer-cache-duration": None, "ds-suspended": False})

    def do(self, job):
        kind = job[0]
        if kind == "load":
            self.close()
            if job[1]:
                # Tijdens het openen (kan bij films 10-25 s duren) NIET als 'gestopt' melden: anders denkt ZoomTV
                # dat het mislukt is en begint het opnieuw - en dat steeds weer (fouten.log 24-12: 'komt niet op gang').
                self.set(**{"idle-active": False, "core-idle": True, "ds-opening": True})
                self.flush()
                self.open(*job[1:4])
                self.set(**{"ds-opening": False})
        elif kind == "renderer":
            if job[1] in RENDERERS and job[1] != self.renderer:
                self.renderer = job[1]
                if self.g is not None:
                    self.reopen()
        elif kind == "sound":
            self.set_sound(job[1])
        elif kind == "sound-list":
            self.sound_list()
        elif kind == "suspend":
            self.suspend()
        elif kind == "resume":
            self.resume()
        elif kind == "proef" and self.g is not None:     # tests/schuiftest.py
            self.g.light = bool(job[1])
            self.g.by_size = job[1] == 2
            if len(job) > 2:
                self.g.shaders.ClearPixelShaders(1)
                self.g.shaders.AddPixelShader(job[2].encode(), b"ps_3_0", 1, None)
                self.g.bv.SetDestinationPosition(*job[3])
        elif kind == "record":
            self.record(*job[1:3])
        elif kind == "zoom":
            if (job[1].get("mode") == BARS_MODE) != (self.zoom.get("mode") == BARS_MODE):
                self._reset_bars()
            self.zoom.update(job[1])
            if self.g is not None:
                self.g.set_zoom(self.zoom)
        elif kind == "warm":
            import tsrelay
            tsrelay.DNS.warm(job[1])
        elif kind == "place":
            self.size = tuple(job[1:5])
            if self.g is not None:
                self.g.place(*self.size)
        elif kind == "set":
            self.opts[job[1]] = job[2]
            self.apply(job[1], job[2])
        elif kind == "cmd":
            self.cmd(job[1:])
        elif kind == "madvr-key":
            self.madvr_key(int(job[1]), bool(job[2]) if len(job) > 2 else False)
        self.flush()

    def set_sound(self, new):
        old, self.sound = self.sound, dict(new)
        if self.g is None or old == new:
            return
        tap = self.g.tap
        if tap is not None and all(old.get(k) == new.get(k) for k in ("dev", "delay")):
            tap.set(new)                            # alleen gelijk volume of nachtmodus: gaat zonder onderbreking
        else:
            self.reopen()

    def sound_list(self):
        try:
            import dsaudio
            self.set(**{"audio-device-list": [{"name": "ds/" + n, "description": n} for n in dsaudio.devices(_com())]})
        except Exception as e:
            self.log(f"DS: geluidsapparaten opvragen lukt niet: {e!r}")

    def madvr_key(self, vk, ctrl):
        """Toets aan madVR geven via zijn eigen opdracht 'keyPress' (Ctrl+J = madVR-gegevens aan/uit)."""
        if self.g is None or self.g.cmd is None:
            return
        self.g.cmd.SendCommandInt(b"keyPress", vk | (0x100 << 8 if ctrl else 0))    # bytes: toets, shift, ctrl, alt
        self.log("DS: toets naar madVR gestuurd")

    def open(self, url, ua=None, seq=0):
        self._cur = (url, ua, seq)
        self.set(**{"idle-active": False, "core-idle": True, "eof-reached": False})
        for attempt in range(2):
            t0 = time.time()
            import dssubs
            subs = dssubs.MkvSubs(lambda tl: self.send({"subtracks": [seq, tl]}),
                                  lambda c: self.send({"cues": [seq, c]}), self.log)
            subs.on_image = lambda num, t, data: self.send({"pgs": [seq, num, t, base64.b64encode(data).decode("ascii")]})
            subs.on_live = lambda num, t, x: self.send({"live": [seq, num, t, _pack(x)]})
            subs.on_page = lambda p: self.send({"ttx": [seq, p.num, p.sub, p.nat, base64.b64encode(p.raw()).decode("ascii"),
                                                        [[r, c, ch] for (r, c), ch in p.extra.items()], p.links]})
            subs.on_hdr = lambda kind: self.hdr_hint(seq, kind)
            self._hdr_asked, self.hdr_kind = False, ""
            if os.path.isfile(url) and not os.environ.get("ZOOMTVDS_TEST_LAAT"):      # bestand op de pc: zelf in de kop kijken
                try:
                    with open(url, "rb") as f:
                        subs.reader(0).feed(f.read(4_000_000))
                except OSError:
                    pass
            local, video = self.relay.open(url, ua or "VLC/3.0.21 LibVLC/3.0.21", self.abort, subs)
            try:
                if local is None:
                    raise RuntimeError("overgeslagen" if self.abort() else "geen stream")
                lv = self.live()
                kind = (lv.hdr_kind() or "sdr?") if lv is not None else None
                if kind:
                    self.hdr_hint(seq, kind)
                self.g = _Graph(local, self.owner, self.size, self.log, self.renderer, self.zoom, self._hdr_wait, self.sound)
            except Exception as e:
                self.log(f"DS: openen mislukt: {e}")
                self.relay.close()
                self.g = None
                self.set(**{"idle-active": True})
                return
            if self.g.has_video or not video or attempt:
                break
            self.log("DS: LAV vond geen beeldspoor, nog een keer openen")
            self.relay.close()
            self.g.close()
            self.g = None
        self.log(f"DS: totaal {time.time() - t0:.1f} s, weergave {self.g.renderer}")
        self._local = local
        if self.rec_path:                            # opname loopt door (opnieuw verbonden) of wachtte op de zender
            self._rec_start(after=self.rec)
        self._started(self.opts.get("pause") in (True, "yes", "True"))

    def _started(self, paused):
        self.set(**{"current-vo": RENDERERS.get(self.g.renderer, ("", "geen"))[1]})
        self.apply("volume", self.state.get("volume", 100))
        self.refill.reset()
        self._lag_t = time.time() + 30
        self.g.mc.Run()
        self.set(**{"seekable": self.g.seekable, "pause": False})
        self._diag_at = time.time() + 3
        self._last_pos, self._last_pos_t = None, time.time()
        self.refresh_tracks()
        if paused:
            self.apply("pause", True)

    def apply(self, name, value):
        g = self.g
        on = value in (True, "yes", "1", 1, "True", "true")
        if name == "pause":
            self.set(pause=on)
            self.refill.since, self.refill.low = 0.0, 0
            if g is not None:
                (g.mc.Pause if on else g.mc.Run)()
        elif name in ("volume", "mute"):
            if name == "volume":
                try:
                    self.set(volume=float(value))
                except (TypeError, ValueError):
                    return
            else:
                self.set(mute=on)
            if g is not None and g.audio is not None:
                v = 0 if self.state.get("mute") else max(0.0, float(self.state.get("volume") or 0))
                db100 = -10000 if v <= 0.5 else int(max(-10000, min(0, 2000 * math.log10(min(v, 100) / 100))))
                try:
                    g.audio.Volume = db100
                except Exception:
                    pass
        elif name == "ds-refill":                    # alleen voor tests/hapertest.py
            self.refill.LOW = Refill.LOW if on else -1e9
        elif name == "speed":
            try:
                sp = float(value)
                self.set(speed=sp)
                if g is not None:
                    g.ms.SetRate(sp)
            except Exception:
                pass
        elif name in ("aid", "vid") and g is not None:
            kind = {"aid": "audio", "vid": "video"}[name]
            try:
                tid = int(value)
            except (TypeError, ValueError):
                return
            g.select(kind, tid, self.state.get("track-list") or [])
            self.refresh_tracks()

    def cmd(self, args):
        if not args:
            return
        name, rest = args[0], args[1:]
        g = self.g
        if name == "stop":
            self.close()
        elif name == "loadfile" and rest:
            self.do(("load", rest[0]))
        elif name == "set" and len(rest) >= 2:
            self.opts[rest[0]] = rest[1]
            self.apply(rest[0], rest[1])
        elif name == "cycle" and rest:
            if rest[0] in ("pause", "mute"):
                self.apply(rest[0], not self.state.get(rest[0]))
        elif name == "seek" and rest and g is not None and self.live() is not None:
            r = self.live().range()
            try:
                val = float(rest[0])
            except ValueError:
                return
            if r is None or (len(rest) > 1 and "percent" in rest[1]):
                return
            t = val if len(rest) > 1 and rest[1].startswith("absolute") else (self.state.get("time-pos") or 0) + val
            self.log(f"DS: springen in live, van {r[1] - (self.state.get('time-pos') or r[1]):.1f} naar {max(0.0, r[1] - t):.1f} s achter live")
            self.reopen(max(r[0], t))
        elif name == "seek" and rest and g is not None and g.seekable:
            try:
                val = float(rest[0])
            except ValueError:
                return
            mode = rest[1] if len(rest) > 1 else "relative"
            cur = self.state.get("time-pos") or 0
            dur = self.state.get("duration") or 0
            if mode.startswith("absolute-percent"):
                target = dur * val / 100.0
            elif mode.startswith("absolute"):
                target = val
            else:
                target = cur + val
            target = max(0.0, min(target, dur - 1 if dur else target))
            pos = c_longlong(int(target * 1e7))
            t0 = time.time()
            try:
                g.ms.SetPositions(byref(pos), AM_SEEKING_AbsolutePositioning, None, AM_SEEKING_NoPositioning)
                self.set(**{"time-pos": target})
                self._last_pos, self._last_pos_t = target, time.time()
                if time.time() - t0 > 1:
                    self.log(f"DS: springen naar {target:.0f} s duurde {time.time() - t0:.1f} s")
            except Exception as e:
                self.log(f"DS: springen mislukt ({e})")

    def refresh_tracks(self):
        g = self.g
        if g is None:
            return
        tl = g.tracks()
        sel = {k: next((t["id"] for t in tl if t["type"] == k and t["selected"]), None) for k in ("video", "audio")}
        vp, fps = None, None
        try:
            w, h = g.video_size()
            # Wat LAV aan madVR meldt verandert mee met de HDR-stand van Windows (24-12: aan-uit-aan-uit). Eenmaal HDR = HDR.
            if not self.hdr_kind and g.gamma() in ("pq", "hlg"):
                self.hdr_kind = g.gamma()
            vp = {"w": w, "h": h, "aspect": w / h, "gamma": self.hdr_kind or g.gamma()} if w and h else None
        except Exception:
            pass
        if g.bv is not None:
            try:
                tpf = float(g.bv.AvgTimePerFrame)
                fps = round(1.0 / tpf, 3) if tpf > 0 else None
            except Exception:
                pass
        vname = next((t["title"] for t in tl if t["type"] == "video" and t["selected"]), "")
        aname = next((t["title"] for t in tl if t["type"] == "audio" and t["selected"]), "")
        self.set(**{"track-list": tl, "vid": sel["video"], "aid": sel["audio"],
                    "video-params": vp, "audio-params": {"codec": aname} if aname else None, "container-fps": fps,
                    "video-codec-name": vname.split("(")[-1].split(",")[0].strip() if "(" in vname else None,
                    "audio-codec-name": _codec(aname)})

    def _refill(self, g, lv, pos):
        now, ready = time.time(), lv.index.ready()
        margin, rf, since = ready - pos, self.refill, self.refill.since
        do = rf.feed(now, margin, ready, lv.done, bool(self.state.get("pause")))
        if do == "stop":
            g.mc.Pause()
            ago, came = rf.came(now)
            self.log(f"DS: buffer leeg ({margin:.1f} s): even bijvullen tot {rf.want:.0f} s. "
                     f"In de laatste {ago:.0f} s kwam er {came:.1f} s tv binnen")
        elif do == "door":
            if not self.state.get("pause"):
                g.mc.Run()
            self.log(f"DS: bijgevuld in {now - since:.1f} s, voorraad {margin:.1f} s")
        if now > self._lag_t and not self.state.get("pause"):       # voor de diagnose: loopt de voorraad langzaam leeg?
            self._lag_t = now + 600
            self.log(f"DS: voorraad {margin:.1f} s (beeld {lv.index.now - pos:.1f} s)")

    STILL = 6.0                                      # zo lang geen nieuw beeld terwijl de tijd wel doorloopt = beeld vastgelopen

    def _check_still(self, g, now, pos, paused):
        """Loopt het beeld nog? madVR kan stil blijven staan terwijl geluid en klok gewoon doorlopen (25-12-2026: HDR op twee
        schermen). ZoomTV krijgt dan "still" en start de speler opnieuw."""
        if not _shown(self.owner):                   # in een menu: madVR tekent dan niet, en dat hoort zo
            self._still = None
            return
        n = g.drawn()
        self.set(**{"ds-drawn": n})
        st = getattr(self, "_still", None)
        if st is None or st[0] is not g or n is None or paused or pos is None or n != st[1] or self.refill.since:
            self._still = [g, n, now, pos]
            return
        if now - st[2] > self.STILL and pos - st[3] > self.STILL * 0.7 and n > 100:      # radio met een stilstaand plaatje: nooit
            self.log(f"DS: beeld staat {now - st[2]:.0f} s stil terwijl de film doorloopt ({n} beelden getekend, {self.renderer})")
            g.diag("beeld stil")
            self._still = None
            self.send({"still": self.renderer})

    def poll(self):
        g = self.g
        if g is None:
            self.flush()
            return
        while True:
            try:
                code, p1, p2 = g.ev.GetEvent(0)
            except Exception:
                break
            try:
                g.ev.FreeEventParams(code, p1, p2)
            except Exception:
                pass
            if code == EC_COMPLETE:
                self.log("DS: einde bereikt")
                self.set(**{"eof-reached": True})
                self.close()
                self.flush()
                return
            if code in (EC_ERRORABORT, EC_USERABORT):
                self.log(f"DS: afspelen afgebroken (code {code}, 0x{int(p1) & 0xFFFFFFFF:08X})")
                self.close()
                self.flush()
                return
        try:
            pos = g.ms.GetCurrentPosition() / 1e7
        except Exception:
            pos = None
        g.settle()
        self._check_bars()
        if self.rec is not None and self.rec.error:
            self.set(**{"ds-rec-error": self.rec.error})
            self.rec, self.rec_path = None, ""
        dur, lv = None, self.live()
        if lv is not None:
            r = lv.range()
            if pos is not None:
                pos += lv.play_t
            if r is not None:
                lv.lag = r[1] - (pos or r[1])
                if pos is not None:
                    self._refill(g, lv, pos)
                self.set(**{"demuxer-cache-state": {"seekable-ranges": [{"start": round(r[0], 1), "end": round(r[1], 1)}],
                                                    "underrun": False, "eof": lv.done},
                            "demuxer-cache-duration": round(max(0.0, r[1] - (pos or 0)), 1)})
                if self.state.get("pause") and pos is not None and pos < r[0] + 5 and r[0] > 0:
                    self.log("DS: buffer vol tijdens pauze, weer verder afspelen")
                    self.apply("pause", False)
        elif g.seekable:
            try:
                d = g.ms.GetDuration() / 1e7
                dur = d if d > 0 else None
            except Exception:
                pass
        now = time.time()
        self.set(**{"ds-beat": int(now)})               # zo ziet ZoomTV of de speler nog bezig is (bv. met springen)
        paused = bool(self.state.get("pause"))
        if pos is not None and pos != self._last_pos:
            self._last_pos, self._last_pos_t = pos, now
        tap = g.tap
        if tap is not None and now - self._level_t > 2 and (tap.loud.norm or tap.loud.night):
            self._level_t = now
            r = tap.loud.report(False)
            if r:
                self.set(**{"audio-level": [round(r[0], 1), round(r[1], 1)]})
        self._check_still(g, now, pos, paused)
        stalled = bool(self.refill.since) or not paused and pos is not None and now - self._last_pos_t > 1.5
        self.set(**{"time-pos": pos, "duration": dur, "core-idle": paused or stalled, "paused-for-cache": stalled})
        try:                                             # beeldmaat (net) bekend of veranderd: opnieuw plaatsen
            if not g.place_t and getattr(g, "laid", None) != (*g.win, round(g.aspect(), 4)):
                g.layout()
        except Exception:
            pass
        if getattr(self, "_diag_at", 0) and now > self._diag_at:
            self._diag_at = 0
            g.diag(f"3 s na start (venster {self.size})")
            try:                                         # zien wij HDR maar madVR niet, dan kloppen de kleuren niet
                if self.hdr_kind in ("pq", "hlg") and g.gamma() not in ("pq", "hlg"):
                    self.log(f"DS: let op, HDR volgens het bestand ({self.hdr_kind}), maar de weergave krijgt {g.gamma() or 'niets'}")
            except Exception:
                pass
        if not self.state.get("track-list") or now - self._tracks_t > 5:
            self._tracks_t = now
            self.refresh_tracks()
        self.flush()


def _undo_lav_setting():
    """ZoomTV DS zette op 24-12-2026 een LAV-registerwaarde die niets deed: weer weghalen."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\LAV\Splitter", 0, winreg.KEY_ALL_ACCESS) as k:
            if winreg.QueryValueEx(k, "NetworkStreamAnalysisDuration")[0] == 5000:
                winreg.DeleteValue(k, "NetworkStreamAnalysisDuration")
    except OSError:
        pass


def check():
    """Voor de bouwcontrole: zijn de DirectShow-koppelingen en filters te maken? -> regels tekst"""
    import comtypes
    import tsrelay
    comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
    X = _com()
    out = []
    for name, clsid, iface in [("FilterGraph", CLSID_FilterGraph, "IGraphBuilder")] + [
            (n, c, "IBaseFilter") for n, c in (("LAV Splitter", CLSID_LAVSplitterSource), ("LAV Video", CLSID_LAVVideo),
                                               ("LAV Audio", CLSID_LAVAudio), ("madVR", CLSID_madVR), ("MPC Video Renderer", CLSID_MPCVR))]:
        try:
            comtypes.CoCreateInstance(X["GUID"](clsid), interface=X[iface], clsctx=comtypes.CLSCTX_INPROC_SERVER)
            out.append(f"{name}: goed")
        except Exception as e:
            out.append(f"{name}: ONTBREEKT ({e})")
    try:
        import dsaudio
        comtypes.CoCreateInstance(X["GUID"](dsaudio.CLSID_Grabber), interface=X["IBaseFilter"], clsctx=comtypes.CLSCTX_INPROC_SERVER)
        out.append(f"geluid aanpassen: goed ({len(dsaudio.devices(X))} apparaten)")
    except Exception as e:
        out.append(f"geluid aanpassen: ONTBREEKT ({e!r})")
    out.append(f"doorgeefluik: goed ({len(tsrelay.__name__)})")
    try:
        import vangnet
        tm = vangnet.WakeTimer()
        tm.set(time.time() + 3600)
        out.append("pc wekken: goed" if tm.ok else "pc wekken: NIET MOGELIJK op deze pc")
        tm.set(None)
    except Exception as e:
        out.append(f"pc wekken: ONTBREEKT ({e!r})")
    out.append(_check_pulse())
    return out


def _check_pulse():
    """Een echte speler starten (zonder beeld) en kijken of zijn levensteken klopt: de hoofdlus moet blijven lopen."""
    import json
    import subprocess
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [sys.executable] + ([] if getattr(sys, "frozen", False) else [os.path.join(here, "dshost.py")])
    p = subprocess.Popen(cmd + ["0"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         creationflags=0x08000000 if os.name == "nt" else 0)
    stop = threading.Timer(25, p.kill)
    stop.start()
    got, ready = [], False
    try:
        for line in p.stdout:
            d = json.loads(line)
            ready = ready or "ready" in d
            if ready and "pulse" in d:
                got.append(d["pulse"][0])
                if len(got) >= 6:
                    break
        p.stdin.write(b'["quit"]\n')
        p.stdin.flush()
        p.wait(8)
    except Exception as e:
        return f"levensteken: ONTBREEKT ({e!r})"
    finally:
        stop.cancel()
        if p.poll() is None:
            p.kill()
    return "levensteken: goed" if len(got) >= 6 and max(got[2:]) <= 1 else f"levensteken: ONTBREEKT ({got})"


def host_main(owner):
    """Startpunt van het speler-proces. Eén thread doet alles: Windows-berichten (GetMessage, zonder Python-slot,
    dus het madVR-venster reageert altijd) en de opdrachten van ZoomTV DS (via stdin, gewekt met WM_APP).

    Waarom een apart proces: in hetzelfde proces als het venster kon ZoomTV vastlopen. Het hoofdvenster wachtte
    (met het Python-slot, de GIL) op het madVR-venster, en de speler-thread had dat slot nodig om te antwoorden."""
    import json
    import sys
    import comtypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))      # per scherm, net als Qt
    except Exception:
        pass
    comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
    WM_APP, WM_TIMER = 0x8000, 0x0113
    msg = ctypes.wintypes.MSG()
    user32.PeekMessageW(byref(msg), None, 0, 0, 0)                     # berichtenwachtrij aanmaken
    tid = kernel32.GetCurrentThreadId()
    out = sys.stdout.buffer if sys.stdout is not None else os.fdopen(1, "wb")
    inp = sys.stdin.buffer if sys.stdin is not None else os.fdopen(0, "rb")
    wlock = threading.Lock()

    def send(obj):
        data = (json.dumps(obj) + "\n").encode("utf-8")
        with wlock:
            try:
                out.write(data)
                out.flush()
            except Exception:
                pass

    def log(text):
        send({"log": text})

    pulse = Pulse(send)
    pulse.job = "start"
    pulse.start()
    jobs = queue.Queue()

    def reader():
        for line in inp:
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if j and j[0] == "hdr-state":            # zo staat Windows nu, vóór het openen
                eng.hdr_on = bool(j[1])
                continue
            if j and j[0] == "hdr-done":             # meteen: de speler kan hier op staan te wachten
                eng.hdr_done(*j[1:3])
                continue
            jobs.put(j)
            user32.PostThreadMessageW(tid, WM_APP, 0, 0)
        jobs.put(["quit"])
        user32.PostThreadMessageW(tid, WM_APP, 0, 0)
    eng = _Engine(owner, send, log)
    threading.Thread(target=reader, daemon=True).start()
    try:
        _com()
    except Exception:
        log("DS: DirectShow niet beschikbaar:\n" + traceback.format_exc())
    _undo_lav_setting()
    eng.abort = lambda: any(j and (j[0] in ("load", "quit") or j[:2] == ["cmd", "stop"]) for j in list(jobs.queue))
    user32.SetTimer(None, 0, 200, None)
    send({"ready": True})
    pulse.job = ""
    while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        pulse.n += 1
        # Niet alleen bij WM_APP kijken: draait madVR/COM tijdens het afsluiten zijn eigen berichtenlus, dan gaat
        # zo'n wekbericht verloren en bleef de opdracht liggen ('na zappen gebeurt er niets'). De klok (200 ms)
        # vangt dat nu op.
        while not jobs.empty():
            batch = []
            while not jobs.empty():
                batch.append(jobs.get_nowait())
            # bij snel zappen: alleen de laatste zender echt openen
            loads = [i for i, j in enumerate(batch) if j and j[0] == "load"]
            # schuif van Superzoom of venster verslepen: alleen de laatste stand telt (elke stand = shader vertalen)
            last = {j[0]: i for i, j in enumerate(batch) if j and j[0] in ("zoom", "place")}
            jumps = [i for i, j in enumerate(batch) if j and j[:2] == ["cmd", "seek"] and j[3:4] and "absolute" in j[3]]
            for i, job in enumerate(batch):
                if not job or i != last.get(job[0], i) or (jumps and i in jumps[:-1]):
                    continue
                pulse.job, pulse.n = job[0], pulse.n + 1
                if job[0] == "quit":
                    rec = eng.rec
                    eng.close()
                    if rec is not None:
                        rec.join(20)                  # laatste stuk van de opname nog wegschrijven
                    return
                if job[0] == "load" and i != loads[-1]:
                    continue
                try:
                    eng.do(job)
                except Exception as e:
                    log(f"DS: {job[0]} mislukt: {e}\n{traceback.format_exc()}")
                pulse.job = ""
        if not msg.hWnd and msg.message == WM_TIMER:
            try:
                eng.poll()
            except Exception:
                pass
        else:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))


def _shown(hwnd):
    """Is dit venster echt te zien (dus niet verborgen achter een menu van ZoomTV)?"""
    try:
        return bool(ctypes.windll.user32.IsWindowVisible(c_void_p(hwnd)))
    except AttributeError:                           # geen Windows (tests)
        return True


STEP = [""]                                      # waar het afsluiten van de graaf nu mee bezig is


class Pulse:
    """Levensteken van het speler-proces: elke seconde (eigen thread) hoe lang de hoofdlus al stilstaat, en bij welke opdracht.
    Er wordt geteld in stappen, niet met de klok: na slaapstand van de pc telt de slaaptijd dus niet mee."""

    def __init__(self, send):
        self.send, self.n, self.job = send, 0, ""

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="levensteken").start()

    def _run(self):
        seen, still = -1, 0
        while True:
            time.sleep(1)
            still, seen = (still + 1 if self.n == seen else 0), self.n
            self.send({"pulse": [still, self.job], "step": STEP[0]})


class HangGuard:
    """Beslist of de speler vastzit. step() elke seconde aan de kant van ZoomTV; pulse() bij elk levensteken.
    SILENT s helemaal niets gehoord = bevroren. De hoofdlus mag lang bezig zijn met openen en sluiten (SLOW), anders maar kort."""
    SILENT, SLOW, QUICK = 8, 45, 15
    SLOW_JOBS = ("load", "renderer", "sound", "cmd", "quit", "start", "record", "set")

    def __init__(self):
        self.quiet, self.known, self.still, self.job = 0, False, 0, ""

    def pulse(self, still, job):
        self.quiet, self.known, self.still, self.job = 0, True, still, job

    def step(self, opening=False):
        """opening: er wordt net iets geopend (mag lang duren). -> '' of de reden"""
        if not self.known:                           # nog geen enkel levensteken (net gestart, of een oude speler)
            return ""
        self.quiet += 1
        if self.quiet >= self.SILENT:
            return f"{self.quiet} s geen teken van leven"
        if self.still >= (self.SLOW if opening or self.job in self.SLOW_JOBS else self.QUICK):
            return f"{self.still} s vast bij '{self.job or 'niets'}'"
        return ""


def _codec(title):
    """'Dutch (eac3, 48000 Hz, 5.1(side), 640 kb/s)' -> 'eac3' (stond als 'SIDE)' bij de technische gegevens)"""
    m = re.search(r"\(([^(),]+),", title)
    return m[1].strip() if m else None


def must_rescue(job, still, quiet, gui, hidden=0.0, step=""):
    """Moet de speler nu weg, ook als het venster van ZoomTV zelf niets meer doet? (25-12-2026 15:22: madVR liet het scherm niet
    los, het venster wachtte op madVR, en de bewaking zat in datzelfde venster.) Alles in seconden; gui = venster staat al stil, hidden = zo
    lang wacht het loslaten al terwijl het beeld verborgen is (menu): 3 van de 3 vastlopers waren zo, en normaal duurt loslaten 0,3 s."""
    if hidden >= 1.5:
        return f"madVR laat het scherm niet los (beeld verborgen, {hidden:.1f} s)"
    if step and still >= 4:                          # 25-12-2026 16:08: nieuwe film kiezen, en het sluiten van de vorige bleef hangen
        return f"het vorige beeld sluit niet ({still} s)"
    if job == "suspend" and still >= 3:
        return f"madVR laat het scherm niet los ({still} s)"
    if gui >= 8 and (still >= 8 or quiet >= 8):
        return f"venster staat {gui:.0f} s stil en de speler ook ('{job or 'niets'}')"
    return ""


class DSPlayer:
    """Vervanger van CachedPlayer (mpv) voor ZoomTV DS. De echte speler draait in een eigen proces (dshost.py);
    deze kant stuurt opdrachten en houdt de laatst gemelde stand bij. Lezen wacht dus nooit."""

    def __init__(self, video_widget, log=None, renderer="madvr", second=False):
        import json
        self._json, self.second = json, second
        self.video = video_widget
        self.log = log or (lambda *a: None)
        self._cache = {"idle-active": True, "pause": False, "volume": 100, "mute": False, "speed": 1.0,
                       "time-pos": None, "duration": None, "paused-for-cache": False, "seeking": False,
                       "core-idle": True, "eof-reached": False, "current-vo": "madVR", "current-ao": "DirectSound",
                       "hwdec-current": "LAV", "track-list": [], "vid": None, "aid": None, "sid": None,
                       "seekable": False, "mpv-version": "DirectShow (madVR + LAV)"}
        self._opts, self._recorded, self._sound = {}, False, {}
        self._guard, self._ending = HangGuard(), False
        self.duo, self._hid_t = False, 0.0          # duo: er draait nog een ZoomTV; _hid_t: wanneer het beeld het laatst verborgen was
        self._step, self._let_go = "", 0            # _let_go: sinds wanneer 'suspend' loopt met verborgen beeld
        self._gui_t = self._pulse_t = self._seen_t = time.time()      # laatste teken van leven: venster, speler, de redder zelf
        self._still, self._stills = None, []        # beeld stond stil; wanneer dat eerder gebeurde
        self.on_lost = None                         # on_lost(): speler onverwacht weg (gecrasht of vastgelopen); vanuit de leesthread
        self.on_text = None                         # on_text(tekst, ms): korte melding in beeld
        self.on_hdr, self.hdr_on = None, False      # on_hdr("pq"/"hlg"/"sdr"): beeldtype al bekend tijdens het openen
        self.rec_ago = 0.0                          # opname: zoveel s vóór live beginnen (None = vanaf wat je ziet)
        self._lock = threading.Lock()
        self._wlock = threading.Lock()
        self._proc = None
        self._host_cmd = None
        self._zoom = dict(ZOOM0)
        import dssubs
        import teletekst
        self.subs, self._seq, self._pos_t = dssubs.SubStore(), 0, 0.0
        self.ttx = teletekst.Pages()
        self._renderer = renderer if renderer in RENDERERS else "madvr"
        self._hwnd = int(video_widget.winId())
        self._size = (0, 0, 1, 1)
        self._start_host()
        self.geometry_changed()
        from PySide6.QtCore import QEvent, QObject

        class _Watch(QObject):
            def eventFilter(s, obj, e):
                if e.type() in (QEvent.Resize, QEvent.Show):
                    self.geometry_changed()
                return False
        self._watch = _Watch()
        video_widget.installEventFilter(self._watch)
        from PySide6.QtCore import QTimer
        self._guard_t = QTimer(video_widget)
        self._guard_t.setInterval(1000)
        self._guard_t.timeout.connect(self._guard_step)
        self._guard_t.start()
        threading.Thread(target=self._rescue, daemon=True, name="redder").start()

    def _rescue(self):
        """Eigen thread, los van het venster: zie must_rescue. Is de speler weg, dan komt ook het venster weer los."""
        while not self._ending:
            time.sleep(0.5)
            p, now = self._proc, time.time()
            if now - self._seen_t > 3:               # pc sliep: tellers opnieuw
                self._gui_t = self._pulse_t = now
                self._let_go = now if self._let_go else 0
            self._seen_t = now
            if p is None or p.poll() is not None or not self._guard.known:
                self._pulse_t = now
                continue
            wait = now - self._let_go if self._let_go and not self.cached("ds-suspended")[1] and not self._opts.get("stream-record") else 0
            why = must_rescue(self._guard.job, self._guard.still, now - self._pulse_t, now - self._gui_t, wait,
                              "" if self._opts.get("stream-record") else self._step)
            if why and not self._ending:
                self.log(f"DS: {why}{', bij ' + self._step if self._step else ''}: speler opnieuw starten")
                self._guard, self._let_go, self._step = HangGuard(), 0, ""
                try:
                    p.kill()
                except Exception as e:
                    self.log(f"DS: speler afbreken mislukt: {e}")

    def was_hidden(self):
        """Is (of was net nog) het beeld verborgen achter een menu?"""
        return not self.video.isVisible() or time.time() - self._hid_t < 3

    def _fresh_host(self):
        """Nieuwe film of zender vanuit een menu terwijl op het andere scherm ook iets speelt: het oude madVR sluit dan vaak niet (25-12-2026,
        elke keer raak). Niet op wachten: meteen een schone speler, dat kost nog geen seconde."""
        old = self._proc
        self.log("DS: vorige beeld was verborgen en het andere scherm speelt ook: nieuwe speler")
        self._start_host()
        try:
            old.kill()
            old.wait(1)
        except Exception as e:
            self.log(f"DS: oude speler stoppen: {e}")

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def _guard_step(self):
        """Speler bevroren (madVR, LAV of videostuurprogramma)? Afbreken; daarna start hij opnieuw, net als na een crash."""
        p, self._gui_t = self._proc, time.time()
        if not self.video.isVisible():
            self._hid_t = time.time()
        if self._ending or p is None or p.poll() is not None:
            return
        why = self._guard.step(bool(self._cache.get("ds-opening")))
        still, self._still = self._still, None
        if still and not why and self.video.isVisible() and not self.video.window().isMinimized():
            why = "beeld staat stil"
            self._stills = [t for t in self._stills if time.time() - t < 1800] + [time.time()]
            if len(self._stills) > 1 and self._renderer == "madvr":        # madVR loopt hier steeds vast: voor nu de andere
                self._renderer = "mpcvr"
                self.log("DS: madVR staat steeds stil, tot de volgende start MPC Video Renderer")
                if self.on_text:
                    self.on_text("madVR liep vast. MPC Video Renderer wordt nu gebruikt.", 6000)
        if not why:
            return
        self.log(f"DS: speler vastgelopen ({why}): opnieuw starten")
        self._guard = HangGuard()
        try:
            p.kill()
        except Exception as e:
            self.log(f"DS: speler afbreken mislukt: {e}")

    # ---------------------------------------------------------------- speler-proces
    def _start_host(self):
        import subprocess
        import sys
        here = os.path.dirname(os.path.abspath(__file__))
        exe, logs = sys.executable, here
        if getattr(sys, "frozen", False):                               # geïnstalleerde versie: eigen speler-programma
            import config
            here, logs = config.APP_DIR, config.SETTINGS_DIR
            self._host_cmd = self._host_cmd or [os.path.join(here, "ZoomTV DS speler.exe")]
        console = os.path.join(os.path.dirname(exe), "python.exe")      # python.exe i.p.v. pythonw: zeker stdin/stdout
        if os.path.basename(exe).lower() == "pythonw.exe" and os.path.exists(console):
            exe = console
        self._host_cmd = self._host_cmd or [exe, os.path.join(here, "dshost.py")]
        err = open(os.path.join(logs, "dshost.err"), "ab")
        env = dict(os.environ, ZOOMTVDS_TWEEDE="1") if self.second else None
        self._proc = subprocess.Popen(self._host_cmd + [str(self._hwnd)], env=env,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                      creationflags=0x08000000 if os.name == "nt" else 0, cwd=here)   # CREATE_NO_WINDOW
        threading.Thread(target=self._reader, args=(self._proc,), daemon=True, name="dshost-lezer").start()
        self._guard = HangGuard()
        self.log(f"DS: speler-proces gestart (pid {self._proc.pid})")
        if getattr(self, "_size", None):
            self._send(["place", *self._size])
        for k in ("volume", "mute"):
            self._send(["set", k, self._cache.get(k)])
        self._send(["hdr-state", self.hdr_on])
        self._send(["sound-list"])
        if self._sound:
            self._send(["sound", self._sound])
        self._send(["renderer", self._renderer])
        self._send(["zoom", self._zoom])
        if self._opts.get("stream-record"):          # speler was gecrasht tijdens een opname: verder in hetzelfde bestand
            self._send(["record", self._opts["stream-record"], 0])

    def _reader(self, proc):
        for line in proc.stdout:
            try:
                d = self._json.loads(line)
            except ValueError:
                continue
            if "state" in d:
                with self._lock:
                    self._cache.update(d["state"])
                    if "time-pos" in d["state"]:
                        self._pos_t = time.time()
            elif "still" in d:
                if proc is self._proc:
                    self._still = d["still"]                # _guard_step (hoofdthread) handelt het af
            elif "pulse" in d:
                if proc is self._proc:
                    self._pulse_t, self._step = time.time(), d.get("step") or ""
                    self._guard.pulse(*d["pulse"])
            elif "hdr" in d:
                if self.on_hdr is None or d["hdr"][0] != self._seq:
                    self._send(["hdr-done", self.hdr_on, False])
                else:
                    self.on_hdr(d["hdr"][1])
            elif "subtracks" in d:
                self.subs.add_tracks(*d["subtracks"])
            elif "live" in d:
                s, num, t, x = d["live"]
                self.subs.add_live(s, num, t, _unpack(x))
            elif "ttx" in d:
                if d["ttx"][0] == self._seq:
                    self.ttx.add(*d["ttx"][1:])
            elif "pgs" in d:
                s, num, t, data = d["pgs"]
                self.subs.add_image(s, num, t, base64.b64decode(data))
            elif "cues" in d:
                self.subs.add_cues(*d["cues"])
            elif "log" in d:
                self.log(d["log"])
        self.log(f"DS: speler-proces gestopt (code {proc.poll()})")
        if self.on_lost and proc is self._proc and not self._ending:
            self.on_lost()                         # vóór 'idle': anders denkt ZoomTV dat de film is afgelopen
        with self._lock:
            if proc is self._proc:                 # niet als er al een nieuwe speler is
                self._cache.update({"idle-active": True, "time-pos": None, "core-idle": True, "ds-opening": False})

    def _send(self, job):
        p = self._proc
        if job[0] in ("suspend", "resume", "load", "quit"):
            self._let_go = time.time() if job[0] == "suspend" and not self._cache.get("idle-active") and self.was_hidden() else 0
        if p is None or p.poll() is not None:
            if job and job[0] in ("load", "quit"):
                if job[0] == "quit":
                    return
                self._start_host()         # proces was weg (bv. madVR/LAV gecrasht): opnieuw starten
                p = self._proc
            else:
                return
        data = (self._json.dumps(job) + "\n").encode("utf-8")
        with self._wlock:
            try:
                p.stdin.write(data)
                p.stdin.flush()
            except Exception:
                pass

    # ---------------------------------------------------------------- wat ZoomTV aanroept (zoals CachedPlayer)
    def __bool__(self):
        return True

    def position(self):
        """Afspeelpositie, vloeiend tussen de meldingen (5x per seconde) in."""
        with self._lock:
            c = self._cache
            pos = c.get("time-pos")
            if pos is None or c.get("pause") or c.get("core-idle"):
                return pos
            return pos + min(0.6, time.time() - self._pos_t) * float(c.get("speed") or 1)

    def _sub_value(self, name):
        if name == "track-list":
            with self._lock:
                return (self._cache.get("track-list") or []) + self.subs.track_list()
        return self.subs.delay if name == "sub-delay" else self.subs.sid or False

    def cached(self, name):
        if name in ("track-list", "sid", "sub-delay"):
            return True, self._sub_value(name)
        with self._lock:
            if name in self._cache:
                return True, self._cache[name]
        return False, None

    def _get_property(self, name, *a):
        if name in ("track-list", "sid", "sub-delay"):
            return self._sub_value(name)
        with self._lock:
            return self._cache.get(name)

    def hold(self, on):
        pass

    def observe_property(self, *a, **k):
        pass

    def register_key_binding(self, *a, **k):
        pass

    def terminate(self):
        """Netjes afsluiten: graaf stoppen en madVR loskoppelen (ZoomTV roept dit aan in een hulpthread)."""
        self._ending = True
        p = self._proc
        if p is None:
            return
        self._send(["quit"])
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(25 if self._recorded else 1.5 if self.duo and self._hid_t else 4)
        except Exception:
            p.kill()

    def set_zoom(self, **kw):
        new = {**self._zoom, **kw}
        if new != self._zoom:
            self._zoom = new
            self._send(["zoom", new])

    def warm(self, url):
        """Servernaam vast opzoeken, zodat de eerste zender meteen opent."""
        if url:
            self._send(["warm", url if "://" in url else "http://" + url])

    def record(self, path, ago=None):
        """Opnemen wat er speelt (uit de live-buffer); path "" = stoppen."""
        self._opts["stream-record"] = path
        self._recorded = self._recorded or bool(path)
        with self._lock:
            self._cache["ds-rec-error"] = ""
        self._send(["record", path, ago])

    def switch_hdr(self, fn):
        """fn() (Windows-HDR omzetten) uitvoeren terwijl madVR het scherm even heeft losgelaten."""
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWidgets import QApplication
        self._send(["suspend"])
        end = time.time() + 5
        while time.time() < end and self.alive() and not self.cached("ds-suspended")[1]:
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            time.sleep(0.01)
        p = self._proc
        if not self.cached("ds-suspended")[1] and p is not None and p.poll() is None and not self._ending:
            self.log("DS: madVR laat het scherm niet los: speler opnieuw starten")      # anders loopt Windows erop vast
            p.kill()
            p.wait(3)
        try:
            return fn()
        finally:
            QTimer.singleShot(700, lambda: self._send(["resume"]))

    def set_renderer(self, key):
        self._renderer = key
        self._send(["renderer", key])

    def madvr_key(self, vk, ctrl=False):
        self._send(["madvr-key", int(vk), bool(ctrl)])

    def _sub_files(self, url):
        """Bestand op de pc: 'Film.srt' of 'Film.nl.srt' ernaast vanzelf erbij."""
        if "://" in url or not os.path.isfile(url):
            return
        base = os.path.splitext(os.path.basename(url))[0].lower()
        try:
            for n in sorted(os.listdir(os.path.dirname(url) or ".")):
                if n.lower().startswith(base) and n.lower().endswith((".srt", ".vtt", ".ass", ".ssa")):
                    nl = any(x in n.lower() for x in (".nl.", ".nld.", ".dut."))
                    self.subs.add_file(os.path.join(os.path.dirname(url), n), n, nl and self.subs.auto_nl())
        except (OSError, ValueError) as e:
            self.log(f"DS: ondertitelbestand: {e}")

    def play(self, url):
        if self.duo and url and self.alive() and not self._cache.get("idle-active") and self.was_hidden() and not self._opts.get("stream-record"):
            self._fresh_host()
        with self._lock:
            self._cache.update({"ds-opening": True, "time-pos": None, "duration": None, "idle-active": False, "eof-reached": False,
                                "core-idle": True, "track-list": [], "video-params": None, "audio-params": None})
        self._seq += 1
        self.subs.reset(self._seq)
        self.ttx.clear()
        self._sub_files(url)
        self._send(["load", url, self._opts.get("user-agent"), self._seq])

    def command(self, *args):
        a = [str(x) for x in args]
        if a[:1] == ["show-text"]:
            if self.on_text and len(a) > 1:
                self.on_text(a[1], int(float(a[2])) if len(a) > 2 else 2000)
            return
        if a[:1] == ["sub-add"]:
            self.subs.add_file(a[1], a[3] if len(a) > 3 else "", a[2:3] != ["auto"])
            return
        if a[:2] == ["cycle", "sid"]:
            self.subs.cycle()
            return
        if a and a[0] == "stop":
            with self._lock:
                self._cache.update({"idle-active": True, "time-pos": None})
        if a[:1] == ["seek"] and a[2:3] == ["absolute+keyframes"] and self._cache.get("demuxer-cache-state"):
            # snel spoelen bij live: alleen de tijd laten lopen; het beeld komt zodra je loslaat
            with self._lock:
                self._cache["time-pos"] = float(a[1])
            return
        self._send(["cmd"] + a)

    command_async = command

    def __getitem__(self, name):
        if name in ("track-list", "sid", "sub-delay"):
            return self._sub_value(name)
        with self._lock:
            if name in self._cache:
                return self._cache[name]
        if name in ("video-zoom", "video-pan-x", "video-pan-y"):
            return self._zoom[name]
        return self._opts.get(name, 0.0 if name == "audio-delay" else None)

    def __setitem__(self, name, value):
        self._opts[name] = value
        if name == "stream-record":
            self.record(value, self.rec_ago)
            return
        if name == "sid":
            self.subs.choose(value)
            return
        if name == "sub-delay":
            self.subs.delay = float(value)
            return
        if name in ("video-zoom", "video-pan-x", "video-pan-y"):
            self.set_zoom(**{name: max(-2.0, min(3.0, float(value)))})
        if name in ("audio-device", "audio-delay", "af"):
            dev, af = str(self._opts.get("audio-device") or ""), str(self._opts.get("af") or "").split(",")
            snd = {"dev": dev[3:] if dev.startswith("ds/") else "", "norm": "norm" in af, "night": "night" in af,
                   "delay": round(float(self._opts.get("audio-delay") or 0), 3)}
            if snd != self._sound:
                self._sound = snd
                self._send(["sound", snd])
            return
        if name in ("pause", "volume", "mute", "speed", "aid", "sid", "vid"):
            if isinstance(value, bool):
                value = "yes" if value else "no"
            self._send(["set", name, value])
            with self._lock:
                self._cache[name] = value if name not in ("pause", "mute") else value == "yes"

    def __getattr__(self, name):          # onbekende mpv-functies: niets doen in plaats van een fout
        if name.startswith("_"):          # eigen (interne) namen nooit 'verzinnen'
            raise AttributeError(name)
        return lambda *a, **k: None

    def geometry_changed(self):
        try:
            r = self.video.devicePixelRatioF()
            w, h = self.video.width() * r, self.video.height() * r
        except Exception:
            return
        size = (0, 0, int(round(w)), int(round(h)))
        if size != self._size:
            self._size = size
            self._send(["place", *size])
