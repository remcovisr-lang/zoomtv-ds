"""ZoomTV - muisbediening in volledig beeld: bedieningsbalk onderin en navigatie bovenin."""
import datetime as dt
import time

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QIcon
import icons
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QWidget, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QToolButton, QSlider, QSizePolicy,
                               QProgressBar, QMenu, QWidgetAction, QStyle, QStyleOptionSlider, QPushButton, QToolTip)

import ui_theme as T
from osd import OsdWindow
from vod import fmt_time


class JumpSlider(QSlider):
    """Tijdbalk: klikken = daarheen springen, ingedrukt houden en slepen = tijd kiezen, loslaten = gaan.
    Boven de balk zweven toont de tijd onder de muis (hover_text)."""

    def __init__(self, *a):
        super().__init__(*a)
        self.setMouseTracking(True)
        self.hover_text = None
        self._drag = False

    def _val_at(self, e):
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
        x = e.position().x() - groove.x()
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), int(max(0, x)), max(1, groove.width()))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = True
            self.sliderPressed.emit()
            val = self._val_at(e)
            self.setValue(val)
            self.sliderMoved.emit(val)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        val = self._val_at(e)
        if self._drag:
            self.setValue(val)
            self.sliderMoved.emit(val)
        if self.hover_text:
            txt = self.hover_text(val)
            if txt:
                QToolTip.showText(e.globalPosition().toPoint(), txt, self)
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._drag and e.button() == Qt.LeftButton:
            self._drag = False
            self.sliderReleased.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)


