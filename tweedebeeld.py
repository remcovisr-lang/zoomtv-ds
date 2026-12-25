"""ZoomTV DS - tweede beeld: nog een zender tegelijk, klein in de hoek of vullend op een ander scherm.

Heeft een eigen speler-proces en een eigen account: met twee providers kijk je dus twee zenders zonder dat ze elkaar de
verbinding afpakken. Het venster is volledig los te bedienen (zenderlijst, zappen, geluid)."""
import vangnet
import datetime as dt
import sys
import threading
import time

import iptv_core as core
import ui_theme as T
from config import ACCOUNT_KEYS, DEFAULTS, ZOOM_MODES
from controls import ControlBar, JumpSlider
from PySide6.QtCore import QEvent, QPoint, QRect, QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QMenu, QSlider,
                               QToolButton, QVBoxLayout, QWidget)

ALL, FAV = "Alle zenders", "★ Favorieten"


class _Video(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setStyleSheet("background:black;")


class _Layer(QWidget):
    """Doorzichtige laag precies over het beeld: vangt de muis en draagt de bediening (madVR tekent in een ander proces)."""

    def __init__(self, win):
        super().__init__(win, Qt.Tool | Qt.FramelessWindowHint)
        self.win = win
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self._drag = self._size = None

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))
        p.end()

    def _corner(self, pos):
        return not self.win.big and pos.x() > self.width() - 22 and pos.y() > self.height() - 22

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.win.hide_panel()
        g = e.globalPosition().toPoint()
        if self._corner(e.position()):
            self._size = (g, self.win.size())
        elif not self.win.big:
            self._drag = g - self.win.pos()

    def mouseMoveEvent(self, e):
        self.win.wake()
        g = e.globalPosition().toPoint()
        if self._size:
            w = max(320, self._size[1].width() + g.x() - self._size[0].x())
            self.win.resize(w, round(w * 9 / 16))
        elif self._drag is not None:
            self.win.move(g - self._drag)
        else:
            self.setCursor(Qt.SizeFDiagCursor if self._corner(e.position()) else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self._drag is not None or self._size:
            self.win.remember()
        self._drag = self._size = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = None
            self.win.toggle_big()

    def wheelEvent(self, e):
        self.win.change_volume(5 if e.angleDelta().y() > 0 else -5)

    def contextMenuEvent(self, e):
        self.win.menu(e.globalPos())

    def keyPressEvent(self, e):
        self.win.key(e)


class Bar(QWidget):
    """Dezelfde bedieningsbalk als bij het grote beeld: knoppen, pictogrammen en kleuren komen uit controls.py en het thema."""
    _opaque, compact = False, False
    _btn, _apply_scale = ControlBar._btn, ControlBar._apply_scale

    def __init__(self, win, parent):
        super().__init__(parent)
        self.win, self._scale, self.dragging, self.menu_open = win, None, False, False
        self.setMouseTracking(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame(self)
        self.frame.setObjectName("CtlBar")
        self.frame.setMouseTracking(True)
        outer.addWidget(self.frame)
        v = QVBoxLayout(self.frame)
        v.setContentsMargins(16, 10, 16, 10)
        v.setSpacing(6)

        def lab(name, text=""):
            q = QLabel(text)
            q.setObjectName(name)
            return q
        info = QHBoxLayout()
        self.logo, self.chan, self.now = QLabel(), lab("CtlChan"), lab("CtlNow")
        self.logo.setAlignment(Qt.AlignCenter)
        self.now.setMinimumWidth(20)
        self.chan.setMinimumWidth(20)
        self.time, self.clock = lab("CtlTime"), lab("CtlClock")
        info.addWidget(self.logo)
        info.addWidget(self.chan)
        info.addSpacing(14)
        info.addWidget(self.time)
        info.addWidget(self.now, 1)
        info.addWidget(self.clock)
        v.addLayout(info)

        prog = QHBoxLayout()
        self.pos_lbl, self.dur_lbl, self.next_lbl = lab("CtlTime"), lab("CtlTime"), lab("CtlNext")
        self.next_lbl.setMinimumWidth(1)
        self.seek = JumpSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setFocusPolicy(Qt.NoFocus)
        self.seek.setCursor(Qt.PointingHandCursor)
        self.seek.sliderPressed.connect(lambda: setattr(self, "dragging", True))
        self.seek.sliderReleased.connect(self._jump)
        self.seek.hover_text = lambda val: win.when_text(self.span_time(val))
        self.span = None
        prog.addWidget(self.pos_lbl)
        prog.addWidget(self.seek, 1)
        prog.addWidget(self.dur_lbl)
        prog.addSpacing(12)
        prog.addWidget(self.next_lbl)
        v.addLayout(prog)

        row, B = QHBoxLayout(), self._btn
        row.setSpacing(4)
        self.b_prev = B("", "Vorige zender (pijl omhoog)", lambda: win.zap(-1), icon="prev")
        self.b_next = B("", "Volgende zender (pijl omlaag)", lambda: win.zap(1), icon="next")
        self.b_back = B("10", "10 seconden terug (pijl links)", lambda: win.jump(-10), icon="back")
        self.b_play = B("", "Pauze / afspelen (spatie)", win.toggle_pause, icon="pause")
        self.b_fwd = B("10", "10 seconden vooruit (pijl rechts)", lambda: win.jump(10), icon="fwd")
        self.b_live = B("LIVE", "Terug naar live (End)", win.go_live, icon="live")
        self.b_list = B("Zenders", "Zenderlijst (L)", win.toggle_panel, wide=True, icon="list")
        self.b_audio = B("Geluid", "Audiospoor kiezen (A)", lambda: self._popup(self.b_audio, win.audio_menu()), wide=True, icon="audio")
        self.b_zoom = B("Zoom", "Zoomstand (Z)", lambda: self._popup(self.b_zoom, win.zoom_menu()), wide=True, icon="zoom")
        self.b_mute = B("", "Geluid van beeld-in-beeld (M)", win.toggle_sound, icon="mute")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setCursor(Qt.PointingHandCursor)
        self.vol.setToolTip("Volume (of het muiswiel op het beeld)")
        self.b_scr = B("", "Naar het andere scherm (S)", win.other_screen, icon="guide2")
        self.b_big = B("", "Volledig scherm (F)", win.toggle_big, icon="fs")
        self.b_quit = B("", "Beeld-in-beeld sluiten", win.close, icon="close")
        self.b_quit.setObjectName("quit")
        for w in (self.b_prev, self.b_next, self.b_back, self.b_play, self.b_fwd, self.b_live, None, self.b_list, self.b_audio,
                  self.b_zoom, None, self.b_mute, self.vol, self.b_scr, self.b_big, self.b_quit):
            row.addStretch(1) if w is None else row.addWidget(w)
        v.addLayout(row)
        for w in self.findChildren(QWidget):
            w.setFocusPolicy(Qt.NoFocus)
            w.setMouseTracking(True)
            w.installEventFilter(win)
        self.installEventFilter(win)

    def sc(self):
        return max(0.55, min(1.7, self.win.height() / 1000.0))

    def fit(self, width):
        """Schaal, en wat er niet op past weg: eerst de tekst bij de knoppen, dan de minst belangrijke knoppen."""
        self._apply_scale()
        small = self.win.width() < 640
        wide = (self.b_list, self.b_audio, self.b_zoom)
        for b in (self.vol, self.b_live, self.b_back, self.b_fwd, self.b_prev, self.b_next, self.b_audio, self.b_zoom):
            b.setVisible(True)
        self.b_scr.setVisible(len(QApplication.screens()) > 1)
        self.logo.setVisible(not small and self.logo.pixmap() is not None and not self.logo.pixmap().isNull())
        for x in (self.clock, self.next_lbl, self.time):
            x.setVisible(not small)
        for b in (self.b_back, self.b_fwd):
            b.setText("10")
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for text in (True, False):
            for b in wide + (() if text else (self.b_back, self.b_fwd)):
                b.setText(b.property("full") if text else "")
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if text else Qt.ToolButtonIconOnly)
            self.frame.layout().activate()
            if self.frame.minimumSizeHint().width() <= width:
                break
        for b in (self.vol, self.b_audio, self.b_zoom, self.b_scr, self.b_fwd, self.b_back, self.b_live, self.b_prev):
            if self.frame.minimumSizeHint().width() <= width:
                break
            b.setVisible(False)
            self.frame.layout().activate()

    def span_time(self, val):
        return self.span[0] + (self.span[1] - self.span[0]) * val / 1000.0 if self.span else time.time()

    def _jump(self):
        self.dragging = False
        if self.span:
            self.win.jump_to(self.span_time(self.seek.value()))

    def _popup(self, btn, menu):
        self.menu_open = True
        menu.adjustSize()
        menu.exec(btn.mapToGlobal(QPoint(0, 0)) - QPoint(0, menu.sizeHint().height() + 6))
        self.menu_open = False
        self.win.wake()

    @staticmethod
    def _set(lab, text):
        if lab.text() != text:
            lab.setText(text)

    def refresh(self):
        w, now = self.win, time.time()
        c, (cur, nxt) = w.cur, w.prog
        self._set(self.clock, f"{dt.datetime.now():%H:%M}")
        self._set(self.chan, c.name if c else "")
        paused, back = w.paused(), w.behind()
        self.b_play.set_icon("play" if paused else "pause")
        self.b_mute.set_icon("vol" if w.sound() else "mute")
        self.b_big.set_icon("fs" if w.big else "zoom")
        live = "live_off" if back > 3 or paused else "live_on"
        if self.b_live.objectName() != live:
            self.b_live.setObjectName(live)
            self.b_live.style().unpolish(self.b_live)
            self.b_live.style().polish(self.b_live)
            self.b_live._render()
        self.b_live.set_icon_color("#ffffff" if live == "live_on" else T.SUBTLE)
        lo, hi = w.seek_range()
        if cur:
            a, b = cur[0].timestamp(), cur[1].timestamp()
        else:                                        # geen gids: de balk is dan wat er in de buffer zit
            a, b = (now - (hi - lo), now) if hi is not None and hi - lo > 1 else (None, None)
        self.span = (a, b) if a is not None else None
        self.seek.setVisible(self.span is not None)
        if cur:
            self._set(self.time, f"{cur[0].astimezone():%H:%M}–{cur[1].astimezone():%H:%M}  ")
            self._set(self.dur_lbl, f"nog {max(0, round((b - now) / 60))} min")
        else:
            self._set(self.time, "")
            self._set(self.dur_lbl, "")
        self._set(self.next_lbl, f"Daarna {nxt[0].astimezone():%H:%M}  ·  {nxt[2]}"[:60] if nxt else "")
        text = w.msg if now < w.msg_until else (cur[2] or "") if cur else ""
        self._set(self.now, text)
        self._set(self.pos_lbl, "" if self.span is None else f"{dt.datetime.fromtimestamp(now - back):%H:%M}" if back > 3 else
                  f"{dt.datetime.fromtimestamp(a):%H:%M}")
        if self.span and not self.dragging:
            self.seek.blockSignals(True)
            self.seek.setValue(int(1000 * max(0.0, min(1.0, (now - back - a) / max(1.0, b - a)))))
            self.seek.blockSignals(False)
        m = w.main
        try:
            pm = m.logos.pixmap(c.logo) if c and c.logo and m.s.get("show_logos") else None
        except AttributeError:
            pm = None
        key = (c.logo if pm is not None else None, self.logo.width())
        if key != getattr(self, "_logo_key", 0):
            self._logo_key = key
            self.logo.setPixmap(pm.scaled(self.logo.size() * 0.82, Qt.KeepAspectRatio, Qt.SmoothTransformation)) if pm is not None else self.logo.clear()
            self.logo.setVisible(pm is not None and w.width() >= 640)


class SecondWindow(QWidget):
    loaded = Signal(int, object, str, bool)          # account, zenders, fout, uit de opslag
    epg_got = Signal(str, object)                    # adres, (nu, straks)

    def __init__(self, main, log):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.main, self.log = main, log
        self.setWindowTitle("Beeld-in-beeld – ZoomTV")
        self.setWindowIcon(main.windowIcon())
        self.setObjectName("Tweede")
        self.setStyleSheet("#Tweede { background:black; }")
        self.video = _Video(self)
        self.player, self.big, self.closing = None, False, False
        self._old, self._until = None, 0.0
        self.chans, self.shown, self.acc = {}, [], None        # chans: account -> zenders
        self.cur, self.want, self.fails, self.bad_since = None, False, 0, 0.0
        self.want_name, self.cur_acc = "", None
        self.prog, self.prog_t = (None, None), 0.0             # programma nu en straks, wanneer opgehaald
        self.msg, self.msg_until, self.shifted, self.base, self.last = "", 0.0, False, 0.0, None
        self.zoom = int(main.s.get("tweede", {}).get("zoom", 0) or 0)
        self._build()
        self.loaded.connect(self._on_loaded)
        self.epg_got.connect(self._on_epg)
        self.hide_t = QTimer(self, singleShot=True, interval=3000)
        self.hide_t.timeout.connect(self._sleep)
        self.watch_t = QTimer(self, interval=1000)
        self.watch_t.timeout.connect(self._watch)

    # ---------------------------------------------------------------- opbouw
    def _build(self):
        lay = self.layer = _Layer(self)
        lay.setObjectName("Laag2")
        style = (f"""
            #Paneel2 {{ background:{T.GRADIENT}; border:1px solid {T.LINE}; }}
            #Paneel2 QLabel {{ color:{T.SUBTLE}; background:transparent; }}
            #Paneel2 #Kop2 {{ color:white; font-size:14pt; font-weight:600; }}
            #Melding2 {{ background:{T.OSD_SOLID}; border:2px solid {T.ACCENT}; border-radius:12px; color:white;
                         font-size:14pt; font-weight:bold; padding:10px 20px; }}
            #Melding2:hover {{ background:{T.SEL_BG}; color:{T.SEL_TEXT}; }}
            QListView {{ background:transparent; border:none; color:{T.TEXT}; outline:none; font-size:10.5pt; }}
            QListView::item {{ padding:6px 10px; border-radius:8px; }}
            QListView::item:hover {{ background:rgba(255,255,255,28); }}
            QListView::item:selected {{ background:{T.SEL_BG}; color:{T.NAME_SEL}; }}""")
        lay.setStyleSheet(style)
        self.bar = Bar(self, lay)
        self.label, self.vol = self.bar.chan, self.bar.vol
        self.vol.setValue(int(self.main.s.get("tweede", {}).get("volume", 80)))
        self.vol.valueChanged.connect(self._volume)

        # begint stil: dat duidelijk zeggen, en de melding zelf is ook de knop
        self.hint = QToolButton(lay)
        self.hint.setObjectName("Melding2")
        self.hint.setCursor(Qt.PointingHandCursor)
        self.hint.setFocusPolicy(Qt.NoFocus)
        self.hint.clicked.connect(lambda *_: self.toggle_sound())
        self.hint.hide()
        self.hinted = False
        self.hint_t = QTimer(self, singleShot=True)
        self.hint_t.timeout.connect(self.hint.hide)
        # eigen venstertje: mag groter zijn dan het kleine beeld
        pn = self.panel = QFrame(self, Qt.Tool | Qt.FramelessWindowHint)
        pn.setObjectName("Paneel2")
        pn.setStyleSheet(style)
        v = QVBoxLayout(pn)
        v.setContentsMargins(10, 10, 10, 10)
        self.acc_box, self.grp_box, self.find = QComboBox(pn), QComboBox(pn), QLineEdit(pn)
        self.find.setPlaceholderText("Zoek zender…")
        self.find.setClearButtonEnabled(True)
        self.model = QStringListModel(self)
        self.list = QListView(pn)
        self.list.setModel(self.model)
        self.list.setUniformItemSizes(True)
        self.list.setEditTriggers(QListView.NoEditTriggers)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.status = QLabel("", pn)
        self.status.setWordWrap(True)
        pop = (f"QListView {{ background:{T.OSD_SOLID}; color:{T.TEXT}; border:1px solid {T.LINE}; outline:0; padding:4px; }}"
               f"QListView::item {{ padding:6px 10px; border-radius:6px; }}"
               f"QListView::item:hover {{ background:rgba(255,255,255,28); }}"
               f"QListView::item:selected {{ background:{T.SEL_BG}; color:{T.SEL_TEXT}; }}")
        for box in (self.acc_box, self.grp_box):          # uitklaplijst is een eigen venster; was wit met onleesbare tekst
            box.view().setStyleSheet(pop)
            box.view().window().setStyleSheet(f"background:{T.OSD_SOLID}; border:none;")
            box.setMaxVisibleItems(18)
        kop = QLabel("Zenders voor beeld-in-beeld", pn)
        kop.setObjectName("Kop2")
        for x in (kop, self.acc_box, self.find, self.grp_box):
            v.addWidget(x)
        v.addWidget(self.list, 1)
        v.addWidget(self.status)
        pn.hide()
        self.find_t = QTimer(self, singleShot=True, interval=200)
        self.find_t.timeout.connect(self._fill)
        self.find.textChanged.connect(lambda *_: self.find_t.start())
        self.find.returnPressed.connect(lambda: self.shown and self.play(self.shown[0]))
        self.grp_box.currentIndexChanged.connect(lambda *_: self._fill())
        self.acc_box.currentIndexChanged.connect(lambda i: self._account(i))
        self.list.clicked.connect(lambda ix: self.play(self.shown[ix.row()]))
        self.list.activated.connect(lambda ix: self.play(self.shown[ix.row()]))
        for w in (pn, self.find, self.list, self.list.viewport()):
            w.setMouseTracking(True)
            w.installEventFilter(self)

    def eventFilter(self, o, e):
        if e.type() in (QEvent.MouseMove, QEvent.KeyPress):
            self.wake()
            if e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
                self.hide_panel()
                return True
        return False

    # ---------------------------------------------------------------- plaats
    def _screens(self):
        return QApplication.screens()

    def _other(self):
        """Een ander scherm dan dat van het hoofdvenster, of None."""
        ms = self.main.screen()
        return next((s for s in self._screens() if s is not ms), None)

    def show_on(self, screen=None, big=False):
        s = screen or self.main.screen()
        self.big = big
        if big:
            self.setGeometry(s.geometry())
        else:
            a, w = s.availableGeometry(), int(self.main.s.get("tweede", {}).get("w") or s.availableGeometry().width() * 0.24)
            w = max(320, min(w, a.width() - 60))
            self.setGeometry(QRect(a.right() - w - 30, a.bottom() - round(w * 9 / 16) - 60, w, round(w * 9 / 16)))
        self.show()
        self._topmost(not big)
        self._place()
        self.layer.show()
        self.raise_()
        self.layer.raise_()
        self.wake()

    def _topmost(self, on):
        """Klein beeld blijft boven ZoomTV zweven. Via Windows zelf: Qt zou het venster (en dus madVR) opnieuw maken."""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes as wt
                f = ctypes.WinDLL("user32").SetWindowPos
                f.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
                for w in (self, self.layer, self.panel):
                    f(int(w.winId()), wt.HWND(-1 if on else -2), 0, 0, 0, 0, 0x13)       # NOSIZE | NOMOVE | NOACTIVATE
            except Exception:
                pass

    def toggle_big(self):
        s = self.screen()
        if self.big:
            self.show_on(s, False)
        else:
            self.show_on(s, True)
        self.remember()

    def other_screen(self):
        ss = self._screens()
        if len(ss) < 2:
            return self.say("Er is geen tweede scherm aangesloten")
        self.show_on(ss[(ss.index(self.screen()) + 1) % len(ss)], self.big)
        self.remember()

    def _place(self):
        self.video.setGeometry(self.rect())
        self.layer.setGeometry(QRect(self.mapToGlobal(QPoint(0, 0)), self.size()))
        w, h = self.width(), self.height()
        small = w < 640
        bw = w - 8 if small else min(w - 24, int(1500 * self.bar.sc()) + 200)
        self.bar.fit(bw)
        bh = self.bar.sizeHint().height()
        self.bar.setGeometry((w - bw) // 2, h - bh - (3 if small else int(20 * self.bar.sc())), bw, bh)
        self._place_panel()
        self._place_hint()

    def _place_hint(self):
        s = self.hint.sizeHint()
        w = min(s.width(), self.width() - 12)
        self.hint.setGeometry((self.width() - w) // 2, max(6, self.height() // 8), w, s.height())

    def tell(self, text, ms):
        """Grote melding bovenin het beeld"""
        self.hint.setText(text)
        self._place_hint()
        self.hint.show()
        self.hint.raise_()
        self.hint_t.start(ms)

    def _place_panel(self):
        a, g, pw = self.screen().availableGeometry(), self.geometry(), 400
        if self.big:
            self.panel.setGeometry(g.x() + 24, g.y() + 24, pw, g.height() - 120)
            return
        ph = min(620, a.height() - 40)                # klein beeld: ernaast, links als daar plek is
        x = g.x() - pw - 8 if g.x() - pw - 8 >= a.x() else g.right() + 9
        self.panel.setGeometry(x, max(a.y() + 10, min(g.bottom() - ph + 1, a.bottom() - ph - 10)), pw, ph)

    def resizeEvent(self, e):
        self._place()

    def moveEvent(self, e):
        self._place()

    def remember(self):
        d = self.main.s.setdefault("tweede", {})
        d["volume"] = self.vol.value()
        if not self.big:
            d["w"] = self.width()

    # ---------------------------------------------------------------- bediening tonen / verbergen
    def wake(self):
        self.layer.unsetCursor()
        if not self.bar.isVisible():
            self.bar.refresh()
            self.bar.show()
        self.hide_t.start()

    def _sleep(self):
        if self.panel.isVisible() or self.bar.underMouse() or self.bar.dragging or self.bar.menu_open or not self.cur:
            return self.hide_t.start()
        self.bar.hide()
        if self.big:
            self.layer.setCursor(Qt.BlankCursor)

    def say(self, text, ms=3000):
        """Korte mededeling op de plek van de programmatitel"""
        self.msg, self.msg_until = text, time.time() + ms / 1000
        self.wake()
        self.bar.refresh()

    def toggle_panel(self):
        if self.panel.isVisible():
            return self.hide_panel()
        self.open_accounts(self.acc)
        self._place_panel()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        self.find.setFocus()
        self.wake()

    def hide_panel(self):
        if self.panel.isVisible():
            self.panel.hide()
            self.layer.activateWindow()
        self.layer.setFocus()

    def key(self, e):
        k = e.key()
        fn = {Qt.Key_Up: lambda: self.zap(-1), Qt.Key_Down: lambda: self.zap(1), Qt.Key_PageUp: lambda: self.zap(-1),
              Qt.Key_PageDown: lambda: self.zap(1), Qt.Key_L: self.toggle_panel, Qt.Key_M: self.toggle_sound,
              Qt.Key_F: self.toggle_big, Qt.Key_F11: self.toggle_big, Qt.Key_Left: lambda: self.jump(-10),
              Qt.Key_Right: lambda: self.jump(10), Qt.Key_Space: self.toggle_pause, Qt.Key_End: self.go_live,
              Qt.Key_Plus: lambda: self.change_volume(5), Qt.Key_Equal: lambda: self.change_volume(5),
              Qt.Key_Minus: lambda: self.change_volume(-5), Qt.Key_Z: self.next_zoom, Qt.Key_A: self.next_audio,
              Qt.Key_S: self.other_screen, Qt.Key_Backspace: self.previous, Qt.Key_I: self.wake}.get(k)
        if k == Qt.Key_Escape:
            fn = self.hide_panel if self.panel.isVisible() else self.toggle_big if self.big else self.close
        if fn:
            fn()

    def menu(self, gpos):
        m = QMenu(self.layer)
        self.fill_menu(m)
        m.addSeparator()
        for n, s in enumerate(self._screens()):
            naam = f"{s.name()} ({s.size().width()}×{s.size().height()})"
            m.addAction(f"Volledig scherm op {naam}", lambda s=s: self.show_on(s, True))
        m.addAction("Venster op dit scherm", lambda: self.show_on(self.screen(), False))
        m.addSeparator()
        m.addAction("Beeld-in-beeld sluiten", self.close)
        m.exec(gpos)

    def fill_menu(self, m):
        """Bediening als menuregels: rechtsklik hier, en 'Tweede beeld' in het menu van het grote beeld."""
        ic = T.micon
        m.addAction(ic("list"), "Zenderlijst\tL", self.toggle_panel)
        if self.cur is None:
            return
        m.addAction(ic("prev"), "Vorige zender\t↑", lambda: self.zap(-1))
        m.addAction(ic("next"), "Volgende zender\t↓", lambda: self.zap(1))
        if self.last is not None:
            m.addAction(ic("restart"), f"Terug naar {self.last[1].name}\tBackspace", self.previous)
        m.addAction(ic("play" if self.paused() else "pause"), "Verder" if self.paused() else "Pauze", self.toggle_pause)
        if self.behind() > 3 or self.paused():
            m.addAction(ic("live"), "Terug naar live\tEnd", self.go_live)
        m.addAction(ic("mute" if self.sound() else "vol"), "Geluid uit" if self.sound() else "Geluid hier afspelen", self.toggle_sound)
        self.zoom_menu(m.addMenu(ic("zoom"), "Zoom"))
        self.audio_menu(m.addMenu(ic("audio"), "Audiospoor"))

    # ---------------------------------------------------------------- pauze, terugspoelen, zoom, audio
    def _prop(self, name):
        return self.player.cached(name)[1] if self.player is not None else None

    def paused(self):
        return self._prop("pause") in (True, "yes")

    def seek_range(self):
        r = ((self._prop("demuxer-cache-state") or {}).get("seekable-ranges") or [{}])[0]
        return r.get("start"), r.get("end")

    def _lag(self):
        hi, pos = self.seek_range()[1], self.player.position() if self.player is not None else None
        return max(0.0, hi - pos) if hi is not None and pos is not None else 0.0

    def behind(self):
        """Seconden achter live door pauzeren of terugspoelen (de gewone voorraad telt niet mee)"""
        return max(0.0, self._lag() - self.base) if self.shifted else 0.0

    def when_text(self, t):
        lo, hi = self.seek_range()
        now = time.time()
        if t >= now - 5:
            return "● live"
        kan = hi is not None and now - t <= hi - lo - self.base
        return f"{dt.datetime.fromtimestamp(t):%H:%M}" + ("" if kan else "  ·  niet meer in de buffer")

    def _shift(self):
        if not self.shifted:
            self.base, self.shifted = self._lag(), True

    def toggle_pause(self):
        if self.player is None or self.cur is None:
            return
        on = not self.paused()
        if on:
            self._shift()
        self.player["pause"] = on
        self.say("Pauze" if on else "Verder", 1500)

    def jump(self, d):
        """d seconden terug of vooruit"""
        lo, hi = self.seek_range()
        pos = self.player.position() if self.player is not None else None
        if hi is None or pos is None:
            return
        if d > 0 and self.behind() <= d:
            return self.go_live()
        self._shift()
        self.player.command("seek", str(max(lo, pos + d)), "absolute")
        self.say(f"{abs(d)} seconden {'terug' if d < 0 else 'vooruit'}", 1500)

    def jump_to(self, t):
        lo, hi = self.seek_range()
        if hi is None:
            return
        back = time.time() - t
        if back < 5:
            return self.go_live()
        self._shift()
        self.player.command("seek", str(max(lo, hi - self.base - back)), "absolute")

    def go_live(self):
        hi = self.seek_range()[1]
        if hi is None:
            return
        self.player["pause"] = False
        if self.shifted:
            self.player.command("seek", str(max(0.0, hi - 1.5)), "absolute")
        self.shifted = False
        self.say("● Live", 1500)

    def set_zoom(self, i):
        self.zoom = i
        self.main.s.setdefault("tweede", {})["zoom"] = i
        self._zoom()
        self.say(ZOOM_MODES[i].split(" (")[0], 1800)

    def _zoom(self):
        if self.player is not None:
            self.player.set_zoom(mode=self.zoom, strength=int(self.main.s.get("superzoom_strength", 30)),
                                 crop=int(self.main.s.get("superzoom_crop", 5)))

    def next_zoom(self):
        self.set_zoom((self.zoom + 1) % len(ZOOM_MODES))

    def zoom_menu(self, m=None):
        m = m or QMenu(self.layer)
        for i, name in enumerate(ZOOM_MODES):
            a = m.addAction(name, lambda i=i: self.set_zoom(i))
            a.setCheckable(True)
            a.setChecked(i == self.zoom)
        return m

    def _audio(self):
        return [t for t in self._prop("track-list") or [] if t.get("type") == "audio"]

    def audio_menu(self, m=None):
        m = m or QMenu(self.layer)
        for t in self._audio():
            text = " · ".join(str(x) for x in (t.get("lang"), t.get("title"), t.get("codec")) if x) or f"Spoor {t.get('id')}"
            a = m.addAction(text, lambda i=t.get("id"): self.player.__setitem__("aid", i))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")))
        if not self._audio():
            m.addAction("Geen audiosporen").setEnabled(False)
        return m

    def next_audio(self):
        ts = self._audio()
        if len(ts) < 2:
            return self.say("Deze zender heeft één audiospoor")
        t = ts[(next((n for n, x in enumerate(ts) if x.get("selected")), -1) + 1) % len(ts)]
        self.player["aid"] = t.get("id")
        self.say("Audiospoor: " + (t.get("lang") or t.get("title") or f"spoor {t.get('id')}"))

    def previous(self):
        """Terug naar de vorige zender"""
        if self.last is None:
            return
        acc, c = self.last
        if acc != self.acc:
            self.open_accounts(acc)
        self.play(c)

    # ---------------------------------------------------------------- accounts en zenders
    def accounts(self):
        return self.main.s.get("accounts") or []

    def _settings_of(self, i):
        """Accountgegevens; van het actieve account de actuele instellingen."""
        if i == self.main.s.get("account", 0):
            return self.main.s
        return {**{k: DEFAULTS[k] for k in ACCOUNT_KEYS}, **self.accounts()[i]}

    def default_account(self):
        """Liefst een ander account dan het grote beeld gebruikt: dat heeft zijn eigen verbinding."""
        cur, n = self.main.s.get("account", 0), len(self.accounts())
        last = self.main.s.get("tweede", {}).get("account")
        if isinstance(last, int) and 0 <= last < n and last != cur:
            return last
        return next((i for i in range(n) if i != cur), cur)

    def open_accounts(self, i=None):
        self.acc_box.blockSignals(True)
        self.acc_box.clear()
        for n, a in enumerate(self.accounts()):
            self.acc_box.addItem((a.get("name") or f"Account {n + 1}")
                                 + ("  (in gebruik in het hoofdbeeld)" if n == self.main.s.get("account", 0) else ""))
        i = self.default_account() if i is None else i
        self.acc_box.setCurrentIndex(i)
        self.acc_box.blockSignals(False)
        self.acc_box.setVisible(self.acc_box.count() > 1)
        self._account(i)

    def _account(self, i):
        if i < 0:
            return
        self.acc = i
        self.main.s.setdefault("tweede", {})["account"] = i
        if i == self.main.s.get("account", 0) and self.main.channels:
            self.chans[i] = self.main.channels
        if self.chans.get(i):
            return self._groups()
        self.model.setStringList([])
        self.shown = []
        self.status.setText("Zenders laden…")
        a, m = dict(self._settings_of(i)), self.main

        class Keys:                                  # de opslag van ZoomTV werkt per account: die kunnen we zo gebruiken
            s = a
        path = lambda kind: type(m)._cache_path(Keys, kind)          # noqa: E731

        class Cache:
            _cache_path = staticmethod(path)

        def work():
            got = None
            try:
                got = type(m)._cache_load(Cache, "chans", 7 * 86400)[0]
                if got and got[0]:
                    self.loaded.emit(i, got[0], "", True)
            except Exception:
                got = None
            try:
                ua = a.get("user_agent") or None
                if a.get("source") == "xtream":
                    xt = core.Xtream(a["xt_server"], a["xt_user"], a["xt_pass"], ua, a.get("xt_format") or "auto")
                else:
                    cred = core.parse_xtream_url(a.get("playlist") or "")
                    xt = core.Xtream(*cred, ua, a.get("xt_format") or "auto") if cred else None
                chans, _h = xt.load() if xt else core.load_playlist(a.get("playlist"), ua)
                core.tidy_names(chans, bool(m.s.get("clean_names", True)))
                self.loaded.emit(i, chans, "", False)
            except Exception as e:
                if not (got and got[0]):
                    self.loaded.emit(i, [], type(e).__name__ if "://" in str(e) else str(e)[:120], False)
        threading.Thread(target=work, daemon=True, name="zenders-2").start()

    def _on_loaded(self, i, chans, err, cached):
        if err:
            if i == self.acc:
                self.main._log_err("zenders voor beeld-in-beeld", err)
                self.status.setText("Zenders konden niet worden geladen")
            return
        first = not self.chans.get(i)
        self.chans[i] = chans
        if i == self.acc and (first or not cached):
            self._groups()

    def _fav(self):
        i = self.acc
        if i == self.main.s.get("account", 0):
            return self.main.s.get("favorites") or []
        return (self.accounts()[i].get("state") or {}).get("favorites") or []

    def _groups(self):
        old = self.grp_box.currentText()
        names = list(dict.fromkeys(c.group for c in self.chans.get(self.acc) or [] if c.group))
        names.sort(key=lambda g: (not g.upper().startswith(("NL", "|NL", "[NL")), g.lower()))
        self.grp_box.blockSignals(True)
        self.grp_box.clear()
        self.grp_box.addItems([ALL] + ([FAV] if self._fav() else []) + names)
        ix = self.grp_box.findText(old) if old else -1
        self.grp_box.setCurrentIndex(ix if ix >= 0 else 1 if self._fav() else 0)
        self.grp_box.blockSignals(False)
        if self.want_name:                           # zender van het andere account met dezelfde naam opzoeken
            self.grp_box.setCurrentIndex(0)
            self.find.setText(self.want_name)
            self.want_name = ""
        self._fill()

    def _fill(self):
        g, q = self.grp_box.currentText(), self.find.text().lower().split()
        chans = self.chans.get(self.acc) or []
        if g == FAV and not q:
            pos = {u: n for n, u in enumerate(self._fav())}
            out = sorted((c for c in chans if c.url in pos), key=lambda c: pos[c.url])
        else:
            out = [c for c in chans if (q or g == ALL or c.group == g)
                   and all(w in (c.name + " " + c.group).lower() for w in q)]
        self.shown = out
        self.model.setStringList([f"{c.name}" + (f"   ·  {c.tag}" if c.tag else "") for c in out])
        self.status.setText(f"{len(out)} zenders" if out else "Geen zenders gevonden")
        self._mark()

    def _mark(self):
        n = next((k for k, c in enumerate(self.shown) if self.cur is not None and c.url == self.cur.url), None)
        if n is not None:
            self.list.setCurrentIndex(self.model.index(n))

    # ---------------------------------------------------------------- afspelen
    def _ensure(self):
        if self.player is None:
            import dsengine
            self.player = dsengine.DSPlayer(self.video, lambda t: self.log("[2] " + t),
                                            self.main.s.get("ds_renderer") or "madvr", second=True)
            self.player["volume"] = self.vol.value()
            self.player["mute"] = True
            for k in ("audio-device", "af"):             # zelfde geluidsapparaat en instellingen als het grote beeld
                self.player[k] = self.main._opt(k) or ""
            self._zoom()
        return self.player

    def _same_account(self):
        """Gebruikt het grote beeld nu hetzelfde account, en mag dat er maar één tegelijk?"""
        m = self.main
        return (self.acc == m.s.get("account", 0) and m.max_connections() <= 1
                and not m.video.idle and (m.vod is None or "://" in str(m.vod.get("url"))))

    def play(self, c):
        if self._same_account():
            self.status.setText("Dit account wordt al gebruikt en ondersteunt één zender tegelijk. Kies hierboven een ander account.")
            self.panel.show()
            return self.say("Kies je andere account")
        if self.cur is not None and self.cur.url != c.url:
            self.last = (self.cur_acc, self.cur)
        self.cur, self.cur_acc, self.want, self.fails, self.bad_since = c, self.acc, True, 0, 0.0
        self.prog = (None, None)
        self._start()
        self.hide_panel()
        self.layer.activateWindow()                  # anders gaat M naar het grote beeld
        self.layer.setFocus()
        self._mark()
        if not self.sound() and not self.hinted:
            self.hinted = True
            self.tell("Geluid uit. Druk op M om het in te schakelen", 10000)

    def _start(self):
        c, p = self.cur, self._ensure()
        self.shifted, self.base = False, 0.0
        if self.paused():
            p["pause"] = False
        p["user-agent"] = c.user_agent or self._settings_of(self.cur_acc).get("user_agent") or core.DEFAULT_UA
        p.play(c.url)
        self.watch_t.start()
        self.say("")
        self._epg()

    def _epg(self):
        c, m, a = self.cur, self.main, dict(self._settings_of(self.cur_acc))
        self.prog_t = time.time()
        if self.cur_acc == m.s.get("account", 0):
            return self._on_epg(c.url, m.now_next(c))
        if a.get("source") != "xtream" or c.stream_id is None:
            return

        def work():
            try:
                xt = core.Xtream(a["xt_server"], a["xt_user"], a["xt_pass"], a.get("user_agent") or None)
                self.epg_got.emit(c.url, core.now_next_from(xt.short_epg(c.stream_id)))
            except Exception:
                vangnet.quiet()
        threading.Thread(target=work, daemon=True, name="gids-2").start()

    def _on_epg(self, url, prog):
        if self.cur is not None and self.cur.url == url:
            self.prog = tuple(prog)
            self.bar.refresh()

    def _watch(self):
        """Zender weggevallen of blijven hangen: opnieuw openen (hooguit 5 keer achter elkaar)."""
        p, now = self.player, time.time()
        if self.bar.isVisible():
            self.bar.refresh()
        end = self.prog[0][1].timestamp() if self.prog[0] else 0
        if self.cur is not None and now - self.prog_t > (60 if now > end > 0 else 600):      # volgend programma
            self._epg()
        if p is None or not self.want or p.cached("ds-opening")[1]:
            self.bad_since = 0.0
            return
        bad = p.cached("idle-active")[1] or p.cached("paused-for-cache")[1]
        if not bad:
            self.bad_since = 0.0
            if (p.position() or 0) > 20:
                self.fails = 0
            return
        self.bad_since = self.bad_since or now
        if now - self.bad_since > (3 if p.cached("idle-active")[1] else 10):
            self.bad_since = 0.0
            if self.fails >= 5:
                self.want = False
                return self.say("Deze zender is nu niet beschikbaar. Kies een andere zender.", 60000)
            self.fails += 1
            self._start()

    def zap(self, d):
        if not self.shown:
            return self.toggle_panel()
        n = next((k for k, c in enumerate(self.shown) if self.cur is not None and c.url == self.cur.url), -d if d > 0 else 0)
        self.play(self.shown[(n + d) % len(self.shown)])

    # ---------------------------------------------------------------- geluid
    def sound(self):
        return self.player is not None and not self.player.cached("mute")[1]

    def toggle_sound(self):
        """Eén beeld tegelijk geluid: aan bij dit beeld = uit bij het grote, en andersom."""
        on = not self.sound()
        self.set_sound(on)
        try:
            self.main.player["mute"] = on
        except Exception:
            vangnet.quiet()

    def set_sound(self, on):
        if self.player is not None:
            self.player["mute"] = not on
        self.bar.refresh()
        self.hinted = True
        self.tell("Geluid ingeschakeld" if on else "Geluid uit. Druk op M om het in te schakelen", 1500 if on else 4000)
        self.wake()

    def _volume(self, v):
        if self.player is not None:
            self.player["volume"] = v
        self.remember()

    def change_volume(self, d):
        self.vol.setValue(max(0, min(100, self.vol.value() + d)))
        self.say(f"Volume {self.vol.value()}%")

    # ---------------------------------------------------------------- sluiten
    def closeEvent(self, e):
        """Eerst de speler laten stoppen, dan pas het venster weg. Andersom wachten het venster en madVR op elkaar (20 s vast,
        gemeten 24-12); intussen blijft ZoomTV gewoon werken."""
        self.stop()
        p = self._old
        if p is not None and p.poll() is None and time.time() < self._until:
            e.ignore()
            QTimer.singleShot(40, self.close)
            return
        if p is not None and p.poll() is None:
            p.kill()
        super().closeEvent(e)

    def finish(self):
        """ZoomTV DS sluit af: hier wél even wachten tot de tweede speler weg is."""
        self.stop()
        while self._old is not None and self._old.poll() is None and time.time() < self._until:
            QApplication.processEvents()
            time.sleep(0.01)
        self.close()

    def stop(self):
        if self.closing:
            return
        self.closing = True
        self.want = False
        self.watch_t.stop()
        self.hide_t.stop()
        had = self.sound()
        p, self.player = self.player, None
        self.layer.hide()
        self.panel.hide()
        self._old, self._until = p._proc if p is not None else None, time.time() + 6
        if p is not None:
            threading.Thread(target=p.terminate, daemon=True, name="tweede-stop").start()
        if had:                                      # geluid terug naar het grote beeld
            try:
                self.main.player["mute"] = False
            except Exception:
                vangnet.quiet()
