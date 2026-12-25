"""Test op de pc: gelijk volume, nachtmodus, vertraging en geluidsapparaat kiezen. Een deel is stil (volume 0), daarna ongeveer
20 seconden zachte piepjes: daarmee wordt gemeten of het geluid echt eerder of later komt. Resultaat: geluidtest.log."""
import ctypes
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import Qt, QTimer                            # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "geluidtest.log"), "w", encoding="utf-8", buffering=1)
DATA = {n: open(os.path.join(HERE, "tests", n), "rb").read() for n in ("luid.ts", "puls.ts")}
SECS = {"luid.ts": 30, "puls.ts": 60}


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        name = self.path.rsplit("/", 1)[-1]
        data = DATA[name]
        self.send_response(200)
        self.end_headers()
        n, t0 = 0, time.time()
        try:
            while n < len(data):
                m = min(len(data), int((time.time() - t0 + 8) * len(data) / SECS[name]) // 188 * 188)
                self.wfile.write(data[n:m])
                n = m
                time.sleep(0.03)
            time.sleep(60)
        except OSError:
            pass


def meter():
    """Piekmeter van het standaard geluidsapparaat (wat er echt uit komt)"""
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
    P, V = ctypes.POINTER, ctypes.c_void_p

    class Dev(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], P(GUID)), (["in"], ctypes.c_ulong), (["in"], V), (["in"], P(V)))]

    class Enum(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], V), (["in"], V), (["in"], V)),
                     COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int), (["in"], ctypes.c_int), (["in"], P(P(Dev))))]

    class Met(IUnknown):
        _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["in"], P(ctypes.c_float)))]
    en = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=Enum)
    dev, p = P(Dev)(), V()
    en.GetDefaultAudioEndpoint(0, 0, ctypes.byref(dev))
    dev.Activate(ctypes.byref(Met._iid_), 23, None, ctypes.byref(p))
    m = ctypes.cast(p, P(Met))

    def read():
        f = ctypes.c_float()
        m.GetPeakValue(ctypes.byref(f))
        return f.value
    return read


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = QApplication(sys.argv)
    w = QWidget(None, Qt.WindowStaysOnTopHint)
    w.setWindowTitle("ZoomTV DS geluidtest - sluit vanzelf")
    w.setStyleSheet("background:black")
    w.setAttribute(Qt.WA_NativeWindow)
    w.resize(640, 360)
    w.show()
    lines = []
    p = d.DSPlayer(w, lambda t: (lines.append(t), log(t)))
    p["volume"] = 0
    bad, st = [0], {}

    def check(name, ok, extra=""):
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name} {extra}")

    def play(name):
        p.play(f"http://127.0.0.1:{srv.server_address[1]}/live/a/b/{name}")

    def level():
        return p.cached("audio-level")[1] or [0, 0]

    def quiet():
        st["a"] = level()
        log(f"zacht stuk: erin {st['a'][0]}, eruit {st['a'][1]} dB (positie {p.position()})")

    def loud():
        a, b = st["a"], level()
        check("gelijk volume", b[0] - a[0] > 15 and abs(b[1] - a[1]) < 6, f"hard stuk: erin {b[0]}, eruit {b[1]} dB: verschil {b[0] - a[0]:.0f} -> {b[1] - a[1]:.0f} dB")
        st["p"], st["t"], st["n"] = p.position(), time.time(), len(lines)
        p["af"] = "night"

    def live():
        gone = p.position() - st["p"] - (time.time() - st["t"])
        check("nachtmodus aan zonder onderbreking", abs(gone) < 0.4 and not any("geopend" in x for x in lines[st["n"]:]), f"verschil {gone:.2f} s")

    def devs():
        ds = [x["name"] for x in p.cached("audio-device-list")[1] or []]
        check("geluidsapparaten gevonden", bool(ds), str(ds))
        st["n"] = len(lines)
        p["audio-device"] = ds[0] if ds else "auto"
        st["d"] = ds[0][3:] if ds else "?"

    def dev_ok():
        t = " ".join(lines[st["n"]:])
        check("apparaat gekozen", "filters: " in t and st["d"][:20] in t and "niet" not in t.replace("niet aangesloten", ""), st["d"])
        a = p.position()
        QTimer.singleShot(1000, lambda: check("speelt door", 0.6 < p.position() - a < 1.5, f"{p.position() - a:.2f} s"))
        QTimer.singleShot(1200, lambda: p.__setitem__("audio-device", "ds/Bestaat niet"))

    def dev_gone():
        a = p.position()
        QTimer.singleShot(1000, lambda: check("onbekend apparaat: standaard", 0.6 < p.position() - a < 1.5 and any("is er nu niet" in x for x in lines)))

    def onset(delay):
        """Wanneer in de 2 seconden komt het piepje echt uit de geluidskaart? (0 = gelijk met het beeld)"""
        read, bins = st.setdefault("meter", None) or meter(), [0.0] * 100
        st["meter"] = read
        t0 = time.time()
        while time.time() - t0 < 6.2:
            app.processEvents()
            pos = p.position()
            if pos is not None:
                k = int(pos % 2 * 50) % 100
                bins[k] = max(bins[k], read()) if bins[k] else read()
            time.sleep(0.004)
        top, low = max(bins), sorted(bins)[50]
        on = [k for k in range(100) if bins[k] > (top + low) / 2 and bins[k - 1] <= (top + low) / 2]
        if top < low * 2 + 0.001 or not on:
            return None, top, low
        s = max(on, key=lambda k: sum(bins[(k + j) % 100] for j in range(8)))
        v = s / 50
        return (v if v < 1.2 else v - 2), top, low

    def measure(delay):
        v, top, low = onset(delay)
        st[delay] = v
        log(f"vertraging {delay:+.1f} s: piepje op {v} s (piek {top:.3f}, rust {low:.3f})")
        if delay and v is not None and st.get(0) is not None:
            check(f"vertraging {delay:+.1f} s", abs(v - st[0] - delay) < 0.13, f"gemeten {v - st[0]:+.2f} s")
        elif delay:
            check(f"vertraging {delay:+.1f} s", False, "niet te meten (ander geluid op de pc?)")

    def zap():
        """De testzender is nu stilgevallen: zappen mag dan niet blijven hangen"""
        st["z"] = time.time()
        st["n"] = len(lines)
        play("puls.ts")

        def look():
            sec = time.time() - st["z"]
            if any("totaal" in x for x in lines[st["n"]:]) or sec > 25:
                return check("zappen na een stilgevallen zender", sec < 2.5, f"{sec:.1f} s")
            QTimer.singleShot(50, look)
        look()

    def done():
        log(f"KLAAR, {bad[0]} fout")
        p.terminate()
        app.quit()
    steps = [(10500, lambda: (p.__setitem__("af", "norm"), play("luid.ts"))), (8500, quiet), (2000, loud), (100, live),
             (2500, devs), (3000, dev_ok), (1500, dev_gone), (2500, zap),
             (3000, lambda: (p.__setitem__("audio-device", "auto"), p.__setitem__("af", ""), p.__setitem__("volume", 35))),
             (100, lambda: measure(0)), (2500, lambda: p.__setitem__("audio-delay", 0.4)), (100, lambda: measure(0.4)),
             (2500, lambda: p.__setitem__("audio-delay", -0.4)), (100, lambda: measure(-0.4)), (100, done)]

    def nxt(i=0):
        if i >= len(steps):
            return
        try:
            steps[i][1]()
        except Exception:
            import traceback
            bad[0] += 1
            log(f"FOUT stap {i}: {traceback.format_exc()}")
        QTimer.singleShot(steps[i][0], lambda: nxt(i + 1))
    QTimer.singleShot(1500, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
