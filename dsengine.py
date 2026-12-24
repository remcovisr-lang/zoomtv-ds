"""DirectShow-speler voor ZoomTV DS: LAV Splitter Source -> LAV Video -> madVR, LAV Audio -> Windows-geluid.

DSPlayer gedraagt zich naar ZoomTV toe zoals CachedPlayer (de laag om mpv): dezelfde aanroepen (play, command,
player["x"] lezen en zetten, cached(), hold()). Alle DirectShow-werk gebeurt in één eigen thread (een 'STA' met
eigen berichtenpomp), net zoals mpv zijn eigen thread heeft: het venster van ZoomTV blijft zo altijd vlot, ook als
een stream seconden nodig heeft om te openen.

Waarden die ZoomTV vaak opvraagt (tijd, duur, pauze, sporen, ...) houdt de speler-thread bij in een gedeeld
geheugen; lezen daaruit wacht dus nooit."""
import ctypes
import gc
import math
import os
import queue
import threading
import time
import traceback
from ctypes import POINTER, Structure, byref, c_double, c_longlong, c_void_p, c_wchar
from ctypes.wintypes import DWORD, LPCWSTR, ULONG

CLSID_FilterGraph = "{E436EBB3-524F-11CE-9F53-0020AF0BA770}"
CLSID_LAVSplitterSource = "{B98D13E7-55DB-4385-A33D-09FD1BA26338}"
CLSID_LAVVideo = "{EE30215D-164F-4A92-A4EB-9D4C13390F9F}"
CLSID_LAVAudio = "{E8E73B6B-4CB3-44A4-BE99-4F7BCB96E491}"
CLSID_madVR = "{E1A8B82A-32CE-4B0D-BE0D-AA68C772E423}"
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
    _ifaces = dict(comtypes=comtypes, GUID=GUID, IUnknown=IUnknown, IPin=IPin, IBaseFilter=IBaseFilter,
                   IGraphBuilder=IGraphBuilder, IFileSourceFilter=IFileSourceFilter, IMediaSeeking=IMediaSeeking,
                   IAMStreamSelect=IAMStreamSelect, FILTER_INFO=FILTER_INFO, quartz=quartz)
    return _ifaces


