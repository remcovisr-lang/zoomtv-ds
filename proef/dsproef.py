"""ZoomTV DS - proef: speelt een video en IPTV-zenders af via DirectShow (LAV Splitter + LAV Video/Audio + madVR)
in een eigen Qt-venster. Doel: nagaan of madVR en LAV netjes in een eigen app te gebruiken zijn, zodat ZoomTV
later een DirectShow-variant kan krijgen.

Bediening: knoppen onderin, of PIJL-OMHOOG / PIJL-OMLAAG = andere zender, T = testvideo, F = volledig beeld.
Alles wat gebeurt staat in dsproef.log (naast dit bestand)."""
import ctypes
import gc
import os
import sys
import time
import traceback
from ctypes import POINTER, Structure, byref, c_double, c_longlong, c_void_p, c_wchar
from ctypes.wintypes import DWORD, LPCWSTR, ULONG

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "dsproef.log")
ZOOMTV_DIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "zoomtv")       # de ZoomTV-map ernaast: account en zenders


def log(*a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


import comtypes                                          # noqa: E402
import comtypes.client                                   # noqa: E402
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown  # noqa: E402

# ---------------------------------------------------------------- DirectShow-interfaces (alleen wat nodig is)
CLSID_FilterGraph = GUID("{E436EBB3-524F-11CE-9F53-0020AF0BA770}")
CLSID_LAVSplitterSource = GUID("{B98D13E7-55DB-4385-A33D-09FD1BA26338}")
CLSID_LAVVideo = GUID("{EE30215D-164F-4A92-A4EB-9D4C13390F9F}")
CLSID_LAVAudio = GUID("{E8E73B6B-4CB3-44A4-BE99-4F7BCB96E491}")
CLSID_madVR = GUID("{E1A8B82A-32CE-4B0D-BE0D-AA68C772E423}")
PINDIR_OUTPUT = 1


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
    COMMETHOD([], HRESULT, "GetClassID", (["out"], POINTER(GUID))),          # IPersist
    COMMETHOD([], HRESULT, "Stop"),                                           # IMediaFilter
    COMMETHOD([], HRESULT, "Pause"),
    COMMETHOD([], HRESULT, "Run", (["in"], c_longlong)),
    COMMETHOD([], HRESULT, "GetState", (["in"], DWORD), (["out"], POINTER(ctypes.c_int))),
    COMMETHOD([], HRESULT, "SetSyncSource", (["in"], c_void_p)),
    COMMETHOD([], HRESULT, "GetSyncSource", (["out"], POINTER(c_void_p))),
    COMMETHOD([], HRESULT, "EnumPins", (["out"], POINTER(POINTER(IEnumPins)))),   # IBaseFilter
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
    COMMETHOD([], HRESULT, "AddFilter", (["in"], POINTER(IBaseFilter)), (["in"], LPCWSTR)),     # IFilterGraph
    COMMETHOD([], HRESULT, "RemoveFilter", (["in"], POINTER(IBaseFilter))),
    COMMETHOD([], HRESULT, "EnumFilters", (["out"], POINTER(POINTER(IEnumFilters)))),
    COMMETHOD([], HRESULT, "FindFilterByName", (["in"], LPCWSTR), (["out"], POINTER(POINTER(IBaseFilter)))),
    COMMETHOD([], HRESULT, "ConnectDirect", (["in"], POINTER(IPin)), (["in"], POINTER(IPin)), (["in"], c_void_p)),
    COMMETHOD([], HRESULT, "Reconnect", (["in"], POINTER(IPin))),
    COMMETHOD([], HRESULT, "Disconnect", (["in"], POINTER(IPin))),
    COMMETHOD([], HRESULT, "SetDefaultSyncSource"),
    COMMETHOD([], HRESULT, "Connect", (["in"], POINTER(IPin)), (["in"], POINTER(IPin))),          # IGraphBuilder
    COMMETHOD([], HRESULT, "Render", (["in"], POINTER(IPin))),
    COMMETHOD([], HRESULT, "RenderFile", (["in"], LPCWSTR), (["in"], LPCWSTR)),
]
IFileSourceFilter._methods_ = [
    COMMETHOD([], HRESULT, "Load", (["in"], LPCWSTR), (["in"], c_void_p)),
    COMMETHOD([], HRESULT, "GetCurFile", (["out"], POINTER(ctypes.c_wchar_p)), (["in"], c_void_p)),
]

