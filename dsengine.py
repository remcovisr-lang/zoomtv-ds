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
        while True:
            p, n = en.Next(1)
            if not n:
                break
            if p.QueryDirection() != PINDIR_OUTPUT:
                continue
            try:
                g.Render(p)
            except Exception as e:
                log(f"DS: uitgang {p.QueryId()} niet aangesloten ({e})")
        self.graph, self.src = g, src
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
        log(f"DS: geopend in {self.open_s:.1f} s, filters: {' | '.join(self.filter_names())}")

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


class DSPlayer:
    """Vervanger van CachedPlayer (mpv) voor ZoomTV DS."""

    def __init__(self, video_widget, log=None):
        self.video = video_widget
        self.log = log or (lambda *a: None)
        self._cache = {"idle-active": True, "pause": False, "volume": 100, "mute": False, "speed": 1.0,
                       "time-pos": None, "duration": None, "paused-for-cache": False, "seeking": False,
                       "core-idle": True, "eof-reached": False, "current-vo": "madVR", "current-ao": "DirectSound",
                       "hwdec-current": "LAV", "track-list": [], "vid": None, "aid": None, "sid": None,
                       "seekable": False, "mpv-version": "DirectShow (madVR + LAV)"}
        self._opts = {}
        self._held = False
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._hwnd = int(video_widget.winId())
        self._size = (0, 0, 1, 1)
        self.geometry_changed()
        self._thread = threading.Thread(target=self._run, daemon=True, name="directshow")
        self._thread.start()
        from PySide6.QtCore import QEvent, QObject

        class _Watch(QObject):
            def eventFilter(s, obj, e):
                if e.type() in (QEvent.Resize, QEvent.Show):
                    self.geometry_changed()
                return False
        self._watch = _Watch()
        video_widget.installEventFilter(self._watch)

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
        self._held = bool(on)

    def observe_property(self, *a, **k):
        pass

    def register_key_binding(self, *a, **k):
        pass

    def terminate(self):
        """Netjes afsluiten: graaf stoppen en madVR loskoppelen (ZoomTV roept dit aan in een hulpthread)."""
        self._q.put(("quit",))
        self._thread.join(5)

    def play(self, url):
        with self._lock:
            self._cache.update({"time-pos": None, "duration": None, "idle-active": False, "eof-reached": False,
                                "core-idle": True, "track-list": [], "video-params": None, "audio-params": None})
        self._q.put(("load", url))

    def command(self, *args):
        self._q.put(("cmd",) + tuple(str(a) for a in args))

    command_async = command

    def __getitem__(self, name):
        with self._lock:
            if name in self._cache:
                return self._cache[name]
        return self._opts.get(name)

    def __setitem__(self, name, value):
        self._opts[name] = value
        if name in ("pause", "volume", "mute", "speed", "aid", "sid", "vid"):
            self._q.put(("set", name, value))
            with self._lock:
                self._cache[name] = value

    def __getattr__(self, name):          # onbekende mpv-functies: niets doen in plaats van een fout
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None

    def geometry_changed(self):
        try:
            r = self.video.devicePixelRatioF()
            w, h = self.video.width() * r, self.video.height() * r
        except Exception:
            return
        self._size = (0, 0, int(w), int(h))
        self._q.put(("place",))

    # ---------------------------------------------------------------- speler-thread
    def _set(self, **kw):
        with self._lock:
            self._cache.update(kw)

    def _run(self):
        import comtypes
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
        user32 = ctypes.windll.user32
        msg = ctypes.wintypes.MSG()
        self.g = None
        self._last_pos, self._last_pos_t, self._last_poll = None, time.time(), 0
        try:
            _com()
        except Exception:
            self.log("DS: DirectShow niet beschikbaar:\n" + traceback.format_exc())
        while True:
            # Windows-berichten van het madVR-venster afhandelen (dat venster hoort bij deze thread)
            while user32.PeekMessageW(byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(byref(msg))
                user32.DispatchMessageW(byref(msg))
            try:
                job = self._q.get(timeout=0.01)
            except queue.Empty:
                job = None
            if job is not None:
                if job[0] == "quit":
                    self._close()
                    break
                try:
                    self._do(job)
                except Exception as e:
                    self.log(f"DS: {job[0]} mislukt: {e}\n{traceback.format_exc()}")
            if time.time() - self._last_poll > 0.2:
                self._last_poll = time.time()
                try:
                    self._poll()
                except Exception:
                    pass

    def _close(self):
        if self.g is not None:
            self.g.close()
            self.g = None
        self._set(**{"idle-active": True, "core-idle": True, "time-pos": None, "duration": None,
                     "paused-for-cache": False, "track-list": [], "video-params": None})

    def _do(self, job):
        kind = job[0]
        if kind == "load":
            # Bij snel zappen staan er misschien al nieuwere opdrachten klaar: alleen de laatste openen
            url = job[1]
            pending = []
            while not self._q.empty():
                nxt = self._q.get_nowait()
                if nxt[0] == "load":
                    url = nxt[1]
                elif nxt[0] == "cmd" and len(nxt) > 1 and nxt[1] == "stop":
                    url = None
                else:
                    pending.append(nxt)
            self._close()
            if url:
                self._open(url)
            for p in pending:
                self._do(p)
        elif kind == "place":
            if self.g is not None:
                self.g.place(*self._size)
        elif kind == "set":
            self._apply(job[1], job[2])
        elif kind == "cmd":
            self._cmd(job[1:])

    def _open(self, url):
        self._set(**{"idle-active": False, "core-idle": True})
        try:
            self.g = _Graph(url, self._hwnd, self._size, self.log)
        except Exception as e:
            self.log(f"DS: openen mislukt: {e}")
            self.g = None
            self._set(**{"idle-active": True})
            return
        self._apply("volume", self._cache.get("volume", 100))
        self.g.mc.Run()
        self._set(**{"seekable": self.g.seekable, "pause": False, "eof-reached": False})
        self._last_pos, self._last_pos_t = None, time.time()
        self._refresh_tracks()
        if self._opts.get("pause") in (True, "yes"):
            self._apply("pause", True)

    def _apply(self, name, value):
        g = self.g
        if name == "pause":
            on = value in (True, "yes", "1", 1)
            self._set(pause=on)
            if g is not None:
                (g.mc.Pause if on else g.mc.Run)()
        elif name in ("volume", "mute"):
            if name == "volume":
                try:
                    self._set(volume=float(value))
                except (TypeError, ValueError):
                    return
            else:
                self._set(mute=value in (True, "yes", "1", 1))
            if g is not None and g.audio is not None:
                v = 0 if self._cache.get("mute") else max(0.0, float(self._cache.get("volume") or 0))
                db100 = -10000 if v <= 0.5 else int(max(-10000, min(0, 2000 * math.log10(min(v, 100) / 100))))
                try:
                    g.audio.Volume = db100
                except Exception:
                    pass
        elif name == "speed":
            try:
                sp = float(value)
                self._set(speed=sp)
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
            g.select(kind, tid, self._cache.get("track-list") or [])
            self._refresh_tracks()

    def _cmd(self, args):
        if not args:
            return
        name, rest = args[0], args[1:]
        g = self.g
        if name == "stop":
            self._close()
        elif name == "loadfile" and rest:
            self._do(("load", rest[0]))
        elif name == "set" and len(rest) >= 2:
            self._opts[rest[0]] = rest[1]
            self._apply(rest[0], rest[1])
        elif name == "cycle" and rest:
            if rest[0] == "pause":
                self._apply("pause", not self._cache.get("pause"))
            elif rest[0] == "mute":
                self._apply("mute", not self._cache.get("mute"))
        elif name == "seek" and rest and g is not None and g.seekable:
            try:
                val = float(rest[0])
            except ValueError:
                return
            mode = rest[1] if len(rest) > 1 else "relative"
            cur = (self._cache.get("time-pos") or 0)
            dur = self._cache.get("duration") or 0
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
                self._set(**{"time-pos": target})
                self._last_pos, self._last_pos_t = target, time.time()
            except Exception as e:
                self.log(f"DS: springen mislukt ({e})")

    def _refresh_tracks(self):
        g = self.g
        if g is None:
            return
        tl = g.tracks()
        sel = {k: next((t["id"] for t in tl if t["type"] == k and t["selected"]), None) for k in ("video", "audio", "sub")}
        vp = None
        if g.bv is not None:
            try:
                vp = {"w": int(g.bv.SourceWidth), "h": int(g.bv.SourceHeight)}
                vp["aspect"] = vp["w"] / vp["h"] if vp["h"] else None
            except Exception:
                vp = None
        fps = None
        if g.bv is not None:
            try:
                tpf = float(g.bv.AvgTimePerFrame)
                fps = round(1.0 / tpf, 3) if tpf > 0 else None
            except Exception:
                pass
        vname = next((t["title"] for t in tl if t["type"] == "video" and t["selected"]), "")
        aname = next((t["title"] for t in tl if t["type"] == "audio" and t["selected"]), "")
        self._set(**{"track-list": tl, "vid": sel["video"], "aid": sel["audio"], "sid": sel["sub"] or False,
                     "video-params": vp, "audio-params": {"codec": aname} if aname else None,
                     "container-fps": fps, "video-codec-name": vname.split(",")[0].split("(")[-1].strip() if vname else None,
                     "audio-codec-name": aname.split("(")[-1].split(",")[0].strip() if "(" in aname else None})

    def _poll(self):
        g = self.g
        if g is None:
            return
        # gebeurtenissen: einde van de film, of een fout in de stream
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
                self._set(**{"eof-reached": True})
                self._close()
                return
            if code in (EC_ERRORABORT, EC_USERABORT):
                self.log(f"DS: afspelen afgebroken (code {code}, 0x{int(p1) & 0xFFFFFFFF:08X})")
                self._close()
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
        paused = bool(self._cache.get("pause"))
        if pos is not None and pos != self._last_pos:
            self._last_pos, self._last_pos_t = pos, now
        stalled = (not paused and pos is not None and now - self._last_pos_t > 1.5)
        self._set(**{"time-pos": pos, "duration": dur, "core-idle": paused or stalled,
                     "paused-for-cache": stalled})
        if not self._cache.get("track-list") or now - getattr(self, "_tracks_t", 0) > 5:
            self._tracks_t = now
            self._refresh_tracks()