class _Graph:
    """Eén geopende stream/film (leeft alleen in de speler-thread)."""

    def __init__(self, url, owner, size, log):
        self.owner = owner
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
        for clsid, name in ((CLSID_LAVVideo, "LAV Video Decoder"), (CLSID_madVR, "madVR"),
                            (CLSID_LAVAudio, "LAV Audio Decoder")):
            f = self._make(clsid, name)
            if f is not None:
                g.AddFilter(f, name)
        en = src.EnumPins()
        self.pins = []
        while True:
            p, n = en.Next(1)
            if not n:
                break
            if p.QueryDirection() != PINDIR_OUTPUT:
                continue
            ok = True
            try:
                g.Render(p)
            except Exception as e:
                ok = False
                log(f"DS: uitgang {p.QueryId()} niet aangesloten ({e})")
            self.pins.append(f"{p.QueryId()}={'ja' if ok else 'nee'}")
        self.graph, self.src = g, src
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
            self.vw = g.QueryInterface(q.IVideoWindow)
            self.vw.Owner = owner
            self.vw.WindowStyle = WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN
            self.vw.MessageDrain = owner
            self.place(*size)
            self.vw.Visible = -1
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
            if self.bv is not None:
                try:
                    parts.append(f"bron {self.bv.SourceWidth}x{self.bv.SourceHeight}")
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
        if self.vw is not None:
            try:
                self.vw.SetWindowPosition(int(x), int(y), max(1, int(w)), max(1, int(h)))
            except Exception:
                pass

    def close(self):
        for fn in (lambda: self.mc.Stop(), lambda: setattr(self.vw, "Visible", 0),
                   lambda: setattr(self.vw, "Owner", 0)):
            try:
                fn()
            except Exception:
                pass
        self.mc = self.ev = self.ms = self.audio = self.bv = self.ss = self.vw = self.src = self.graph = None
        gc.collect()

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
            kind = {"V": "video", "A": "audio", "S": "sub"}.get(text[:1]) if text[1:2] == ":" else None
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

    def set(self, **kw):
        self.state.update(kw)

    def flush(self):
        diff = {k: v for k, v in self.state.items() if self._sent.get(k, "\0") != v}
        if diff:
            self._sent.update(diff)
            self.send({"state": diff})

    def close(self):
        if self.g is not None:
            self.g.close()
            self.g = None
        self.set(**{"idle-active": True, "core-idle": True, "time-pos": None, "duration": None,
                    "paused-for-cache": False, "track-list": [], "video-params": None})

    def do(self, job):
        kind = job[0]
        if kind == "load":
            self.close()
            if job[1]:
                # Tijdens het openen (kan bij films 10-25 s duren) NIET als 'gestopt' melden: anders denkt ZoomTV
                # dat het mislukt is en begint het opnieuw - en dat steeds weer (fouten.log 24-12: 'komt niet op gang').
                self.set(**{"idle-active": False, "core-idle": True, "ds-opening": True})
                self.flush()
                self.open(job[1])
                self.set(**{"ds-opening": False})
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

    def madvr_key(self, vk, ctrl):
        """Toets naar het madVR-venster sturen (bv. Ctrl+J = madVR-gegevens aan/uit). Voor Ctrl+J zetten we ook
        madVR's eigen registerwaarde om, zodat de keuze ook bij de volgende zender (nieuwe madVR) blijft."""
        user32 = ctypes.windll.user32
        if vk == 0x4A and ctrl:
            try:
                import winreg
                k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\madshi\madVR")
                try:
                    cur = winreg.QueryValueEx(k, "ShowOsd")[0]
                except OSError:
                    cur = 0
                winreg.SetValueEx(k, "ShowOsd", 0, winreg.REG_DWORD, 0 if cur else 1)
                winreg.CloseKey(k)
                self.log(f"DS: madVR-gegevens {'uit' if cur else 'aan'}")
            except Exception as e:
                self.log(f"DS: madVR-register niet aangepast ({e})")
        mine = []
        pid = os.getpid()
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(h, _):
            p = DWORD()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(h), byref(p))
            if p.value == pid:
                mine.append(h)
            return True
        user32.EnumChildWindows(ctypes.c_void_p(self.owner), WNDENUMPROC(cb), None)
        for h in mine:
            user32.PostMessageW(ctypes.c_void_p(h), 0x0100, vk, 0)      # WM_KEYDOWN
            user32.PostMessageW(ctypes.c_void_p(h), 0x0101, vk, 0)      # WM_KEYUP
        if self.g is not None and vk == 0x4A and ctrl:
            url = self.g.url
            pos = self.state.get("time-pos") if self.g.seekable else None
            self.close()                         # nieuwe madVR leest de keuze meteen in
            self.set(**{"idle-active": False, "core-idle": True})
            self.flush()
            self.open(url)
            if pos:
                self.cmd(("seek", str(pos), "absolute"))

    def open(self, url):
        self.set(**{"idle-active": False, "core-idle": True, "eof-reached": False})
        for attempt in range(3):
            try:
                self.g = _Graph(url, self.owner, self.size, self.log)
            except Exception as e:
                self.log(f"DS: openen mislukt: {e}")
                self.g = None
                self.set(**{"idle-active": True})
                return
            # Bij live tv vond LAV soms alleen het geluid (het beeld zat nog niet in het eerste stukje stream):
            # dan geluid zonder beeld. Opnieuw openen helpt (diagnose 24-12: 'uitgangen: Audio=ja').
            if self.g.has_video or attempt == 1:
                break
            self.log(f"DS: geen beeldspoor gevonden, opnieuw openen (poging {attempt + 2})")
            self.g.close()
            self.g = None
        self.apply("volume", self.state.get("volume", 100))
        self.g.mc.Run()
        self.set(**{"seekable": self.g.seekable, "pause": False})
        g = self.g
        threading.Timer(3.0, lambda: self.send({"diag": 1})).start() if False else None
        self._diag_at = time.time() + 3
        self._last_pos, self._last_pos_t = None, time.time()
        self.refresh_tracks()
        if self.opts.get("pause") in (True, "yes", "True"):
            self.apply("pause", True)

    def apply(self, name, value):
        g = self.g
        on = value in (True, "yes", "1", 1, "True", "true")
        if name == "pause":
            self.set(pause=on)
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
        elif name == "speed":
            try:
                sp = float(value)
                self.set(speed=sp)
                if g is not None:
                    g.ms.SetRate(sp)
            except Exception:
                pass
        elif name in ("aid", "sid", "vid") and g is not None:
            kind = {"aid": "audio", "sid": "sub", "vid": "video"}[name]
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
            try:
                g.ms.SetPositions(byref(pos), AM_SEEKING_AbsolutePositioning, None, AM_SEEKING_NoPositioning)
                self.set(**{"time-pos": target})
                self._last_pos, self._last_pos_t = target, time.time()
            except Exception as e:
                self.log(f"DS: springen mislukt ({e})")

    def refresh_tracks(self):
        g = self.g
        if g is None:
            return
        tl = g.tracks()
        sel = {k: next((t["id"] for t in tl if t["type"] == k and t["selected"]), None) for k in ("video", "audio", "sub")}
        vp, fps = None, None
        if g.bv is not None:
            try:
                vp = {"w": int(g.bv.SourceWidth), "h": int(g.bv.SourceHeight)}
                vp["aspect"] = vp["w"] / vp["h"] if vp["h"] else None
            except Exception:
                vp = None
            try:
                tpf = float(g.bv.AvgTimePerFrame)
                fps = round(1.0 / tpf, 3) if tpf > 0 else None
            except Exception:
                pass
        vname = next((t["title"] for t in tl if t["type"] == "video" and t["selected"]), "")
        aname = next((t["title"] for t in tl if t["type"] == "audio" and t["selected"]), "")
        self.set(**{"track-list": tl, "vid": sel["video"], "aid": sel["audio"], "sid": sel["sub"] or False,
                    "video-params": vp, "audio-params": {"codec": aname} if aname else None, "container-fps": fps,
                    "video-codec-name": vname.split("(")[-1].split(",")[0].strip() if "(" in vname else None,
                    "audio-codec-name": aname.split("(")[-1].split(",")[0].strip() if "(" in aname else None})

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
        dur = None
        if g.seekable:
            try:
                d = g.ms.GetDuration() / 1e7
                dur = d if d > 0 else None
            except Exception:
                pass
        now = time.time()
        paused = bool(self.state.get("pause"))
        if pos is not None and pos != self._last_pos:
            self._last_pos, self._last_pos_t = pos, now
        stalled = not paused and pos is not None and now - self._last_pos_t > 1.5
        self.set(**{"time-pos": pos, "duration": dur, "core-idle": paused or stalled, "paused-for-cache": stalled})
        if getattr(self, "_diag_at", 0) and now > self._diag_at:
            self._diag_at = 0
            g.diag(f"3 s na start (venster {self.size})")
        if not self.state.get("track-list") or now - self._tracks_t > 5:
            self._tracks_t = now
            self.refresh_tracks()
        self.flush()


