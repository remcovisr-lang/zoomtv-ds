"""Test op de pc: ondertitels van een tv-zender (DVB-plaatje en teletekst 888) en de teletekst-lezer, met een nagemaakte zender
op deze pc zelf. Kijkt op het scherm of alles op het juiste moment te zien is. Resultaat: ttxtest.log."""
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [HERE, os.path.join(HERE, "tests")]
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
import dssubs                                                    # noqa: E402
import teletekst                                                 # noqa: E402
import tvmaker                                                   # noqa: E402
import zoomtv as z                                               # noqa: E402
from PySide6.QtCore import QPoint, QRect, Qt, QTimer             # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter        # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "ttxtest.log"), "w", encoding="utf-8", buffering=1)
DATA = b""


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


def tekst(t):
    """Ondertitelplaatje: 1 = zwart vlak, 3 = witte letters"""
    im = QImage(600, 44, QImage.Format_RGB32)
    im.fill(QColor("#404040"))
    p = QPainter(im)
    p.setFont(QFont("Arial", 20, QFont.Bold))
    p.setPen(QColor("white"))
    p.drawText(QRect(0, 0, 600, 44), Qt.AlignCenter, t)
    p.end()
    return [3 if im.pixelColor(x, y).red() > 150 else 1 for y in range(44) for x in range(600)], 600, 44


class S(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        n, t0 = 0, time.time()
        try:
            while n < len(DATA):
                m = min(len(DATA), int((time.time() - t0 + 6) * len(DATA) / 90) // 188 * 188)
                self.wfile.write(DATA[n:m])
                n = m
                time.sleep(0.05)
            time.sleep(30)
        except OSError:
            pass


class Stub(QWidget):
    """Net genoeg hoofdvenster voor de ondertitellaag."""
    SUB_SIZES, SUB_POS, SUB_PRESETS = z.MainWindow.SUB_SIZES, z.MainWindow.SUB_POS, z.MainWindow.SUB_PRESETS
    sub_val, sub_options = z.MainWindow.sub_val, z.MainWindow.sub_options
    _sub_aliases = staticmethod(z.MainWindow._sub_aliases)

    def __init__(self):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.s, self.player, self.player_mode = {"sub_style": 3}, None, True
        self.setWindowTitle("ZoomTV DS teleteksttest - sluit vanzelf")
        self.resize(960, 540)
        self.video = QWidget(self)
        self.video.setAttribute(Qt.WA_NativeWindow)
        self.video.setGeometry(0, 0, 960, 540)
        self.video.idle = False
        self.show()


def main():
    global DATA
    app = QApplication(sys.argv)
    tmp = os.path.join(tempfile.gettempdir(), "zoomtvds_ttxtest.ts")
    t0 = time.time()
    tvmaker.build(os.path.join(HERE, "tests", "klok.ts"), tmp, tvmaker.events(tekst))
    with open(tmp, "rb") as f:
        DATA = f.read()
    os.remove(tmp)
    log(f"testzender gemaakt in {time.time() - t0:.1f} s, {len(DATA) >> 20} MB")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w, bad = Stub(), [0]
    w.osd, w.save_now = lambda *a: log(f"melding: {a[0]}"), lambda: None
    p = w.player = d.DSPlayer(w.video, log)
    p["volume"] = 0
    w.layer = dssubs.make_layer(w)
    w._ttx = teletekst.Reader(w, log)

    def grab():
        pt = w.mapToGlobal(QPoint(0, 0)) - w.screen().geometry().topLeft()
        return w.screen().grabWindow(0, pt.x(), pt.y(), 960, 540).toImage()

    def count(im, test, y0, y1):
        return sum(test(im.pixelColor(x, y)) for y in range(int(im.height() * y0), int(im.height() * y1), 2) for x in range(0, im.width(), 2))

    def white(c):
        return c.red() > 200 and c.green() > 200 and c.blue() > 200

    def yellow(c):
        return c.red() > 200 and c.green() > 180 and c.blue() < 130

    def blue(c):
        return c.blue() > 200 and c.red() < 110 and c.green() < 130

    def check(name, ok, extra=""):
        bad[0] += not ok
        log(f"{'GOED' if ok else 'FOUT'} {name} (positie {p.position()}) {extra}")

    def at(t, fn):
        """fn zodra de zender op tijd t is"""
        t1 = time.time()

        def look():
            pos = p.position()
            if pos is not None and pos >= t or time.time() - t1 > 25:
                return fn()
            QTimer.singleShot(30, look)
        look()

    def dvb_on():
        tr = [(t["lang"], t.get("codec"), t.get("hoh")) for t in p.subs.tracks]
        check("sporen gevonden, DVB vanzelf gekozen", len(tr) == 2 and p["sid"] == p.subs.tracks[0]["id"], str(tr))
        n = count(grab(), white, 0.85, 1)
        check("DVB-ondertitel in beeld", n > 150, f"wit {n}")
        at(5.5, dvb_off)

    def dvb_off():
        n = count(grab(), white, 0.85, 1)
        check("DVB-ondertitel weer weg", n < 20, f"wit {n}")
        p["sid"] = p.subs.tracks[1]["id"]
        at(7.8, ttx_on)

    def ttx_on():
        n = count(grab(), yellow, 0.6, 1)
        check("teletekst-ondertitel 888 in kleur", n > 60, f"geel {n}, tekst {p.subs.at(p.position())}")
        at(10.2, ttx_off)

    def ttx_off():
        n = count(grab(), yellow, 0.6, 1)
        check("teletekst-ondertitel weer weg", n < 10, f"geel {n}")
        w._ttx.toggle()
        QTimer.singleShot(900, reader)

    def reader():
        n = count(grab(), blue, 0, 0.5)
        check("teletekst-lezer pagina 100", n > 300 and w._ttx.src == "zender", f"blauw {n}, pagina's {p.ttx.nums()}")
        for k in "601":
            w._ttx.key(k)
        check("pagina 601", w._ttx.page == "601" and bool(w._ttx.rows))
        w._ttx.key("ESC")
        at(14.5, back)

    def back():
        n = count(grab(), white, 0, 0.3)
        check("lezer dicht, 888 bovenin", n > 60, f"wit {n}")
        w._ttx.toggle()
        w._ttx.set_source("nos")
        w._ttx.go("101")
        QTimer.singleShot(5000, nos)

    def nos():
        r = w._ttx.rows
        check("NOS Teletekst via internet", bool(r), w._ttx.note or repr("".join(c[0] if isinstance(c[0], str) else "#" for c in r[0])))
        log(f"KLAAR, {bad[0]} fout")
        p.terminate()
        app.quit()

    def start():
        p.set_renderer("madvr")
        p.play(f"http://127.0.0.1:{srv.server_address[1]}/live/a/b/1.ts")
        at(3.2, dvb_on)
    QTimer.singleShot(1000, start)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
