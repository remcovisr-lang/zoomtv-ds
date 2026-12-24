"""Zelftest van de DirectShow-speler op de pc (dstest.bat). Opent testvideo, laatst gekeken zenders en een film,
meet de opentijd en kijkt in het venster zelf of er echt (bewegend) beeld staat. Resultaat: dstest.log.
Gebruikt de verbinding van het abonnement: ZoomTV en ZoomTV DS moeten dicht zijn. Logt geen adressen of namen."""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import config                                                    # noqa: E402
import dsengine                                                  # noqa: E402
import iptv_core as core                                         # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "dstest.log"), "w", encoding="utf-8", buffering=1)


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


def main():
    app = QApplication(sys.argv)
    win = QWidget(None, Qt.WindowStaysOnTopHint)
    win.setWindowTitle("ZoomTV DS zelftest - even laten staan, sluit vanzelf")
    win.setStyleSheet("background:black")
    win.setAttribute(Qt.WA_NativeWindow)
    win.resize(960, 540)
    win.show()
    s = config.load_settings()
    ua = s.get("user_agent") or core.DEFAULT_UA
    p = dsengine.DSPlayer(win, log)
    p["user-agent"] = ua
    p["volume"] = 5
    hist = [u for u in s.get("history", []) if u.startswith("http")][:6]
    films = [u for u in s.get("vod_pos", {}) if u.startswith("http")][:2]
    tv = os.path.join(HERE, "testvideo.mp4")
    jobs = [(f"testvideo {r}", tv, r) for r in dsengine.RENDERERS]
    if "geduld" in sys.argv:            # helpt het om bij een trage provider snel opnieuw te vragen?
        jobs += [(f"zender {n + 1} {g}", u, "madvr") for k in (1, 2) for g in ("geduldig", "opnieuw", "geduldig",
                 "opnieuw") for n, u in enumerate(hist[:4])][:28]
    else:
        jobs += [(f"zender {n + 1} ronde {k}", u, "madvr") for k in (1, 2) for n, u in enumerate(hist)]
    jobs += [(f"zender 1 {r}", u, r) for r in ("mpcvr", "evr") for u in hist[:1]]
    jobs += [(f"film {n + 1}", u, "madvr") for n, u in enumerate(films)]
    log(f"{len(hist)} zenders, {len(films)} films")
    st = {"i": -1, "t": 0, "grab": None, "ok": 0, "live": 0}

    def grab():
        pt = win.mapToGlobal(QPoint(0, 0)) - win.screen().geometry().topLeft()
        im = win.screen().grabWindow(0, pt.x(), pt.y(), win.width(), win.height()).toImage().scaled(48, 27)
        return [im.pixelColor(x, y).lightness() for y in range(27) for x in range(48)]

    def nxt():
        st["i"] += 1
        if st["i"] >= len(jobs):
            log(f"KLAAR: {st['ok']} van {len(jobs)} met beeld")
            p.terminate()
            app.quit()
            return
        name, url, r = jobs[st["i"]]
        log(f"--- {name}")
        p.command("stop")
        p._send(["patience", 25] if "geduldig" in name else ["patience", 2.5, 2.5, 25])
        p.set_renderer(r)
        st.update(t=time.time(), first=None, grab=None)
        p.play(url)

    def tick():
        if st["i"] < 0 or st["i"] >= len(jobs):
            return
        el = time.time() - st["t"]
        pos = p.cached("time-pos")[1]
        if st["first"] is None and pos and pos > 0.05 and not p.cached("ds-opening")[1]:
            st["first"] = el
            st["at"] = time.time()
        if st["first"] is not None:
            since = time.time() - st["at"]
            if since > 2 and st["grab"] is None:
                st["grab"] = grab()
            elif since > 4:
                a, b = st["grab"], grab()
                diff = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
                spread = max(b) - min(b)
                ok = spread > 20
                st["ok"] += ok
                vp = p.cached("video-params")[1]
                log(f"RESULTAAT {jobs[st['i']][0]}: {'BEELD' if ok else 'ZWART'} (contrast {spread}, beweging {diff:.1f}) "
                    f"loopt na {st['first']:.1f} s, bron {vp and (vp['w'], vp['h'])}, {p.cached('current-vo')[1]}")
                nxt()
                return
        if el > 40:
            log(f"RESULTAAT {jobs[st['i']][0]}: NIET GESTART binnen 40 s")
            nxt()
    t = QTimer()
    t.timeout.connect(tick)
    t.start(100)
    QTimer.singleShot(1500, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