def _lav_network_probe(log, want_ms=5000):
    """LAV Splitter kijkt bij een netwerkstream standaard maar kort (ca. 1 s) welke sporen erin zitten. Bij
    sommige IPTV-zenders zat het beeld daar nog niet in: alleen geluid (diagnose 24-12, ook na 3x opnieuw
    openen). Langer laten kijken. Dit is de instelling van de losse LAV Splitter (niet die in MPC-HC zelf)."""
    try:
        import winreg
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\LAV\Splitter")
        try:
            cur = int(winreg.QueryValueEx(k, "NetworkStreamAnalysisDuration")[0])
        except OSError:
            cur = 0
        if cur < want_ms:
            winreg.SetValueEx(k, "NetworkStreamAnalysisDuration", 0, winreg.REG_DWORD, want_ms)
            log(f"DS: LAV Splitter kijkt nu {want_ms / 1000:g} s naar een stream (was {cur or 'standaard'})")
        winreg.CloseKey(k)
    except Exception as e:
        log(f"DS: LAV-instelling niet aangepast ({e})")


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

    jobs = queue.Queue()

    def reader():
        for line in inp:
            try:
                jobs.put(json.loads(line))
            except ValueError:
                continue
            user32.PostThreadMessageW(tid, WM_APP, 0, 0)
        jobs.put(["quit"])
        user32.PostThreadMessageW(tid, WM_APP, 0, 0)
    threading.Thread(target=reader, daemon=True).start()
    try:
        _com()
    except Exception:
        log("DS: DirectShow niet beschikbaar:\n" + traceback.format_exc())
    _lav_network_probe(log)
    eng = _Engine(owner, send, log)
    user32.SetTimer(None, 0, 200, None)
    send({"ready": True})
    while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        if not msg.hWnd and msg.message == WM_APP:
            batch = []
            while not jobs.empty():
                batch.append(jobs.get_nowait())
            # bij snel zappen: alleen de laatste zender echt openen
            loads = [i for i, j in enumerate(batch) if j and j[0] == "load"]
            for i, job in enumerate(batch):
                if not job:
                    continue
                if job[0] == "quit":
                    eng.close()
                    return
                if job[0] == "load" and i != loads[-1]:
                    continue
                try:
                    eng.do(job)
                except Exception as e:
                    log(f"DS: {job[0]} mislukt: {e}\n{traceback.format_exc()}")
        elif not msg.hWnd and msg.message == WM_TIMER:
            try:
                eng.poll()
            except Exception:
                pass
        else:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))