quartz = comtypes.client.GetModule("quartz.dll")       # IMediaControl, IVideoWindow, IBasicAudio, IMediaPosition
WS_CHILD, WS_CLIPSIBLINGS, WS_CLIPCHILDREN = 0x40000000, 0x04000000, 0x02000000


def make(clsid, name):
    try:
        f = comtypes.CoCreateInstance(clsid, interface=IBaseFilter, clsctx=comtypes.CLSCTX_INPROC_SERVER)
        log(f"  filter aangemaakt: {name}")
        return f
    except Exception as e:
        log(f"  !! filter NIET beschikbaar: {name} ({e})")
        return None


def pins(flt):
    out = []
    en = flt.EnumPins()
    while True:
        p, n = en.Next(1)
        if not n:
            break
        out.append(p)
    return out


def filters_in(graph):
    names = []
    en = graph.EnumFilters()
    while True:
        f, n = en.Next(1)
        if not n:
            break
        info = FILTER_INFO()
        f.QueryFilterInfo(byref(info))
        if info.pGraph:
            ctypes.cast(info.pGraph, POINTER(IUnknown))      # geeft de extra referentie vanzelf weer vrij
        names.append(info.achName)
    return names


class DSPlayer:
    """Eén DirectShow-graaf: LAV Splitter Source -> LAV Video -> madVR, LAV Audio -> standaard geluid."""

    def __init__(self, hwnd_func, size_func):
        self.hwnd_func, self.size_func = hwnd_func, size_func
        self.graph = self.mc = self.vw = self.audio = None

    def stop(self):
        if self.graph is None:
            return
        try:
            self.mc.Stop()
        except Exception:
            pass
        try:
            if self.vw is not None:
                self.vw.Visible = 0
                self.vw.Owner = 0
        except Exception:
            pass
        self.graph = self.mc = self.vw = self.audio = None
        gc.collect()

    def play(self, url):
        t0 = time.time()
        self.stop()
        log(f"--- afspelen: {url.split('/live/')[0] + '/live/…' if '/live/' in url else url}")
        g = comtypes.CoCreateInstance(CLSID_FilterGraph, interface=IGraphBuilder,
                                      clsctx=comtypes.CLSCTX_INPROC_SERVER)
        src = make(CLSID_LAVSplitterSource, "LAV Splitter Source")
        if src is None:
            raise RuntimeError("LAV Splitter Source ontbreekt")
        g.AddFilter(src, "LAV Splitter Source")
        for clsid, name in ((CLSID_LAVVideo, "LAV Video Decoder"), (CLSID_madVR, "madVR"),
                            (CLSID_LAVAudio, "LAV Audio Decoder")):
            f = make(clsid, name)
            if f is not None:
                g.AddFilter(f, name)
        src.QueryInterface(IFileSourceFilter).Load(url, None)
        log(f"  bron geopend in {time.time() - t0:.1f} s")
        for p in pins(src):
            if p.QueryDirection() != PINDIR_OUTPUT:
                continue
            pid = p.QueryId()
            try:
                g.Render(p)
                log(f"  uitgang '{pid}' aangesloten")
            except Exception as e:
                log(f"  uitgang '{pid}' niet aangesloten ({e})")
        log("  in de graaf: " + " | ".join(filters_in(g)))
        self.graph = g
        self.mc = g.QueryInterface(quartz.IMediaControl)
        try:
            self.vw = g.QueryInterface(quartz.IVideoWindow)
            self.vw.Owner = self.hwnd_func()
            self.vw.WindowStyle = WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN
            self.vw.MessageDrain = self.hwnd_func()
            self.resize()
            self.vw.Visible = -1
        except Exception as e:
            log(f"  !! videovenster koppelen lukte niet: {e}")
            self.vw = None
        self.mc.Run()
        log(f"  speelt (na {time.time() - t0:.1f} s)")

    def resize(self):
        if self.vw is not None:
            w, h = self.size_func()
            try:
                self.vw.SetWindowPosition(0, 0, w, h)
            except Exception:
                pass


# ---------------------------------------------------------------- venster
from PySide6.QtCore import Qt, QTimer                                         # noqa: E402
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMainWindow, QPushButton, QVBoxLayout,  # noqa: E402
                               QWidget)