class ZapLabel(QLabel):
    """Zendernaam: scrollwiel = zappen, klik = zenderlijst."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Scroll = zappen · klik = zenderlijst")

    def wheelEvent(self, e):
        if self.main.vod is None:
            self.main.zap(-1 if e.angleDelta().y() > 0 else 1)
        e.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.main.vod is None:
            self.main.mini.toggle()


# Knoppen van de bedieningsbalk (sleutel, naam in het aanpassen-venster)
BAR_ITEMS = [("prev", "Vorige zender"), ("next", "Volgende zender"), ("rew", "Terugspoelen"),
             ("back", "10 s terug"), ("play", "Pauze / afspelen"), ("fwd", "10 s vooruit"), ("ff", "Vooruitspoelen"),
             ("live", "LIVE"), ("nextep", "Volgende aflevering"), ("restart", "Vanaf begin"),
             ("list", "Zenders"), ("guide", "Gids"), ("guide2", "Gids op scherm 2"),
             ("audio", "Audio"), ("subs", "Ondertitels"), ("zoom", "Zoom"), ("rec", "Opnemen"), ("sleep", "Slaaptimer"),
             ("mute", "Dempen"), ("vol", "Volumeschuif"), ("stop", "Stoppen (films)"), ("set", "Instellingen"),
             ("home", "Home"), ("fs", "Volledig beeld uit"), ("quit", "Afsluiten")]
# standaard verborgen (staan al in de navigatie bovenin); via 'Knoppen in de balk…' weer aan te zetten
BAR_HIDDEN_DEFAULT = ("home", "set", "quit")
# pictogram per knop (icons.py); 'mute' toont het luidspreker-pictogram
BAR_ICONS = {"mute": "vol", "vol": "vol"}
SPACERS = ("space1", "space2", "space3", "stretch")
BAR_DEFAULT = ["prev", "next", "space1", "rew", "back", "play", "fwd", "ff", "live", "nextep", "space2",
               "restart", "list", "guide", "guide2", "audio", "subs", "zoom", "rec", "sleep", "stretch",
               "mute", "vol", "space3", "stop", "set", "home", "fs", "quit"]


class IconButton(QToolButton):
    """Knop met een eigen lijn-pictogram in de themakleur. Eén QIcon met twee standen: normaal (licht) en
    'actief' (donker, op de witte pil bij hover). Qt kiest zelf de juiste stand; we zetten bij hover dus
    niets opnieuw (dat gaf in 6.9 geflikker: elk nieuw pictogram liet de knop even opnieuw indelen)."""

    def __init__(self, icon_name=None, hot_color=None):
        super().__init__()
        self._hot_color = hot_color
        self._icon = icon_name
        self._hot = False
        self._size = 20
        self._color = None
        self._key = None
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

    def set_icon(self, name):
        if name != self._icon:
            self._icon = name
            self._render()

    def set_icon_color(self, color):
        if color != self._color:
            self._color = color
            self._render()

    def set_icon_size(self, px):
        px = int(px)
        if px != self._size or self.iconSize().width() != px:
            self._size = px
            self.setIconSize(QSize(px, px))
        self._render()

    def _render(self):
        if not self._icon:
            if self._key is not None:
                self._key = None
                self.setIcon(QIcon())
            return
        normal = self._color or T.TEXT
        if self.objectName() in ("live_on", "rec_on"):
            hot = normal
        elif self.objectName() == "quit":
            hot = "#ffffff"
        else:
            hot = self._hot_color or T.SEL_TEXT
        key = (self._icon, normal, hot, self._size)
        if key == self._key:
            return
        self._key = key
        ic = QIcon()
        for mode, col in ((QIcon.Normal, normal), (QIcon.Active, hot), (QIcon.Selected, hot)):
            ic.addPixmap(icons.pixmap(self._icon, col, self._size), mode)
        self.setIcon(ic)


class ControlBar(OsdWindow):
    """Bedieningsbalk onderin (volledig beeld). Verschijnt bij muisbeweging."""
    LAYOUT_KEY, LAYOUT_LABEL = "bar", "Bedieningsbalk"

    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.hover = False
        self.dragging = False
        self.compact = False
        self._scale = None
        self.frame = QFrame(self)
        self.frame.setObjectName("CtlBar")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.frame)
        v = QVBoxLayout(self.frame)
        v.setContentsMargins(18, 12, 18, 12)
        v.setSpacing(8)

        # --- info
        info = QHBoxLayout()
        self.logo = QLabel()
        self.logo.setAlignment(Qt.AlignCenter)
        self.chan = ZapLabel(main)
        self.chan.setObjectName("CtlChan")
        self.now = QLabel("")
        self.now.setObjectName("CtlNow")
        self.time = QLabel("")
        self.time.setObjectName("CtlTime")
        self.clock = QLabel("")
        self.clock.setObjectName("CtlClock")
        info.addWidget(self.logo)
        info.addWidget(self.chan)
        info.addSpacing(18)
        info.addWidget(self.time)
        info.addWidget(self.now, 1)
        info.addWidget(self.clock)
        v.addLayout(info)

        # --- voortgang (live) of tijdbalk (film/serie)
        prog = QHBoxLayout()
        self.pos_lbl = QLabel("")
        self.pos_lbl.setObjectName("CtlTime")
        self.prog = QProgressBar()
        self.prog.setTextVisible(False)
        self.prog.setRange(0, 1000)
        self.seek = JumpSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderPressed.connect(lambda: setattr(self, "dragging", True))
        self.seek.sliderMoved.connect(self._seek_preview)
        self.seek.sliderReleased.connect(self._seek_commit)
        self.seek.setCursor(Qt.PointingHandCursor)
        self.seek.hover_text = self._hover_text
        self._live_span = None        # (begin, einde) van het huidige programma bij live tv
        self.dur_lbl = QLabel("")
        self.dur_lbl.setObjectName("CtlTime")
        self.next_lbl = QLabel("")
        self.next_lbl.setObjectName("CtlNext")
        prog.addWidget(self.pos_lbl)
        prog.addWidget(self.prog, 1)
        prog.addWidget(self.seek, 1)
        prog.addWidget(self.dur_lbl)
        prog.addSpacing(14)
        prog.addWidget(self.next_lbl)
        v.addLayout(prog)

        # --- knoppen
        row = QHBoxLayout()
        row.setSpacing(6)
        m = main
        B = self._btn
        self.b_prev = B("", "Vorige zender (↑ / PgUp)", lambda: m.zap(-1), icon="prev")
        self.b_next = B("", "Volgende zender (↓ / PgDn)", lambda: m.zap(1), icon="next")
        self.b_rew = B("", "Terugspoelen (Shift+←) · vaker klikken = sneller: 2× 4× 8× 16× 32×", lambda: m.trick(-1), icon="rew")
        self.b_back = B("10", "10 seconden terug (←)", lambda: m.seek(-10), icon="back")
        self.b_play = B("", "Pauze / afspelen (spatie)", m.toggle_pause, icon="pause")
        self.b_fwd = B("10", "10 seconden vooruit (→)", lambda: m.seek(10), icon="fwd")
        self.b_ff = B("", "Vooruitspoelen (Shift+→) · vaker klikken = sneller: 2× 4× 8× 16× 32×", lambda: m.trick(1), icon="ff")
        self.b_live = B("LIVE", "Rood = je kijkt live · Grijs = je kijkt terug: klik om naar live te gaan (End)", m.go_live, icon="live")
        self.b_nextep = B("Volgende", "Volgende aflevering (N)", m.next_episode, wide=True, icon="nextep")
        self.b_list = B("Zenders", "Zenderlijst in beeld (Enter)", m.mini.toggle, wide=True, icon="list")
        self.b_guide = B("Gids", "TV-gids (G)", m.open_guide, wide=True, icon="guide")
        self.b_guide2 = B("Gids op scherm 2", "TV-gids volledig scherm op je andere monitor", m.guide_to_other_screen, wide=True, icon="guide2")
        self.b_audio = B("Audio", "Audiospoor en geluid", lambda: self._popup(self.b_audio, m.audio_menu(self)), wide=True, icon="audio")
        self.b_subs = B("Ondertitels", "Ondertitels kiezen", lambda: self._popup(self.b_subs, m.subs_menu(self)), wide=True, icon="subs")
        self.b_zoom = B("Zoom", "Zoomstand en Superzoom instellen", lambda: self._popup(self.b_zoom, self._zoom_menu()), wide=True, icon="zoom")
        self.b_rec = B("Opnemen", "Opnemen wat je kijkt / stoppen (O)", m.record_now, wide=True, icon="rec")
        self.b_restart = B("Vanaf begin", "Huidig programma vanaf het begin kijken", m.restart_current, wide=True, icon="restart")
        self.b_sleep = B("", "Slaaptimer: stoppen over 15 min … 2 uur, of na dit programma",
                         lambda: self._popup(self.b_sleep, m.sleep_menu(self)), icon="moon")
        self.b_mute = B("", "Dempen (M / middelste muisknop)", m.toggle_mute, icon="vol")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 130)
        self.vol.setFixedWidth(150)
        self.vol.setToolTip("Volume (of scrollwiel op het beeld)")
        self.vol.setCursor(Qt.PointingHandCursor)
        self.vol.valueChanged.connect(self._vol_changed)
        self.b_stop = B("Stoppen", "Stoppen en terug naar het overzicht", m.stop_vod, wide=True, icon="stop")
        self.b_fs = B("", "Volledig beeld verlaten (Esc / dubbelklik)", m.toggle_fullscreen, icon="fs")
        self.b_set = B("", "Instellingen", m.open_settings, icon="set")
        self.b_home = B("", "Naar Home", lambda: m.go("home"), icon="home")
        self.b_quit = B("", "ZoomTV afsluiten", m.quit_app, icon="quit")
        self.b_quit.setObjectName("quit")
        self.row = row
        self.items_map = {
            "prev": self.b_prev, "next": self.b_next, "rew": self.b_rew, "back": self.b_back, "play": self.b_play,
            "fwd": self.b_fwd, "ff": self.b_ff, "live": self.b_live, "nextep": self.b_nextep,
            "restart": self.b_restart, "list": self.b_list, "guide": self.b_guide, "guide2": self.b_guide2,
            "audio": self.b_audio, "subs": self.b_subs, "zoom": self.b_zoom, "rec": self.b_rec, "sleep": self.b_sleep,
            "mute": self.b_mute, "vol": self.vol, "stop": self.b_stop, "set": self.b_set, "home": self.b_home,
            "fs": self.b_fs, "quit": self.b_quit,
        }
        self.apply_order()
        v.addLayout(row)

        self.tick = QTimer(self)
        self.tick.setInterval(500)
        self.tick.timeout.connect(self.refresh)

    # ------------------------------------------------------------- eigen knoppenvolgorde
    def order(self):
        o = [k for k in (self.main.s.get("bar_order") or []) if k in self.items_map or k in SPACERS]
        for n, k in enumerate(BAR_DEFAULT):      # nieuwe knoppen (latere versies) op hun vaste plek erbij
            if k not in o:
                prev = next((p for p in reversed(BAR_DEFAULT[:n]) if p in o), None)
                o.insert(o.index(prev) + 1 if prev else 0, k)
        return o

    def apply_order(self):
        row = self.row
        while row.count():
            row.takeAt(0)
        for k in self.order():
            if k == "stretch":
                row.addStretch(1)
            elif k in SPACERS:
                row.addSpacing(int(12 * self.sc()))
            else:
                row.addWidget(self.items_map[k])
        self._hide_user()

    def _hide_user(self):
        s = self.main.s
        if not s.get("bar_dedup_done"):
            # Home, Instellingen en Afsluiten staan al in de navigatie bovenin: niet dubbel in de balk
            s["bar_hidden"] = list(dict.fromkeys(list(s.get("bar_hidden") or []) + list(BAR_HIDDEN_DEFAULT)))
            s["bar_dedup_done"] = True
        for k in s.get("bar_hidden") or []:
            w = self.items_map.get(k)
            if w is not None:
                w.setVisible(False)

    def _btn(self, text, tip, fn, wide=False, icon=None):
        b = IconButton(icon)
        b.setText(text)
        b.setProperty("full", text)
        if not text:
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
        b.setToolTip(tip)
        b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)   # nooit afgekapte tekst
        b.setCursor(Qt.PointingHandCursor)
        b.setProperty("wide", wide)
        b.clicked.connect(fn)
        return b

    def _apply_scale(self):
        s = self.sc()
        if self._scale == round(s, 2):
            return
        self._scale = round(s, 2)
        f = lambda pt: f"{pt * s:.1f}pt"
        # MYTVOnline-stijl: geen kader, onderaan donker verloop; ronde pictogramknoppen, wit = gekozen
        o = T.OSD
        bg = (T.OSD_SOLID if self._opaque else
              f"qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba({o[0]},{o[1]},{o[2]},0), "
              f"stop:0.28 rgba({o[0]},{o[1]},{o[2]},170), stop:1 rgba({o[0]},{o[1]},{o[2]},240))")
        self.setStyleSheet(f"""
            #CtlBar {{ background: {bg}; border:none; border-radius:{int(14*s)}px; }}
            QLabel {{ background:transparent; color:{T.TEXT}; font-size:{f(11)}; }}
            #CtlChan {{ font-size:{f(17)}; color:white; font-weight:600; }}
            #CtlNow {{ font-size:{f(13)}; color:white; font-weight:600; }}
            #CtlTime {{ font-size:{f(11)}; color:{T.SUBTLE}; }}
            #CtlNext {{ font-size:{f(10.5)}; color:{T.SUBTLE}; }}
            #CtlClock {{ font-size:{f(14)}; color:white; }}
            QToolButton {{ background:transparent; border:none; border-radius:{int(19*s)}px;
                           color:white; font-size:{f(15)}; padding:{int(6*s)}px {int(9*s)}px; min-width:{int(38*s)}px;
                           min-height:{int(38*s)}px; }}
            QToolButton[wide="true"] {{ font-size:{f(11)}; padding:{int(7*s)}px {int(14*s)}px; }}
            QToolButton:hover {{ background:white; color:{T.SEL_TEXT}; }}
            QToolButton#rec_on {{ background:{T.RED}; }}
            QToolButton#quit:hover {{ background:{T.RED}; color:white; }}
            QToolButton#live_on {{ background:{T.RED}; color:white; font-size:{f(11)}; font-weight:bold;
                                   padding:{int(7*s)}px {int(12*s)}px; }}
            QToolButton#live_on:hover {{ background:{T.RED}; color:white; }}
            QToolButton#live_off {{ background:transparent; color:{T.SUBTLE}; border:2px solid {T.SUBTLE};
                                    font-size:{f(11)}; font-weight:bold; padding:{int(6*s)}px {int(11*s)}px; }}
            QToolButton#live_off:hover {{ color:white; border-color:{T.RED}; background:rgba(230,57,70,70); }}
            QProgressBar {{ background:rgba(255,255,255,55); border:none; border-radius:2px;
                            max-height:{int(4*s)}px; min-height:{int(4*s)}px; }}
            QProgressBar::chunk {{ background:white; border-radius:2px; }}
            QSlider::groove:horizontal {{ height:{int(4*s)}px; background:rgba(255,255,255,55); border-radius:2px; }}
            QSlider::sub-page:horizontal {{ background:white; border-radius:2px; }}
            QSlider::handle:horizontal {{ background:white; width:{int(14*s)}px; height:{int(14*s)}px;
                                          margin:-{int(5*s)}px 0; border-radius:{int(7*s)}px; }}
        """)
        for b in self.findChildren(IconButton):
            b.set_icon_size(20 * s)
        self.vol.setFixedWidth(int(150 * s))
        self.logo.setFixedSize(int(96 * s), int(50 * s))
        self.logo.setStyleSheet(f"background:rgba(255,255,255,235); border-radius:{int(8*s)}px; padding:{int(4*s)}px;")

    def set_text(self, b, full):
        """Tekst van een knop; in compacte stand alleen het pictogram."""
        b.setProperty("full", full)
        if self.compact and b.property("wide"):
            txt, style = "", Qt.ToolButtonIconOnly          # compact: alleen het pictogram
        else:
            txt, style = full, (Qt.ToolButtonTextBesideIcon if full else Qt.ToolButtonIconOnly)
        if b.text() != txt:                     # alleen echt wijzigen (anders deelt de balk zich steeds opnieuw in)
            b.setText(txt)
        if b.toolButtonStyle() != style:
            b.setToolButtonStyle(style)

    def _fit(self, width):
        """Past alles op één rij? Anders knoppen alleen met pictogram tonen."""
        wides = [b for b in self.findChildren(QToolButton) if b.property("wide")]
        for compact in (False, True):
            self.compact = compact
            for b in wides:
                self.set_text(b, b.property("full") if b.property("full") is not None else b.text())
            self.frame.layout().activate()
            if self.frame.sizeHint().width() <= width:
                break
        if not self.main.player_mode:          # nog te breed voor het kleine beeld: minder belangrijke knoppen weg
            for b in (self.vol, self.b_back, self.b_fwd, self.b_subs, self.b_prev, self.b_next):
                if self.frame.sizeHint().width() <= width:
                    break
                b.setVisible(False)
                self.frame.layout().activate()

    def place(self):
        self._apply_scale()
        vr, s = self.vrect(), self.sc()
        w = min(int(vr.width()), self.user_width(int(vr.width() - 60 * s)))
        # Alleen opnieuw passend maken als er iets veranderd is (breedte, schaal of welke knoppen zichtbaar
        # zijn). Bij elke muisbeweging opnieuw indelen liet de knoppen onder de muis knipperen.
        key = (w, round(s, 2), self.main.player_mode,
               tuple(bool(b.isVisibleTo(self)) for b in self.items_map.values()))
        if key != getattr(self, "_fit_key", None):
            self._fit(w)
            self._fit_key = (w, round(s, 2), self.main.player_mode,
                             tuple(bool(b.isVisibleTo(self)) for b in self.items_map.values()))
        self.layout().activate()
        h = max(self.sizeHint().height(), int(150 * s))
        self.setGeometry(vr.x() + (vr.width() - w) // 2, vr.bottom() - h - int(24 * s), w, h)

    def show_bar(self):
        self.main.banner.hide()
        self.refresh()
        self.pop(0)
        self.tick.start()

    def hide_bar(self):
        self.tick.stop()
        self.fade_out()

    def enterEvent(self, e):
        self.hover = True

    def leaveEvent(self, e):
        self.hover = False

    def wheelEvent(self, e):  # scrollen op de balk = volume
        self.main.volume(5 if e.angleDelta().y() > 0 else -5)
        self.refresh()

    # ------------------------------------------------------------- inhoud
    def refresh(self):
        self._refresh()
        if not self.main.player_mode:
            # klein beeld in het venster: alleen wat daar zin heeft
            for b in (self.b_guide2, self.b_list, self.b_home, self.b_set, self.b_quit):
                b.setVisible(False)
        self._hide_user()

    def _refresh(self):
        m = self.main
        vod = m.vod is not None
        now = dt.datetime.now()
        self.clock.setText(f"{now:%H:%M}")
        # Zichtbaarheid per knop één keer bepalen en alleen bij een echte verandering toepassen.
        # (Eerst aan- en dan weer uitzetten - zoals 'Gids op scherm 2' met één scherm - liet de hele rij
        # elke halve seconde verspringen: de knoppen onder de muis knipperden.)
        want = {"prev": not vod, "next": not vod, "list": not vod, "guide": not vod, "rec": not vod,
                "guide2": not vod and len(QGuiApplication.screens()) > 1, "stop": vod, "live": not vod,
                "nextep": vod and bool(m.vod_queue)}
        if vod or m.current is None:
            want["restart"] = False
        else:
            c0 = m.channels[m.current]
            want["restart"] = bool(m.can_catchup(c0, m.now_next(c0)[0]))
        hidden = set(m.s.get("bar_hidden") or [])
        for k, on in want.items():
            b = self.items_map[k]
            on = on and k not in hidden
            if b.isVisibleTo(self) != on:
                b.setVisible(on)
        if self.prog.isVisibleTo(self):
            self.prog.setVisible(False)     # live heeft nu ook een sleepbare tijdbalk
        self.b_fs.set_icon("fs" if m.player_mode else "zoom")
        tip = "Volledig beeld verlaten (Esc / dubbelklik)" if m.player_mode else "Volledig beeld (F / dubbelklik)"
        if self.b_fs.toolTip() != tip:
            self.b_fs.setToolTip(tip)
        sp = getattr(m, "trick_speed", 0)
        for b, txt in ((self.b_rew, f"{-sp}×" if sp < 0 else ""), (self.b_ff, f"{sp}×" if sp > 0 else "")):
            if b.text() != txt:
                b.setText(txt)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if txt else Qt.ToolButtonIconOnly)
        behind = m.behind_live() if not vod else 0
        # Live = niet zelf teruggespoeld/gepauzeerd (de normale buffer van een paar seconden telt niet),
        # of na vooruitspoelen weer helemaal bij.
        at_live = sp == 0 and ((not getattr(m, "shifted", False) and behind < 30) or behind <= 4)
        name = "live_on" if at_live else "live_off"
        if self.b_live.objectName() != name:
            self.b_live.setObjectName(name)
            self.b_live.style().unpolish(self.b_live)
            self.b_live.style().polish(self.b_live)
            self.b_live._render()
        self.b_live.set_icon_color("#ffffff" if at_live else T.SUBTLE)
        cur = Qt.ArrowCursor if at_live else Qt.PointingHandCursor
        if self.b_live.cursor().shape() != cur:
            self.b_live.setCursor(cur)
        left = m.sleep_left()
        txt = "" if left is None else ("einde" if left == "eov" else m._dur_label(left).replace(" min", "′"))
        if self.b_sleep.text() != txt:
            self.b_sleep.setText(txt)
            self.b_sleep.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if txt else Qt.ToolButtonIconOnly)
        self.b_sleep.set_icon_color(T.ACCENT if left is not None else None)
        paused = bool(m._opt("pause")) or sp != 0
        self.b_play.set_icon("play" if paused else "pause")
        muted = bool(m._opt("mute"))
        self.b_mute.set_icon("mute" if muted else "vol")
        try:
            vol = int(m.player["volume"])
        except Exception:
            vol = 0
        if not self.vol.isSliderDown() and time.time() - getattr(self, "_vol_touch", 0) > 1.0:
            self.vol.blockSignals(True)
            self.vol.setValue(vol)
            self.vol.blockSignals(False)
        rec = bool(m.live_rec)
        self.set_text(self.b_rec, "Stop opname" if rec else "Opnemen")
        self.b_rec.set_icon("stop" if rec else "rec")
        self.b_rec.set_icon_color("#ffffff" if rec else ("#ff6b75"))
        self.b_rec.setObjectName("rec_on" if rec else "")
        self.b_rec._render()
        self.b_rec.style().unpolish(self.b_rec)
        self.b_rec.style().polish(self.b_rec)
        if vod:
            v = m.vod
            self.logo.hide()
            self.chan.setText({"movie": "Film", "series": "Serie", "catchup": "Terugkijken"}.get(v["meta"].get("kind"), ""))
            self.now.setText(v["title"])
            self.time.setText("")
            pos, dur = m.prop("time-pos") or 0, m.prop("duration") or 0
            if not self.dragging:
                self.pos_lbl.setText(fmt_time(pos))
                self.seek.blockSignals(True)
                self.seek.setValue(int(1000 * pos / dur) if dur else 0)
                self.seek.blockSignals(False)
            self.dur_lbl.setText(fmt_time(dur) if dur else "")
            if dur:
                eind = now + dt.timedelta(seconds=max(0, dur - pos))
                mins = max(0, int(round((dur - pos) / 60.0)))
                rest = f"{mins // 60} u {mins % 60:02d} min" if mins >= 60 else f"{mins} min"
                self.next_lbl.setText(f"nog {rest}  ·  eindigt om {eind:%H:%M}")
            else:
                self.next_lbl.setText("")
            return
        if m.current is None:
            return
        c = m.channels[m.current]
        pm = m.logos.pixmap(c.logo) if c.logo and m.s.get("show_logos") else None
        self.logo.setVisible(pm is not None)
        if pm is not None:
            self.logo.setPixmap(pm.scaled(self.logo.size() * 0.82, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.chan.setText(f"{c.number}  {c.name}")
        cur, nxt = m.now_next(c)
        if cur:
            s0, e0 = cur[0].timestamp(), cur[1].timestamp()
            self._live_span = (s0, e0)
            self.time.setText(f"{cur[0].astimezone():%H:%M}–{cur[1].astimezone():%H:%M}")
            self.now.setText(cur[2] or "")
            self.seek.setVisible(True)
            if not self.dragging:
                watch = time.time() - (behind if not at_live else 0)
                self.seek.blockSignals(True)
                self.seek.setValue(int(1000 * max(0.0, min(1.0, (watch - s0) / max(1.0, e0 - s0)))))
                self.seek.blockSignals(False)
                # links: begintijd van het programma (live) of het tijdstip waar je terugkijkt
                self.pos_lbl.setText(f"{dt.datetime.fromtimestamp(watch):%H:%M}" if not at_live
                                     else f"{cur[0].astimezone():%H:%M}")
            left_min = max(0, int(round((e0 - time.time()) / 60.0)))
            self.dur_lbl.setText(f"{cur[1].astimezone():%H:%M}" + (f"  ·  nog {left_min} min" if left_min else ""))
        else:
            self._live_span = None
            self.seek.setVisible(False)
            self.time.setText("")
            self.now.setText("Geen programma-informatie")
            self.pos_lbl.setText("")
            self.dur_lbl.setText("")
        if not self.dragging:
            self.next_lbl.setText(f"Daarna {nxt[0].astimezone():%H:%M}  ·  {nxt[2]}" if nxt else "")

    def _vol_changed(self, v):
        self._vol_touch = time.time()
        try:
            self.main.player["volume"] = v
            self.main.s["volume"] = v
            if v and self.main._opt("mute"):
                self.main.player["mute"] = False
        except Exception:
            pass
        self.main.status_osd.refresh()

    def _live_time(self, val):
        s0, e0 = self._live_span
        return min(time.time(), s0 + (e0 - s0) * val / 1000.0)

    def _hover_text(self, val):
        m = self.main
        if m.vod is not None:
            dur = m.prop("duration") or 0
            return fmt_time(dur * val / 1000) if dur else ""
        if not self._live_span:
            return ""
        t = self._live_time(val)
        return f"{dt.datetime.fromtimestamp(t):%H:%M}  ·  {m.live_target_kind(t)}"

    def _seek_preview(self, val):
        m = self.main
        if m.vod is not None:
            dur = m.prop("duration") or 0
            self.pos_lbl.setText(fmt_time(dur * val / 1000))
            return
        if not self._live_span:
            return
        t = self._live_time(val)
        self.pos_lbl.setText(f"{dt.datetime.fromtimestamp(t):%H:%M}")
        self.next_lbl.setText(m.live_target_kind(t))

    def _seek_commit(self):
        self.dragging = False
        m = self.main
        if m.vod is None:
            if self._live_span:
                m.seek_live_to(self._live_time(self.seek.value()))
            self.refresh()
            return
        try:
            m.player.command("seek", str(self.seek.value() / 10.0), "absolute-percent")
        except Exception:
            pass

    def _popup(self, btn, menu):
        self.hover = True
        menu.aboutToHide.connect(lambda: setattr(self, "hover", False))
        # Zolang het menu openstaat krijgt de knop geen 'hover' (geen witte pil): pictogram dan in de gewone
        # kleur, anders werd het donker-op-donker en flitste het bij openen/sluiten.
        menu.adjustSize()
        menu.exec(btn.mapToGlobal(btn.rect().topLeft()) - QSizeOffset(menu))


    def _zoom_menu(self):
        m = self.main
        menu = QMenu(self)
        for i, name in enumerate(m.zoom_modes):
            a = menu.addAction(name, lambda i=i: m.set_zoom(i, remember=True))
            a.setCheckable(True)
            a.setChecked(i == m.zoom_mode)
        menu.addSeparator()
        box = QWidget()
        box.setStyleSheet(f"background:{T.PANEL2}; color:{T.TEXT};")
        bv = QVBoxLayout(box)
        bv.setContentsMargins(14, 8, 14, 10)
        for label, key, lo, hi, fn in (("Superzoom-sterkte  (Ctrl+Num 4/6)", "superzoom_strength", 0, 100, m.set_superzoom_strength),
                                       ("Boven/onder bijsnijden  (Ctrl+Num 8/2)", "superzoom_crop", 0, 20, m.set_superzoom_crop)):
            lab = QLabel()
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(int(m.s[key]))
            sl.setMinimumWidth(260)
            unit = "%"
            lab.setText(f"{label}: {sl.value()}{unit}")
            sl.valueChanged.connect(lambda v, lab=lab, label=label, fn=fn: (lab.setText(f"{label}: {v}%"), fn(v)))
            bv.addWidget(lab)
            bv.addWidget(sl)
        wa = QWidgetAction(menu)
        wa.setDefaultWidget(box)
        menu.addAction(wa)
        menu.addSeparator()
        menu.addAction("Inzoomen (+)", lambda: m.manual_zoom(0.1))
        menu.addAction("Uitzoomen (−)", lambda: m.manual_zoom(-0.1))
        menu.addAction("Zoom resetten (R)", m.reset_manual)
        return menu


def QSizeOffset(menu):
    """Menu boven de knop openen in plaats van eronder."""
    from PySide6.QtCore import QPoint
    return QPoint(0, menu.sizeHint().height() + 6)


class TopNav(OsdWindow):
    """Navigatie bovenin (volledig beeld): muis tegen de bovenrand."""

    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.frame = QFrame(self)
        self.frame.setObjectName("TopNavF")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.frame)
        h = QHBoxLayout(self.frame)
        h.setContentsMargins(18, 6, 18, 6)
        brand = QLabel("zoom<b>TV</b>")           # zelfde logo als in de zijbalk van het venster
        brand.setObjectName("TNBrand")
        h.addWidget(brand)
        h.addSpacing(24)
        self.b_guide = None
        acts = {"guide": main.open_guide, "search": lambda: main.open_search(), "settings": main.open_settings}
        # zelfde onderdelen, pictogrammen en volgorde als de zijbalk
        for key, icon, label in (("home", "home", "Home"), ("live", "tv", "Live TV"), ("movies", "film", "Films"),
                                 ("series", "series", "Series"), ("media", "folder", "Mijn media"), ("recs", "rec", "Opnames"),
                                 (None, "guide", "TV-gids"), (None, "search", "Zoeken"),
                                 (None, "settings", "Instellingen")):
            b = QPushButton(f" {label}")
            b.setIcon(T.ui_qicon(icon, 20, T.MUTED))
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor)
            if key:
                b.clicked.connect(lambda _=False, k=key: (self.hide(), main.go(k)))
            else:
                b.clicked.connect(lambda _=False, f=acts[icon]: (self.hide(), f()))
            if icon == "guide":
                self.b_guide = b
            h.addWidget(b)
        h.addStretch(1)
        self.clock = QLabel("")
        self.clock.setObjectName("TNClock")
        h.addWidget(self.clock)
        h.addSpacing(10)
        q = QPushButton()
        q.setIcon(icons.icon("quit", "#ffffff", 20))
        q.setIconSize(QSize(18, 18))
        q.setObjectName("TNQuit")
        q.setCursor(Qt.PointingHandCursor)
        q.setToolTip("ZoomTV afsluiten")
        q.clicked.connect(main.quit_app)
        h.addWidget(q)

    def place_shifted(self):
        # altijd strak tegen de bovenrand: geen OLED-verschuiving (die gaf een kier boven de balk);
        # de balk staat maar kort in beeld
        self.place()

    def full_opacity(self):
        # net als de mini-gids en de zenderlijst: altijd iets doorzichtig (max. 90 %), de schuif nog meer
        return min(0.9, super().full_opacity())

    def showEvent(self, e):
        # bij een film/serie geen 'TV-gids'-knop: daar heeft de gids geen zin
        self.b_guide.setVisible(self.main.vod is None)
        super().showEvent(e)

    def place(self):
        vr, s = self.vrect(), self.sc()
        self.setStyleSheet(f"""
            #TopNavF {{ background: rgba({T.OSD[0]},{T.OSD[1]},{T.OSD[2]},228); border-bottom:1px solid {T.LINE}; }}
            QLabel {{ background:transparent; color:white; }}
            #TNBrand {{ font-size:{15*s:.1f}pt; font-weight:bold; border:2px solid white; border-radius:{int(9*s)}px;
                        padding:{int(1*s)}px {int(9*s)}px; }}
            #TNClock {{ font-size:{15*s:.1f}pt; font-weight:bold; }}
            QPushButton {{ background:transparent; border:none; color:{T.MUTED}; font-size:{12.5*s:.1f}pt;
                           padding:{int(10*s)}px {int(18*s)}px; }}
            QPushButton:hover {{ color:white; border-bottom:3px solid {T.ACCENT}; }}
            #TNQuit {{ color:white; border:1px solid {T.LINE}; border-radius:{int(8*s)}px; }}
            #TNQuit:hover {{ background:{T.RED}; border-color:{T.RED}; }}
        """)
        self.clock.setText(f"{dt.datetime.now():%H:%M}")
        h = int(64 * s)
        self.setGeometry(vr.x(), vr.y(), vr.width(), h)


class ClickCatcher(OsdWindow):
    USE_OSD_OPACITY = False
    """Onzichtbare muislaag over de video in volledig beeld.

    mpv geeft enkele klikken niet door en houdt de cursor zelf vast. Met deze laag krijgt ZoomTV alle
    muisacties zelf binnen (klik, dubbelklik, middenklik, rechtsklik, scrollen) en kan het de cursor
    betrouwbaar verbergen. Alpha 1/255: onzichtbaar, maar Windows stuurt klikken er wel naartoe.
    """

    def __init__(self, main):
        super().__init__(main, interactive=True)
        self.setMouseTracking(True)
        # de muislaag moet altijd doorzichtig blijven, ook als de OSD's dekkend zijn
        self._opaque = False
        self.setAttribute(Qt.WA_TranslucentBackground)

    def place(self):
        self.setGeometry(self.vrect())

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)

    def _paint(self, p):
        from PySide6.QtGui import QColor
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))

    # --- Ligt de muislaag per ongeluk BOVEN een eigen venster (bedieningsbalk, navigatie, gids, menu)?
    # Op Windows kan de volgorde van de vensters soms omdraaien. Dan kwam elke klik op een knop van de balk
    # bij deze laag terecht als 'klik op het beeld' = pauze, en deed de knop zelf niets. Daarom:
    #  - muis boven zo'n venster: dat venster meteen weer bovenop leggen (herstelt de volgorde);
    #  - klik toch hier binnen: doorgeven aan de knop eronder, en NOOIT als klik op het beeld tellen.
    def osd_at(self, gpos):
        """Eigen zichtbaar venster op deze schermplek (behalve deze laag en het hoofdvenster), of None."""
        from PySide6.QtWidgets import QApplication
        m = self.main
        for w in QApplication.topLevelWidgets():
            try:
                if (w is self or w is m or not w.isVisible() or w.isMinimized()
                        or (w.windowFlags() & Qt.WindowTransparentForInput)
                        or getattr(w, "_hiding", False) or w.windowOpacity() < 0.05):
                    continue
                if w.frameGeometry().contains(gpos):
                    return w
            except RuntimeError:          # venster wordt net opgeruimd
                continue
        return None

    def _send(self, target, e, typ):
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
        gp = e.globalPosition()
        local = QPointF(target.mapFromGlobal(gp.toPoint()))
        scene = QPointF(target.window().mapFromGlobal(gp.toPoint()))
        button = Qt.NoButton if typ == QEvent.MouseMove else e.button()
        QApplication.sendEvent(target, QMouseEvent(typ, local, scene, gp, button, e.buttons(), e.modifiers()))

    def _forward(self, e, typ):
        """Klik die voor een knop van een eigen venster bedoeld was: daarheen sturen (+ venster bovenop)."""
        gpos = e.globalPosition().toPoint()
        w = self.osd_at(gpos)
        if w is None:
            return False
        w.raise_()
        target = w.childAt(w.mapFromGlobal(gpos)) or w
        self._fwd = target
        self.main.click_note("muislaag lag boven een venster: klik doorgegeven")
        try:
            self._send(target, e, typ)
        except RuntimeError:
            self._fwd = None
        return True

    def mouseMoveEvent(self, e):
        fwd = getattr(self, "_fwd", None)
        if fwd is not None and e.buttons():
            try:                            # bijv. slepen met de tijdbalk
                from PySide6.QtCore import QEvent
                self._send(fwd, e, QEvent.MouseMove)
            except RuntimeError:
                self._fwd = None
            return
        w = self.osd_at(e.globalPosition().toPoint())
        if w is not None and w is not getattr(self, "_raised_for", None):
            self._raised_for = w
            w.raise_()                      # de muislaag hoort ónder de balk en de gids te liggen
            self.main.click_note("muislaag lag boven een venster: venster weer bovenop gelegd")
        elif w is None:
            self._raised_for = None

    # De klik pas afhandelen nádat Qt klaar is met deze muisgebeurtenis. Rechtsklik opent een menu en daaruit
    # bijv. Instellingen; als dat allemaal binnen de muisafhandeling van dít venster gebeurde en het venster
    # intussen verborgen of verplaatst werd, crashte ZoomTV bij terugkeer (crash.log: access violation).
    def mousePressEvent(self, e):
        from PySide6.QtCore import QEvent
        if e.button() == Qt.LeftButton and self._forward(e, QEvent.MouseButtonPress):
            return
        k = {Qt.LeftButton: "MBTN_LEFT", Qt.MiddleButton: "MBTN_MID", Qt.RightButton: "MBTN_RIGHT"}.get(e.button())
        if k:
            QTimer.singleShot(0, lambda k=k: self.main.handle_key(k))
        # Windows legt een aangeklikt venster soms bovenop: daarna lag deze laag boven de balk (geen hover,
        # elke klik op een knop = pauze) tot de balk opnieuw verscheen. Dus: balk & co meteen weer erboven.
        QTimer.singleShot(0, self.main.raise_osds)
        QTimer.singleShot(250, self.main.raise_osds)

    def mouseReleaseEvent(self, e):
        QTimer.singleShot(0, self.main.raise_osds)
        fwd = getattr(self, "_fwd", None)
        if fwd is not None:
            self._fwd = None
            try:
                from PySide6.QtCore import QEvent
                self._send(fwd, e, QEvent.MouseButtonRelease)
            except RuntimeError:
                pass

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            from PySide6.QtCore import QEvent
            if self._forward(e, QEvent.MouseButtonPress):     # snel 2× op een knop: gewoon 2 klikken
                return
            QTimer.singleShot(0, lambda: self.main.handle_key("MBTN_LEFT_DBL"))

    def wheelEvent(self, e):
        self.main.handle_key("WHEEL_UP" if e.angleDelta().y() > 0 else "WHEEL_DOWN")

    def show_layer(self):
        if not self.can_show():
            return
        self.place()
        self.setWindowOpacity(1.0)
        self._hiding = False
        self.show()