class DSPlayer:
    """Vervanger van CachedPlayer (mpv) voor ZoomTV DS. De echte speler draait in een eigen proces (dshost.py);
    deze kant stuurt opdrachten en houdt de laatst gemelde stand bij. Lezen wacht dus nooit."""

    def __init__(self, video_widget, log=None):
        import json
        self._json = json
        self.video = video_widget
        self.log = log or (lambda *a: None)
        self._cache = {"idle-active": True, "pause": False, "volume": 100, "mute": False, "speed": 1.0,
                       "time-pos": None, "duration": None, "paused-for-cache": False, "seeking": False,
                       "core-idle": True, "eof-reached": False, "current-vo": "madVR", "current-ao": "DirectSound",
                       "hwdec-current": "LAV", "track-list": [], "vid": None, "aid": None, "sid": None,
                       "seekable": False, "mpv-version": "DirectShow (madVR + LAV)"}
        self._opts = {}
        self._lock = threading.Lock()
        self._wlock = threading.Lock()
        self._proc = None
        self._host_cmd = None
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

    # ---------------------------------------------------------------- speler-proces
    def _start_host(self):
        import subprocess
        import sys
        here = os.path.dirname(os.path.abspath(__file__))
        exe = sys.executable
        console = os.path.join(os.path.dirname(exe), "python.exe")      # python.exe i.p.v. pythonw: zeker stdin/stdout
        if os.path.basename(exe).lower() == "pythonw.exe" and os.path.exists(console):
            exe = console
        self._host_cmd = self._host_cmd or [exe, os.path.join(here, "dshost.py")]
        err = open(os.path.join(here, "dshost.err"), "ab")
        self._proc = subprocess.Popen(self._host_cmd + [str(self._hwnd)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                      creationflags=0x08000000 if os.name == "nt" else 0, cwd=here)   # CREATE_NO_WINDOW
        threading.Thread(target=self._reader, args=(self._proc,), daemon=True, name="dshost-lezer").start()
        self.log(f"DS: speler-proces gestart (pid {self._proc.pid})")
        if getattr(self, "_size", None):
            self._send(["place", *self._size])
        for k in ("volume", "mute"):
            self._send(["set", k, self._cache.get(k)])

    def _reader(self, proc):
        for line in proc.stdout:
            try:
                d = self._json.loads(line)
            except ValueError:
                continue
            if "state" in d:
                with self._lock:
                    self._cache.update(d["state"])
            elif "log" in d:
                self.log(d["log"])
        self.log(f"DS: speler-proces gestopt (code {proc.poll()})")
        with self._lock:
            self._cache.update({"idle-active": True, "time-pos": None, "core-idle": True})

    def _send(self, job):
        p = self._proc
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

    def cached(self, name):
        with self._lock:
            if name in self._cache:
                return True, self._cache[name]
        return False, None

    def _get_property(self, name, *a):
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
        p = self._proc
        if p is None:
            return
        self._send(["quit"])
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(5)
        except Exception:
            p.kill()

    def madvr_key(self, vk, ctrl=False):
        self._send(["madvr-key", int(vk), bool(ctrl)])

    def play(self, url):
        with self._lock:
            self._cache.update({"ds-opening": True, "time-pos": None, "duration": None, "idle-active": False, "eof-reached": False,
                                "core-idle": True, "track-list": [], "video-params": None, "audio-params": None})
        self._send(["load", url])

    def command(self, *args):
        a = [str(x) for x in args]
        if a and a[0] == "stop":
            with self._lock:
                self._cache.update({"idle-active": True, "time-pos": None})
        self._send(["cmd"] + a)

    command_async = command

    def __getitem__(self, name):
        with self._lock:
            if name in self._cache:
                return self._cache[name]
        return self._opts.get(name)

    def __setitem__(self, name, value):
        self._opts[name] = value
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