class Video(QWidget):
    def __init__(self, on_resize):
        super().__init__()
        self.on_resize = on_resize
        self.setAttribute(Qt.WA_NativeWindow)
        self.setStyleSheet("background:black")
        self.setAttribute(Qt.WA_StyledBackground)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.on_resize()


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ZoomTV DS - proef met madVR")
        self.resize(1280, 800)
        self.video = Video(lambda: self.player.resize())
        self.player = DSPlayer(lambda: int(self.video.winId()), self._phys_size)
        self.info = QLabel("")
        self.info.setStyleSheet("color:#ddd; padding:4px")
        bar = QHBoxLayout()
        for text, fn in (("Testvideo", self.play_test), ("◀ Vorige zender", lambda: self.zap(-1)),
                         ("Volgende zender ▶", lambda: self.zap(1)), ("Volledig beeld", self.toggle_fs),
                         ("Stop", self.player.stop)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addWidget(self.info, 1)
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.video, 1)
        barw = QWidget()
        barw.setLayout(bar)
        barw.setFixedHeight(56)
        lay.addWidget(barw)
        w = QWidget()
        w.setLayout(lay)
        w.setStyleSheet("QWidget{background:#141824} QPushButton{color:white; background:#2b3a7c; border:none; "
                        "border-radius:6px; padding:8px 16px; font-size:14px} QPushButton:hover{background:#3a4dbb}")
        self.setCentralWidget(w)
        self.channels, self.idx = [], -1
        if "madvrinfo" in sys.argv:           # alleen om de madVR-gegevens aan/uit te zetten
            self.setWindowTitle("Druk op Ctrl+J om de madVR-gegevens aan of uit te zetten, sluit daarna dit venster")
            QTimer.singleShot(20000, self.play_test)
            QTimer.singleShot(40000, self.play_test)
        else:
            QTimer.singleShot(300, self.load_channels)
        QTimer.singleShot(800, self.play_test)

    def _phys_size(self):
        r = self.video.devicePixelRatioF()
        return int(self.video.width() * r), int(self.video.height() * r)

    def say(self, text):
        self.info.setText(text)
        log(text)

    def run(self, fn, what):
        try:
            fn()
            self.say(f"Speelt: {what}")
        except Exception as e:
            log(traceback.format_exc())
            self.say(f"Mislukt: {what} ({e})")

    def play_test(self):
        path = os.path.join(os.path.dirname(HERE), "testvideo.mp4")
        self.run(lambda: self.player.play(path), "testvideo")

    def load_channels(self):
        try:
            sys.path.insert(0, ZOOMTV_DIR)
            import config
            import iptv_core as core
            s = config.load_settings()
            if s.get("source") != "xtream":
                self.say("Geen Xtream-account in ZoomTV: alleen de testvideo")
                return
            xt = core.Xtream(s["xt_server"], s["xt_user"], s["xt_pass"], s.get("user_agent") or None,
                             s.get("xt_format") or "auto")
            chans, _ = xt.load()
            favs = [c for c in chans if c.url in set(s.get("favorites") or [])]
            self.channels = favs or chans[:50]
            self.say(f"{len(self.channels)} zenders geladen ({'favorieten' if favs else 'eerste 50'}). "
                     "Sluit ZoomTV voordat je een zender kiest (je abonnement: 1 verbinding).")
        except Exception as e:
            log(traceback.format_exc())
            self.say(f"Zenders laden mislukt: {e}")

    def zap(self, d):
        if not self.channels:
            self.say("Nog geen zenders")
            return
        self.idx = (self.idx + d) % len(self.channels)
        c = self.channels[self.idx]
        self.run(lambda: self.player.play(c.url), f"{c.number} {c.name}")

    def toggle_fs(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Up:
            self.zap(1)
        elif k == Qt.Key_Down:
            self.zap(-1)
        elif k == Qt.Key_T:
            self.play_test()
        elif k in (Qt.Key_F, Qt.Key_F11):
            self.toggle_fs()
        elif k == Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        self.player.stop()
        super().closeEvent(e)


if __name__ == "__main__":
    open(LOG, "w").close()
    sys.excepthook = lambda t, e, tb: log("FOUT:\n" + "".join(traceback.format_exception(t, e, tb)))
    log(f"Python {sys.version.split()[0]}, comtypes {comtypes.__version__}")
    app = QApplication(sys.argv)
    m = Main()
    m.show()
    sys.exit(app.exec())
