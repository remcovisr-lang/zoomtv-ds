"""Geluid voor de DirectShow-speler: gelijk volume, nachtmodus en het geluidsapparaat (draait in het speler-proces, zonder Qt).

Tussen LAV Audio en de geluidsuitgang komt - alleen als het nodig is - de SampleGrabber van Windows. Die geeft elk blokje geluid
hier langs vóórdat je het hoort; Loud past de sterkte in dat blokje zelf aan."""
import ctypes
import math
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    import audioop                                  # snel (C); zit in Python 3.12, dat vastligt voor ZoomTV DS

CLSID_Grabber, CLSID_DevEnum = "{C1F400A0-3F08-11D3-9F0B-006008039E37}", "{62BE5D10-60EB-11D0-BD3B-00A0C911CE86}"
CAT_AUDIO = "{E0F158E1-CB04-11D0-BD4E-00A0C911CE86}"
MT_AUDIO, SUB_PCM = "{73647561-0000-0010-8000-00AA00389B71}", "{00000001-0000-0010-8000-00AA00389B71}"
PREFIX = "DirectSound: "


def db(x):
    return 20 * math.log10(x) if x > 1e-6 else -120.0


class Loud:
    """Regelt de sterkte, in stapjes van 5 ms. Gelijk volume: langzaam naar TARGET toe. Nachtmodus: harde stukken snel zachter,
    zachte iets harder. Nooit boven LIMIT, dus geen vervorming."""
    TARGET, UP, DOWN, LIMIT = -21.0, 10.0, -18.0, 0.94
    KNEE, RATIO, MAKEUP = -27.0, 4.0, 4.0

    def __init__(self, norm=False, night=False):
        self.norm, self.night = norm, night
        self.level, self.env, self.gain = None, -60.0, 1.0       # gemiddeld geluid (dB), snel meelopend geluid (dB), nu
        self.heard, self.total = [0.0, 0.0, 0], [0.0, 0.0, 0]    # voor het logboek: energie erin, eruit, stapjes

    @staticmethod
    def _toward(old, new, dt, tau):
        return old + (new - old) * (1 - math.exp(-dt / tau))

    def process(self, data, width, chans, rate):
        full, frame = float(1 << (8 * width - 1)), width * chans
        n = max(1, rate // 200) * frame
        parts = [data[i:i + n] for i in range(0, len(data) - len(data) % frame, n)]
        peaks = [audioop.max(p, width) / full for p in parts] + [0.0]
        out = []
        for i, p in enumerate(parts):
            dt, rms = len(p) / frame / rate, audioop.rms(p, width) / full
            lv, want = db(rms), 0.0
            if self.norm:
                if lv > -50:                                     # stilte telt niet mee
                    if self.level is None:
                        self.level = max(lv, -30.0)              # zender begint: niet meteen hard opdraaien
                    self.level = self._toward(self.level, lv, dt, 1.2 if lv > self.level else 6.0)
                if self.level is not None:
                    want = max(self.DOWN, min(self.UP, self.TARGET - self.level))
            if self.night:
                self.env = self._toward(self.env, lv + want, dt, 0.012 if lv + want > self.env else 0.3)
                over = self.env - self.KNEE
                want += self.MAKEUP - (over * (1 - 1 / self.RATIO) if over > 0 else 0.0)
            g = 10 ** (want / 20)
            g = self._toward(self.gain, g, dt, 0.008 if g < self.gain else 0.06)       # zonder tikken naar de nieuwe sterkte
            top = max(peaks[i], peaks[i + 1])
            if top * g > self.LIMIT:
                g = self.LIMIT / top
            self.gain = g
            for h in (self.heard, self.total):
                h[0], h[1], h[2] = h[0] + rms * rms, h[1] + rms * rms * g * g, h[2] + 1
            out.append(audioop.mul(p, width, g) if abs(g - 1) > 0.002 else p)
        return b"".join(out) + data[len(data) - len(data) % frame:]

    def report(self, total=True):
        """(gemiddeld erin, eruit) in dB: van alles, of sinds de vorige keer"""
        a, b, n = self.total if total else self.heard
        if not total:
            self.heard = [0.0, 0.0, 0]
        return (db(math.sqrt(a / n)), db(math.sqrt(b / n))) if n else None


_if = None


def _ifaces(X):
    """COM-beschrijvingen; X = dsengine._com()"""
    global _if
    if _if is not None:
        return _if
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
    from comtypes.automation import VARIANT
    from ctypes import POINTER, c_double, c_int, c_long, c_longlong, c_void_p
    from ctypes.wintypes import DWORD, LPCWSTR, ULONG

    def M(name, *args):
        return COMMETHOD([], HRESULT, name, *[(["in"], a) for a in args])

    class IMediaSample(IUnknown):
        _iid_ = GUID("{56A8689A-0AD4-11CE-B03A-0020AF0BA770}")
        _methods_ = [M("GetPointer", POINTER(c_void_p)), COMMETHOD([], c_long, "GetSize"), M("GetTime", c_void_p, c_void_p),
                     M("SetTime", c_void_p, c_void_p), M("IsSyncPoint"), M("SetSyncPoint", c_int), M("IsPreroll"), M("SetPreroll", c_int),
                     COMMETHOD([], c_long, "GetActualDataLength"), M("SetActualDataLength", c_long), M("GetMediaType", POINTER(c_void_p))]

    class ISampleGrabberCB(IUnknown):
        _iid_ = GUID("{0579154A-2B53-4994-B0D0-E773148EFF85}")
        _methods_ = [M("SampleCB", c_double, POINTER(IMediaSample)), M("BufferCB", c_double, c_void_p, c_long)]

    class ISampleGrabber(IUnknown):
        _iid_ = GUID("{6B652FFF-11FE-4FCE-92AD-0266B5D7C78F}")
        _methods_ = [M("SetOneShot", c_int), M("SetMediaType", c_void_p), M("GetConnectedMediaType", c_void_p), M("SetBufferSamples", c_int),
                     M("GetCurrentBuffer", c_void_p, c_void_p), M("GetCurrentSample", c_void_p), M("SetCallback", POINTER(ISampleGrabberCB), c_long)]

    class IPropertyBag(IUnknown):
        _iid_ = GUID("{55272A00-42CB-11CE-8135-00AA004BB851}")
        _methods_ = [M("Read", LPCWSTR, POINTER(VARIANT), c_void_p), M("Write", LPCWSTR, c_void_p)]

    class IMoniker(IUnknown):
        _iid_ = GUID("{0000000F-0000-0000-C000-000000000046}")
        _methods_ = [M(n) for n in ("GetClassID", "IsDirty", "Load", "Save", "GetSizeMax")] + [        # niet gebruikt: alleen de plaats telt
            M("BindToObject", c_void_p, c_void_p, POINTER(GUID), POINTER(c_void_p)),
            M("BindToStorage", c_void_p, c_void_p, POINTER(GUID), POINTER(c_void_p))]

    class IEnumMoniker(IUnknown):
        _iid_ = GUID("{00000102-0000-0000-C000-000000000046}")
        _methods_ = [M("Next", ULONG, POINTER(POINTER(IMoniker)), POINTER(ULONG))]

    class ICreateDevEnum(IUnknown):
        _iid_ = GUID("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
        _methods_ = [M("CreateClassEnumerator", POINTER(GUID), POINTER(POINTER(IEnumMoniker)), DWORD)]
    _if = dict(IMediaSample=IMediaSample, ISampleGrabberCB=ISampleGrabberCB, ISampleGrabber=ISampleGrabber, IPropertyBag=IPropertyBag,
               IMoniker=IMoniker, IEnumMoniker=IEnumMoniker, ICreateDevEnum=ICreateDevEnum, VARIANT=VARIANT, c_longlong=c_longlong)
    return _if


def _monikers(X):
    I, cc, G = _ifaces(X), X["comtypes"], X["GUID"]
    de = cc.CoCreateInstance(G(CLSID_DevEnum), interface=I["ICreateDevEnum"], clsctx=cc.CLSCTX_INPROC_SERVER)
    en = ctypes.POINTER(I["IEnumMoniker"])()
    de.CreateClassEnumerator(ctypes.byref(G(CAT_AUDIO)), ctypes.byref(en), 0)
    while en:
        m, n = ctypes.POINTER(I["IMoniker"])(), ctypes.c_ulong()
        en.Next(1, ctypes.byref(m), ctypes.byref(n))
        if not n.value:
            return
        p, v = ctypes.c_void_p(), I["VARIANT"]()
        try:
            m.BindToStorage(None, None, ctypes.byref(I["IPropertyBag"]._iid_), ctypes.byref(p))
            bag = ctypes.cast(p, ctypes.POINTER(I["IPropertyBag"]))
            bag.Read("FriendlyName", ctypes.byref(v), None)
            yield str(v.value), m
        except Exception:
            continue


def devices(X):
    """Namen van de geluidsapparaten zoals Windows ze toont"""
    out = []
    for name, _m in _monikers(X):
        if name.startswith(PREFIX) and name[len(PREFIX):] not in out:
            out.append(name[len(PREFIX):])
    return out


def make_renderer(X, name):
    """Geluidsuitgang voor dit apparaat, of None als het er niet (meer) is"""
    for n, m in _monikers(X):
        if n == PREFIX + name:
            p = ctypes.c_void_p()
            m.BindToObject(None, None, ctypes.byref(X["IBaseFilter"]._iid_), ctypes.byref(p))
            return ctypes.cast(p, ctypes.POINTER(X["IBaseFilter"]))
    return None


class Tap:
    """De SampleGrabber met Loud en de vertraging. insert() zet hem tussen LAV Audio en de geluidsuitgang."""

    def __init__(self, X, opts, log):
        self.X, self.I, self.log = X, _ifaces(X), log
        self.loud, self.delay = Loud(opts.get("norm"), opts.get("night")), int(opts.get("delay", 0) * 1e7)
        self.fmt, self.errors, self.grab, self.skipped = None, 0, None, 0

    def set(self, opts):
        self.loud.norm, self.loud.night = bool(opts.get("norm")), bool(opts.get("night"))

    def _pin(self, f, want):
        en = f.EnumPins()
        while True:
            p, n = en.Next(1)
            if not n:
                return None
            if p.QueryDirection() == want:
                return p

    def _format(self, mt):
        if mt.pb and mt.cb >= 16 and mt.sub == self.X["GUID"](SUB_PCM) or mt.pb and mt.cb >= 40 and \
                ctypes.string_at(mt.pb, 2) == b"\xfe\xff" and ctypes.string_at(mt.pb + 24, 2) == b"\x01\0":
            b = ctypes.string_at(mt.pb, 16)
            chans, rate, bits = int.from_bytes(b[2:4], "little"), int.from_bytes(b[4:8], "little"), int.from_bytes(b[14:16], "little")
            if bits in (16, 24, 32) and chans and rate:
                return bits // 8, chans, rate
        return None

    def insert(self, graph, lav):
        """lav: de uitgang van LAV Audio, al verbonden met de geluidsuitgang"""
        X, G, cc = self.X, self.X["GUID"], self.X["comtypes"]
        rin = lav.ConnectedTo()
        f = cc.CoCreateInstance(G(CLSID_Grabber), interface=X["IBaseFilter"], clsctx=cc.CLSCTX_INPROC_SERVER)
        sg = f.QueryInterface(self.I["ISampleGrabber"])
        mt = X["AM_MEDIA_TYPE"]()
        mt.major, mt.sub = G(MT_AUDIO), G(SUB_PCM)
        sg.SetMediaType(ctypes.addressof(mt))
        graph.AddFilter(f, "ZoomTV geluid")
        graph.Disconnect(lav)
        graph.Disconnect(rin)
        try:
            graph.ConnectDirect(lav, self._pin(f, 0), None)
            graph.ConnectDirect(self._pin(f, 1), rin, None)
            got = X["AM_MEDIA_TYPE"]()
            sg.GetConnectedMediaType(ctypes.addressof(got))
            self.fmt = self._format(got)
            if got.pb:
                ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(got.pb))
            if self.fmt is None:
                raise ValueError("onbekend geluidsformaat")
        except Exception:
            graph.RemoveFilter(f)                    # dan maar zonder: het geluid zelf gaat voor
            graph.ConnectDirect(lav, rin, None)
            raise
        self.cb = self._callback()
        sg.SetBufferSamples(0)
        sg.SetOneShot(0)
        sg.SetCallback(self.cb, 0)
        self.grab = sg

    def _callback(self):
        from comtypes import COMObject
        tap, LL = self, ctypes.c_longlong

        class CB(COMObject):
            _com_interfaces_ = [self.I["ISampleGrabberCB"]]

            def ISampleGrabberCB_SampleCB(self, this, t, sample):
                try:
                    tap.sample(sample, LL)
                except Exception as e:
                    tap.errors += 1
                    if tap.errors == 1:
                        tap.log(f"DS: geluid aanpassen: {e!r}")
                return 0

            def ISampleGrabberCB_BufferCB(self, this, t, p, n):
                return 0
        return CB()

    def sample(self, s, LL):
        new = ctypes.c_void_p()
        s.GetMediaType(ctypes.byref(new))
        if new.value:                                # formaat verandert onderweg (bv. stereo -> 5.1)
            mt = self.X["AM_MEDIA_TYPE"].from_address(new.value)
            self.fmt = self._format(mt)
            if mt.pb:
                ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(mt.pb))
            ctypes.windll.ole32.CoTaskMemFree(new)
        if self.delay:
            a, b = LL(), LL()
            if s.GetTime(ctypes.byref(a), ctypes.byref(b)) == 0:
                a.value, b.value = a.value + self.delay, b.value + self.delay
                if self.delay < 0 and a.value < 0:       # eerder: het begin overslaan, anders speelt de geluidskaart dat gewoon af
                    s.SetActualDataLength(0)
                    a.value = b.value = 0
                    s.SetTime(ctypes.byref(a), ctypes.byref(b))
                    self.skipped += 1
                    return
                s.SetTime(ctypes.byref(a), ctypes.byref(b))
        if self.fmt and (self.loud.norm or self.loud.night):
            p, n = ctypes.c_void_p(), s.GetActualDataLength()
            s.GetPointer(ctypes.byref(p))
            if n > 0 and p.value:
                out = self.loud.process(ctypes.string_at(p.value, n), *self.fmt)
                ctypes.memmove(p.value, out, n)

    def close(self):
        if self.grab is not None:
            try:
                self.grab.SetCallback(None, 0)
            except Exception:
                pass
        self.grab = self.cb = None
