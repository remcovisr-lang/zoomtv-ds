"""ZoomTV DS - tweede beeld: nog een zender tegelijk, klein in de hoek of vullend op een ander scherm.

Heeft een eigen speler-proces en een eigen account: met twee providers kijk je dus twee zenders zonder dat ze elkaar de
verbinding afpakken. Het venster is volledig los te bedienen (zenderlijst, zappen, geluid)."""
import sys
import threading
import time

import iptv_core as core
import ui_theme as T
from config import ACCOUNT_KEYS, DEFAULTS
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, QStringListModel, Qt, QTimer, Signal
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


class SecondWindow(QWidget):
    loaded = Signal(int, object, str, bool)          # account, zenders, fout, uit de opslag
    epg_got = Signal(str, str)                       # adres, tekst

    def __init__(self, main, log):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.main, self.log = main, log
        self.setWindowTitle("Tweede beeld — ZoomTV DS")
        self.setWindowIcon(main.windowIcon())
        self.setObjectName("Tweede")
        self.setStyleSheet("#Tweede { background:black; }")
        self.video = _Video(self)
        self.player, self.big, self.closing = None, False, False
        self._old, self._until = None, 0.0
        self.chans, self.shown, self.acc = {}, [], None        # chans: account -> zenders
        self.cur, self.want, self.fails, self.bad_since = None, False, 0, 0.0
        self.want_name = ""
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
            #Paneel2 {{ background:{T.OSD_SOLID}; border:1px solid {T.LINE}; }}
            #Melding2 {{ background:{T.OSD_SOLID}; border:2px solid {T.ACCENT}; border-radius:12px; color:white;
                         font-size:14pt; font-weight:bold; padding:10px 20px; }}
            #Melding2:hover {{ background:white; color:black; }}
            #Balk2 {{ background:{T.OSD_SOLID}; border:1px solid {T.LINE}; border-radius:10px; }}
            QLabel {{ color:{T.TEXT}; background:transparent; }}
            QToolButton {{ background:transparent; border:none; color:white; font-size:11pt; padding:3px 8px; border-radius:6px; }}
            QToolButton:hover {{ background:white; color:black; }}
            QListView {{ background:transparent; border:none; color:{T.TEXT}; outline:none; font-size:10pt; }}
            QListView::item {{ padding:5px 8px; border-radius:6px; }}
            QListView::item:selected, QListView::item:hover {{ background:white; color:black; }}""")
        lay.setStyleSheet(style)
        b = self.bar = QFrame(lay)
        b.setObjectName("Balk2")
        h = QHBoxLayout(b)
        h.setContentsMargins(8, 4, 8, 4)
        h.setSpacing(2)

        def knop(text, tip, fn):
            k = QToolButton(b)
            k.setText(text)
            k.setToolTip(tip)
            k.setFocusPolicy(Qt.NoFocus)
            k.clicked.connect(lambda *_: fn())
            h.addWidget(k)
            return k
        knop("☰", "Zenderlijst (L)", self.toggle_panel)
        knop("▲", "Vorige zender (pijl omhoog)", lambda: self.zap(-1))
        knop("▼", "Volgende zender (pijl omlaag)", lambda: self.zap(1))
        self.label = QLabel("", b)
        self.label.setMinimumWidth(40)
        h.addWidget(self.label, 1)
        self.snd = knop("🔇", "Geluid van dit beeld (M). Aan = het grote beeld wordt stil.", self.toggle_sound)
        self.vol = QSlider(Qt.Horizontal, b)
        self.vol.setRange(0, 100)
        self.vol.setFixedWidth(90)
        self.vol.setFocusPolicy(Qt.NoFocus)
        self.vol.setValue(int(self.main.s.get("tweede", {}).get("volume", 80)))
        self.vol.valueChanged.connect(self._volume)
        h.addWidget(self.vol)
        self.big_b = knop("⛶", "Heel scherm / klein venster (dubbelklik, F)", self.toggle_big)
        self.scr_b = knop("⇥", "Naar het andere scherm", self.other_screen)
        knop("×", "Tweede beeld sluiten", self.close)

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
        for x in (self.acc_box, self.find, self.grp_box):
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
        for w in (pn, self.find, self.list, self.list.viewport(), b, self.vol):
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
            return self.say("Geen tweede scherm gevonden")
        self.show_on(ss[(ss.index(self.screen()) + 1) % len(ss)], self.big)
        self.remember()

    def _place(self):
        self.video.setGeometry(self.rect())
        self.layer.setGeometry(QRect(self.mapToGlobal(QPoint(0, 0)), self.size()))
        w, h = self.width(), self.height()
        small = w < 640
        self.vol.setVisible(not small)
        self.scr_b.setVisible(len(self._screens()) > 1)
        bw = min(w - 12, 900)
        bh = self.bar.sizeHint().height()
        self.bar.setGeometry((w - bw) // 2, h - bh - (6 if small else 24), bw, bh)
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
        self.bar.show()
        self.hide_t.start()

    def _sleep(self):
        if self.panel.isVisible() or self.bar.underMouse() or not self.cur:
            return self.hide_t.start()
        self.bar.hide()
        if self.big:
            self.layer.setCursor(Qt.BlankCursor)

    def say(self, text):
        self.label.setText(text)
        self.wake()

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
              Qt.Key_F: self.toggle_big, Qt.Key_F11: self.toggle_big, Qt.Key_Left: lambda: self.change_volume(-5),
              Qt.Key_Right: lambda: self.change_volume(5)}.get(k)
        if k == Qt.Key_Escape:
            fn = self.hide_panel if self.panel.isVisible() else self.toggle_big if self.big else self.close
        if fn:
            fn()

    def menu(self, gpos):
        m = QMenu(self.layer)
        m.addAction("Zenderlijst", self.toggle_panel)
        m.addAction("Geluid uit" if self.sound() else "Geluid aan (grote beeld stil)", self.toggle_sound)
        m.addSeparator()
        for n, s in enumerate(self._screens()):
            naam = f"{s.name()} ({s.size().width()}×{s.size().height()})"
            m.addAction(f"Heel scherm op {naam}", lambda s=s: self.show_on(s, True))
        m.addAction("Klein venster op dit scherm", lambda: self.show_on(self.screen(), False))
        m.addSeparator()
        m.addAction("Tweede beeld sluiten", self.close)
        m.exec(gpos)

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
                                 + ("  (ook in het grote beeld)" if n == self.main.s.get("account", 0) else ""))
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
                self.status.setText(f"Zenders laden lukte niet: {err}")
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
        return self.player

    def _same_account(self):
        """Gebruikt het grote beeld nu hetzelfde account, en mag dat er maar één tegelijk?"""
        m = self.main
        return (self.acc == m.s.get("account", 0) and m.max_connections() <= 1
                and not m.video.idle and (m.vod is None or "://" in str(m.vod.get("url"))))

    def play(self, c):
        if self._same_account():
            self.status.setText("Dit account staat maar 1 zender tegelijk toe en wordt al gebruikt door het grote beeld. "
                                "Kies hierboven je andere account.")
            self.panel.show()
            return self.say("Kies je andere account")
        self.cur, self.want, self.fails, self.bad_since = c, True, 0, 0.0
        self._start()
        self.hide_panel()
        self.layer.activateWindow()                  # anders gaat M naar het grote beeld
        self.layer.setFocus()
        self._mark()
        if not self.sound() and not self.hinted:
            self.hinted = True
            self.tell("🔇  Geluid uit, druk op M", 10000)

    def _start(self):
        c, p = self.cur, self._ensure()
        p["user-agent"] = c.user_agent or self._settings_of(self.acc).get("user_agent") or core.DEFAULT_UA
        p.play(c.url)
        self.watch_t.start()
        self.say(c.name)
        self._epg()

    def _epg(self):
        c, m, a = self.cur, self.main, dict(self._settings_of(self.acc))
        if self.acc == m.s.get("account", 0):
            now, _n = m.now_next(c)
            return self._on_epg(c.url, now[2] if now else "")
        if a.get("source") != "xtream" or c.stream_id is None:
            return

        def work():
            try:
                xt = core.Xtream(a["xt_server"], a["xt_user"], a["xt_pass"], a.get("user_agent") or None)
                now, _n = core.now_next_from(xt.short_epg(c.stream_id))
                self.epg_got.emit(c.url, now[2] if now else "")
            except Exception:
                pass
        threading.Thread(target=work, daemon=True, name="gids-2").start()

    def _on_epg(self, url, text):
        if self.cur is not None and self.cur.url == url and text:
            self.label.setText(f"{self.cur.name}  ·  {text}")

    def _watch(self):
        """Zender weggevallen of blijven hangen: opnieuw openen (hooguit 5 keer achter elkaar)."""
        p, now = self.player, time.time()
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
                return self.say(f"{self.cur.name}: geen beeld. Kies een andere zender.")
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
            pass

    def set_sound(self, on):
        if self.player is not None:
            self.player["mute"] = not on
        self.snd.setText("🔊" if on else "🔇")
        self.hinted = True
        self.tell("🔊  Geluid aan" if on else "🔇  Geluid uit, druk op M", 1500 if on else 4000)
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
                pass
