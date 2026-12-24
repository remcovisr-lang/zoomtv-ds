"""Test op de pc: twee zenders tegelijk, klein en op het andere scherm. Met een nagemaakte provider op deze
pc zelf (geen verbinding met de echte). Het beeld toont de tijd als 7 witte/zwarte vakken. Resultaat: tweedetest.log."""
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "tweedetest.log"), "w", encoding="utf-8", buffering=1)
DATA = open(os.path.join(HERE, "tests", "klok.ts"), "rb").read()


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        n, t0 = 0, time.time()                                  # per kijker, anders begint de eerste opnieuw als de tweede komt
        try:
            while n < len(DATA):                                 # 10 s vooruit, daarna op normale snelheid
                m = min(len(DATA), int((time.time() - t0 + 10) * len(DATA) / 90) // 188 * 188)
                self.wfile.write(DATA[n:m])
                n = m
                time.sleep(0.05)
            time.sleep(30)
        except OSError:
            pass


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = QApplication(sys.argv)
    import iptv_core as core
    import tweedebeeld
    import ui_theme
    ui_theme.apply_theme("indigo")
    url = f"http://127.0.0.1:{srv.server_address[1]}/live/klok"

    class Main(QWidget):                              # net genoeg van het hoofdvenster
        s = {"accounts": [{"name": "A"}, {"name": "B"}], "account": 0, "tweede": {"account": 1}, "ds_renderer": "madvr"}
        channels, vod = [], None

        def max_connections(self):
            return 1

        def now_next(self, c):
            return None, None

        def osd(self, *a):
            log(f"melding: {a[0]}")
    w = Main(None, Qt.WindowStaysOnTopHint)
    w.setWindowTitle("ZoomTV DS tweede-beeld-test - sluit vanzelf")
    w.setStyleSheet("background:black")
    w.video = QWidget(w)
    w.video.setAttribute(Qt.WA_NativeWindow)
    w.video.idle = False
    w.resize(960, 540)
    w.video.resize(960, 540)
    w.show()
    w.player = p = d.DSPlayer(w.video, log)
    p["volume"] = 0
    t = tweedebeeld.SecondWindow(w, log)
    t.chans[1] = [core.Channel(name=f"Zender {n}", url=url + f"{n}.ts") for n in (1, 2)]
    bad, mem = [0], {}

    def shown(v):
        pt = v.mapToGlobal(QPoint(0, 0)) - v.screen().geometry().topLeft()
        im = v.screen().grabWindow(0, pt.x(), pt.y(), v.width(), v.height()).toImage()
        k, va = im.width(), 16 / 9
        hh = k / va                                       # beeld gecentreerd in het venster
        y0 = (im.height() - hh) / 2
        if y0 < -2:
            k, y0 = im.height() * va, 0
        x0 = (im.width() - k) / 2
        return sum((im.pixelColor(int(x0 + (105 + i * 170) / 1280 * k), int(y0 + 325 / 1280 * k)).lightness() > 128) << i
                   for i in range(7))

    def check(name):
        for who, v, pl in (("groot", w.video, p), ("tweede", t.video, t.player)):
            s, pos = shown(v), pl.position() if pl else None
            ok = pos is not None and pos > 1 and abs(s + 0.5 - pos) < 1.3
            bad[0] += not ok
            if not ok:
                pt = v.mapToGlobal(QPoint(0, 0)) - v.screen().geometry().topLeft()
                v.screen().grabWindow(0, pt.x(), pt.y(), v.width(), v.height()).save(
                    os.path.join(HERE, "tests", f"fout_{len(os.listdir(os.path.join(HERE, 'tests')))}_{who}.png"))
            log(f"{'GOED' if ok else 'FOUT'} {name}, {who}: beeld toont {s} s, positie {pos and round(pos, 2)}, {t.geometry().getRect()}")

    def check1(name):
        s, pos = shown(w.video), p.position()
        ok = pos is not None and abs(s + 0.5 - pos) < 1.3
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: beeld toont {s} s, positie {pos and round(pos, 2)}")

    def sound(name, big, small):
        a = (p.cached("mute")[1] in (False, None), t.sound())
        bad[0] += a != (big, small)
        log(f"{'GOED' if a == (big, small) else 'FOUT'} {name}: geluid groot {a[0]}, tweede {a[1]}")

    def still(name, most):
        d_ = abs(t.player.position() - mem["p"])
        bad[0] += d_ > most
        log(f"{'GOED' if d_ <= most else 'FOUT'} {name}: tweede beeld schoof {d_:.2f} s op")

    def lag(name, lo, hi):
        ok = lo < t.behind() < hi
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name}: tweede beeld {t.behind():.1f} s achter live, tijden {t.seek_range()}")

    def other():
        s = t._other()
        log("ander scherm: " + (s.name() if s else "GEEN"))
        t.show_on(s or w.screen(), True)
    steps = [(4000, lambda: p.play(url + ".ts")), (300, lambda: (t.show_on(w.screen(), False), t.open_accounts(1))),
             (6000, lambda: t.play(t.shown[0])), (100, lambda: check("klein venster")), (100, lambda: sound("begin", True, False)),
             (400, t.toggle_sound), (100, lambda: sound("na de geluidsknop", False, True)),
             (4000, other), (100, lambda: check("heel scherm op het andere scherm")),
             (2500, lambda: check("heel scherm, 4 s later")),
             (2500, lambda: t.zap(1)), (3500, lambda: check("2,5 s na zappen")), (100, lambda: check("6 s na zappen")),
             (300, lambda: mem.update(p=t.player.position())), (3000, t.toggle_pause),
             (100, lambda: still("gepauzeerd", 0.5)), (3000, t.toggle_pause), (100, lambda: check("na de pauze verder")),
             (3500, lambda: t.jump(-10)), (100, lambda: check("10 s terug")), (100, lambda: lag("10 s terug", 5, 40)),
             (3500, t.go_live), (100, lambda: check("naar live")), (100, lambda: lag("naar live", -1, 0.1)),
             (3000, lambda: t.show_on(w.screen(), False)), (4000, lambda: check("weer klein")), (100, lambda: check("weer klein, 4 s later")),
             (100, lambda: (mem.update(t=time.time()), t.close())), (1500, lambda: None),
             (100, lambda: log(f"{'GOED' if time.time() - mem['t'] < 3 and not t.isVisible() else 'FOUT'} sluiten in {time.time() - mem['t']:.1f} s, dicht: {not t.isVisible()}")),
             (1000, lambda: check1("groot na sluiten")), (100, lambda: sound("na sluiten", True, False)), (100, lambda: log(f"KLAAR, {bad[0]} fout"))]

    def nxt(i=0):
        if i >= len(steps):
            p.terminate()
            return app.quit()
        try:
            steps[i][1]()
        except Exception:
            import traceback
            bad[0] += 1
            log(f"FOUT stap {i}: {traceback.format_exc()}")
        QTimer.singleShot(steps[i][0], lambda: nxt(i + 1))
    QTimer.singleShot(1200, nxt)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
