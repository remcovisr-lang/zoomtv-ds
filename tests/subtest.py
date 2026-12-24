"""Kijkt op de pc of ondertitels uit een mkv gelezen en over het beeld getekend worden. Resultaat: subtest.log."""
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import dsengine as d                                             # noqa: E402
import dssubs                                                    # noqa: E402
import zoomtv as z                                               # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer                    # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget              # noqa: E402

F = open(os.path.join(HERE, "subtest.log"), "w", encoding="utf-8", buffering=1)


def log(t):
    F.write(time.strftime("%H:%M:%S ") + t + "\n")


class Stub(QWidget):
    """Net genoeg hoofdvenster voor de ondertitellaag."""
    SUB_SIZES, SUB_POS, SUB_PRESETS = z.MainWindow.SUB_SIZES, z.MainWindow.SUB_POS, z.MainWindow.SUB_PRESETS
    sub_val, sub_options = z.MainWindow.sub_val, z.MainWindow.sub_options
    _sub_aliases = staticmethod(z.MainWindow._sub_aliases)

    def __init__(self):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.s, self.player = {"sub_style": 3}, None
        self.setWindowTitle("ZoomTV DS ondertiteltest - sluit vanzelf")
        self.resize(960, 540)
        self.video = QWidget(self)
        self.video.setAttribute(Qt.WA_NativeWindow)
        self.video.setGeometry(0, 0, 960, 540)
        self.video.idle = False
        self.show()


def main():
    app = QApplication(sys.argv)
    w = Stub()
    bad = [0]

    def grab(name):
        pt = w.mapToGlobal(QPoint(0, 0)) - w.screen().geometry().topLeft()
        im = w.screen().grabWindow(0, pt.x(), pt.y(), 960, 540).toImage()
        n = [0, 0]
        for y in range(int(im.height() * 0.7), im.height(), 2):
            for x in range(0, im.width(), 2):
                c = im.pixelColor(x, y)
                n[0] += c.red() > 200 and c.green() > 180 and c.blue() < 130          # gele letters
                n[1] += c.lightness() < 30                                            # zwarte rand
        ok = n[0] > 100 and n[1] > 50
        bad[0] += not ok
        p = w.player
        log(f"{'GOED' if ok else 'FOUT'} {name}: geel {n[0]}, zwart {n[1]}, positie {p.position()}, spoor {p['sid']}, "
            f"tekst {p.subs.at(p.position())}, sporen {[(t['lang'], len(p.subs.cues[t['id']])) for t in p.subs.tracks]}")

    def start(r):
        w.player.set_renderer(r)
        w.player.play(os.path.join(HERE, "tests", "ondertitel.mkv"))
    w.player = d.DSPlayer(w.video, log)
    w.player["volume"] = 0
    w.layer = dssubs.make_layer(w)

    def when(fn, t=0):
        """wachten tot er een ondertitel hoort te staan"""
        p = w.player.position()
        if (p is None or not 0.75 < p % 2 < 1.4) and t < 200:
            return QTimer.singleShot(40, lambda: when(fn, t + 1))
        QTimer.singleShot(120, fn)

    def step(i=0):
        rs = ("madvr", "mpcvr", "evr")
        if i == len(rs):
            log(f"KLAAR, {bad[0]} fout")
            w.player.terminate()
            return app.quit()
        start(rs[i])

        def one():
            grab(rs[i])
            w.player.command("seek", "40", "absolute")
            QTimer.singleShot(1500, lambda: when(lambda: (grab(rs[i] + " na sprong naar 40 s"), step(i + 1))))
        QTimer.singleShot(2500, lambda: when(one))
    QTimer.singleShot(1000, step)
    app.exec()


try:
    main()
except Exception:
    import traceback
    log("FOUT " + traceback.format_exc())
