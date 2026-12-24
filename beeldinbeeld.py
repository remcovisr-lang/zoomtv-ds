"""ZoomTV - beeld-in-beeld: een tweede zender in een klein zwevend venster (zonder geluid).

- Openen: rechtsklik op een zender > Beeld-in-beeld.
- ⇄ (of dubbelklik op het balkje) = wisselen met het grote beeld (geluid wisselt mee).
- Slepen aan het balkje = verplaatsen, hoekje rechtsonder = groter/kleiner, × = sluiten.
Let op: een tweede zender is een tweede verbinding met je provider. Staat je abonnement maar één
verbinding toe, dan kan de provider een van beide stoppen.
"""
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

import ui_theme as T


class _Video(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setStyleSheet("background:black;")


class _Bar(QWidget):
    """Balkje onder het kleine beeld: naam, wisselen, sluiten. Slepen aan het balkje = verplaatsen.
    (Op het beeld zelf kan dat niet: daar krijgt mpv de muis.)"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._drag = None
        self.setCursor(Qt.SizeAllCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.win.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.win.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        self.win.swap()


class PipWindow(QWidget):
    def __init__(self, main):
        super().__init__(main, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        from PySide6.QtWidgets import QHBoxLayout, QToolButton, QSizeGrip
        self.main = main
        self.setWindowTitle("Beeld-in-beeld — ZoomTV")
        self.setObjectName("Pip")
        self.setStyleSheet(f"#Pip {{ background:{T.OSD_SOLID}; border:1px solid {T.LINE}; }}"
                           f"QLabel {{ color:{T.TEXT}; background:transparent; }}"
                           "QToolButton { background:transparent; border:none; color:white; font-size:12pt;"
                           " padding:2px 8px; border-radius:6px; }"
                           "QToolButton:hover { background:white; color:black; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.video = _Video(self)
        lay.addWidget(self.video, 1)
        bar = _Bar(self)
        bar.setFixedHeight(30)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 0, 2, 0)
        bl.setSpacing(2)
        self.label = QLabel("")
        bl.addWidget(self.label, 1)
        sw = QToolButton()
        sw.setText("⇄")
        sw.setToolTip("Wisselen met het grote beeld (ook: dubbelklik op dit balkje)")
        sw.setCursor(Qt.PointingHandCursor)
        sw.clicked.connect(self.swap)
        cl = QToolButton()
        cl.setText("×")
        cl.setToolTip("Beeld-in-beeld sluiten")
        cl.setCursor(Qt.PointingHandCursor)
        cl.clicked.connect(self.close_pip)
        bl.addWidget(sw)
        bl.addWidget(cl)
        bl.addWidget(QSizeGrip(self), 0, Qt.AlignBottom | Qt.AlignRight)
        lay.addWidget(bar)
        self.player = None
        self.index = None

    # ---------------------------------------------------------------- afspelen
    def _ensure_player(self):
        if self.player is not None:
            return True
        try:
            kw = dict(wid=str(int(self.video.winId())), vo="gpu-next,gpu", hwdec="auto-safe",
                      input_default_bindings=False, input_vo_keyboard=False, input_cursor=False, osc=False,
                      idle=True, load_scripts=False, ytdl=False, mute=True, cache="yes")
            if self._win():
                kw["gpu_api"] = "d3d11"
            self.player = self.main.mpv.MPV(**kw)
            self.player["user-agent"] = self.main.s.get("user_agent") or "VLC/3.0.21 LibVLC/3.0.21"
        except Exception as e:
            self.player = None
            self.main.osd(f"Beeld-in-beeld kon niet starten: {e}", 4000)
            return False
        return True

    @staticmethod
    def _win():
        import sys
        return sys.platform == "win32"

    def play(self, i):
        m = self.main
        if not (0 <= i < len(m.channels)):
            return
        if not self.isVisible():
            self._place_default()
            self.show()
        if not self._ensure_player():
            self.hide()
            return
        c = m.channels[i]
        self.index = i
        try:
            self.player["mute"] = True
            self.player.play(c.url)
        except Exception as e:
            m.osd(f"Beeld-in-beeld: {e}", 4000)
            return
        self.label.setText(f"{c.number}  {c.name}")

    def swap(self):
        """Klein en groot beeld wisselen (het geluid gaat mee met het grote beeld)."""
        m = self.main
        if self.index is None or m.current is None or m.vod is not None:
            return
        big, small = m.current, self.index
        m.play(small)
        self.play(big)

    def close_pip(self):
        p, self.player = self.player, None
        self.index = None
        self.hide()
        if p is not None:
            threading.Thread(target=lambda: _safe_terminate(p), daemon=True, name="pip-stop").start()

    def _place_default(self):
        g = self.main.screen().availableGeometry()
        w = int(g.width() * 0.22)
        h = int(w * 9 / 16) + 30
        self.setGeometry(g.right() - w - 30, g.bottom() - h - 110, w, h)


def _safe_terminate(p):
    try:
        p.terminate()
    except Exception:
        pass
