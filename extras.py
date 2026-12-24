"""ZoomTV - extra vensters: herinnering-melding en groepenbeheer. (Zoeken staat in search.py.)"""
import datetime as dt
import time
import uuid

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QLabel,
                               QPushButton, QMenu, QWidget, QFrame, QCheckBox, QDialogButtonBox)

import icons
import ui_theme as T

DAGEN = ["ma", "di", "wo", "do", "vr", "za", "zo"]


def when(d):
    d = d.astimezone()
    return f"{DAGEN[d.weekday()]} {d:%H:%M}"


class ReminderPopup(QWidget):
    """Melding rechtsonder: 'Over 1 minuut begint …' met knop Kijken."""

    def __init__(self, main, rem):
        # Eigendom van ZoomTV als dat zichtbaar is (staat dan altijd boven het volledige beeld);
        # zelfstandig als ZoomTV geminimaliseerd is (eigen vensters zouden dan verborgen blijven).
        owner = main if main.isVisible() and not main.isMinimized() else None
        super().__init__(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.main, self.rem = main, rem
        self.setAttribute(Qt.WA_DeleteOnClose)
        f = QFrame(self)
        f.setStyleSheet(f"QFrame {{ background:{T.PANEL2}; border:2px solid {T.ACCENT}; border-radius:14px; }}"
                        f"QLabel {{ background:transparent; border:none; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(f)
        v = QVBoxLayout(f)
        v.setContentsMargins(18, 14, 18, 14)
        start = dt.datetime.fromtimestamp(rem["start"])
        top = QHBoxLayout()
        bell = QLabel()
        bell.setPixmap(icons.pixmap("bell", T.ACCENT, 20))
        t = QLabel(f"Om {start:%H:%M} begint")
        t.setStyleSheet(f"color:{T.ACCENT}; font-weight:bold;")
        top.addWidget(bell)
        top.addWidget(t, 1)
        title = QLabel(rem["title"])
        title.setStyleSheet("font-size:14pt; font-weight:bold; color:white;")
        title.setWordWrap(True)
        ch = QLabel(f"op {rem['channel_name']}")
        ch.setObjectName("Muted")
        v.addLayout(top)
        v.addWidget(title)
        v.addWidget(ch)
        row = QHBoxLayout()
        watch = QPushButton("Kijken")
        watch.setIcon(icons.icon("play", T.SEL_TEXT, 16))
        watch.setObjectName("primary")
        watch.clicked.connect(self.watch)
        close = QPushButton("Sluiten")
        close.clicked.connect(self.close)
        row.addWidget(watch)
        row.addWidget(close)
        v.addLayout(row)
        self.resize(420, 190)
        scr = main.screen().availableGeometry()
        self.move(scr.right() - self.width() - 24, scr.bottom() - self.height() - 24)
        QTimer.singleShot(5 * 60 * 1000, self.close)

    def watch(self):
        i = self.main.channel_by_url(self.rem["channel_url"])
        if i is not None:
            if not self.main.player_mode:
                self.main.go("live")
            self.main.play(i)
            self.main.showNormal() if self.main.isMinimized() else None
            self.main.raise_()
            self.main.activateWindow()
        self.close()


class GroupManager(QDialog):
    """Groepen tonen/verbergen (vinkje = zichtbaar)."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Groepen beheren — ZoomTV")
        T.fit_to_screen(self, 560, 720)
        v = QVBoxLayout(self)
        lab = QLabel("Vink de groepen aan die je wilt zien. Verborgen groepen verdwijnen uit de zenderlijst, "
                     "'Alle zenders', de mini-gids en de TV-gids.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Filter groepen, bijv. UK of Sport")
        self.q.addAction(icons.icon("search", T.MUTED, 18), QLineEdit.LeadingPosition)
        self.q.textChanged.connect(self._filter)
        v.addWidget(self.q)
        self.lst = QListWidget()
        hidden = set(main.s.get("hidden_groups", []))
        counts = {}
        for c in main.channels:
            counts[c.group] = counts.get(c.group, 0) + 1
        for gname in sorted(counts, key=lambda x: (x or "").lower()):
            shown = main.group_label(gname) if gname and hasattr(main, "group_label") else gname
            it = QListWidgetItem(f"{shown or '(zonder groep)'}   ·  {counts[gname]}")
            it.setData(Qt.UserRole, gname)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked if gname in hidden else Qt.Checked)
            self.lst.addItem(it)
        v.addWidget(self.lst, 1)
        row = QHBoxLayout()
        for text, state in (("Zichtbare aan", Qt.Checked), ("Zichtbare uit", Qt.Unchecked)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, st=state: self._set_all(st))
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _filter(self, t):
        t = t.strip().lower()
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            it.setHidden(bool(t) and t not in it.text().lower())

    def _set_all(self, st):
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            if not it.isHidden():
                it.setCheckState(st)

    def hidden(self):
        return [self.lst.item(i).data(Qt.UserRole) for i in range(self.lst.count())
                if self.lst.item(i).checkState() != Qt.Checked]


KEYS = [
    ("Kijken", "tv", [("Klik op zender", "afspelen in de preview"), ("Nog een klik / Enter", "volledig beeld"),
                      ("F  /  dubbelklik", "volledig beeld aan / uit"), ("Esc", "terug (volledig beeld uit, naar Home)"),
                      ("F11", "hele venster volledig scherm"), ("I", "zenderbalk met programma-info"), ("T", "stream-info (beeld, geluid, verbinding)"),
                      ("Enter  /  E", "mini-gids in beeld"), ("G", "TV-gids"), ("L", "zenderlijst tonen / verbergen"),
                      ("Ctrl+F", "zoeken: zenders, gids, films, series")]),
    ("Zappen", "list", [("↑ ↓  /  PgUp PgDn", "vorige / volgende zender"), ("0–9  (+ Enter)", "zendernummer intikken"),
                        ("Backspace", "vorige zender"), ("Ctrl+D", "favoriet aan / uit")]),
    ("Spoelen en films", "ff", [("← →", "10 seconden terug / vooruit"), ("Shift + ← →", "spoelen 2× 4× 8× 16× 32×"),
                                ("Spatie", "pauze"), ("End", "terug naar live"), ("Home", "film vanaf het begin"),
                                ("N", "volgende aflevering")]),
    ("Superzoom en beeld", "zoom", [("Z", "volgende zoomstand"), ("Ctrl+Num 4 / 6   [ ]", "Superzoom zwakker / sterker"),
                                    ("Ctrl+Num 8 / 2", "meer / minder bijsnijden"), ("Alt + ↑ ↓", "boven-onder bijsnijden"),
                                    ("+  /  −", "in- / uitzoomen"), ("Ctrl + pijltjes", "beeld verschuiven"),
                                    ("R", "zoom resetten"), ("H", "HDR-stand (True Black 500 / Peak 1300 / …)"), ("D", "deinterlacing")]),
    ("Geluid", "audio", [("Scrollwiel", "volume"), ("M  /  middelste knop", "dempen"),
                         ("A", "audiospoor (één spoor: beide / links / rechts)"), ("S", "ondertitels"),
                         ("Ctrl+A", "ander geluidsapparaat (headset ↔ versterker)")]),
    ("Opnemen", "rec", [("O", "opnemen wat je kijkt / stoppen"), ("P", "opnames en planning")]),
    ("Muis (volledig beeld)", "menu", [("Muis bewegen", "bedieningsbalk (na 3 s weer weg)"),
                                       ("Enkele klik", "balk tonen / verbergen"), ("Rechtsklik", "menu"),
                                       ("Linkerrand", "zenderlijst"), ("Bovenrand", "navigatie"),
                                       ("Scrollwiel op zendernaam", "zappen")]),
]


class KeysDialog(QDialog):
    """Sneltoetsen, overzichtelijk per onderwerp (toets als 'knopje', uitleg ernaast)."""

    def __init__(self, main):
        super().__init__(main)
        from PySide6.QtWidgets import QGridLayout, QScrollArea
        self.setWindowTitle("Sneltoetsen — ZoomTV")
        T.fit_to_screen(self, 1680, 860)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 16)
        head = QLabel("Sneltoetsen")
        head.setStyleSheet("font-size:18pt; font-weight:bold; color:white;")
        outer.addWidget(head)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(18)
        pill = (f"background:rgba(255,255,255,22); border:1px solid rgba(255,255,255,55); border-radius:7px;"
                f" padding:2px 9px; font-weight:bold; color:white;")
        for n, (title, icon, rows) in enumerate(KEYS):
            box = QFrame()
            box.setStyleSheet("QFrame#KeyBox { background:rgba(0,0,0,45); border-radius:14px; }")
            box.setObjectName("KeyBox")
            bv = QVBoxLayout(box)
            bv.setContentsMargins(16, 12, 16, 14)
            bv.setSpacing(7)
            th = QHBoxLayout()
            ic = QLabel()
            ic.setPixmap(icons.pixmap(icon, T.ACCENT, 18))
            tl = QLabel(title.upper())
            tl.setObjectName("ColTitle")
            th.addWidget(ic)
            th.addWidget(tl, 1)
            bv.addLayout(th)
            g = QGridLayout()
            g.setHorizontalSpacing(12)
            g.setVerticalSpacing(6)
            for r, (key, what) in enumerate(rows):
                k = QLabel(key)
                k.setStyleSheet(pill)
                d = QLabel(what)
                d.setWordWrap(True)
                d.setStyleSheet(f"color:{T.SUBTLE};")
                g.addWidget(k, r, 0, Qt.AlignLeft | Qt.AlignVCenter)
                g.addWidget(d, r, 1)
            g.setColumnStretch(1, 1)
            bv.addLayout(g)
            bv.addStretch(1)
            grid.addWidget(box, n // 4, n % 4)
        for c in range(4):
            grid.setColumnStretch(c, 1)
        sc.setWidget(inner)
        outer.addWidget(sc, 1)
        foot = QLabel("De zoomstand wordt per zender onthouden.  ·  Slaaptimer: menu ☰ of rechtsklik → Kijken → "
                      "Slaaptimer.  ·  Alles staat ook in het menu (☰ of rechtermuisknop).")
        foot.setObjectName("Muted")
        foot.setWordWrap(True)
        outer.addWidget(foot)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Close).setText("Sluiten")
        outer.addWidget(bb)


class SubtitleDialog(QDialog):
    """Ondertitels aanpassen: lettertype, grootte in pixels, rand, schaduw, kleur, donker vlak, positie.
    Alles wordt meteen toegepast, zodat je het in de film/uitzending ziet."""

    def __init__(self, main):
        from PySide6.QtWidgets import (QFormLayout, QComboBox, QSpinBox, QDoubleSpinBox, QSlider)
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtCore import Qt
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Ondertitels aanpassen")
        self.setObjectName("SubDlg")
        self.setStyleSheet(f"#SubDlg {{ background:{T.OSD_SOLID}; }}")
        self._busy = True
        v = QVBoxLayout(self)
        tip = QLabel("Wat je verandert zie je meteen in de film of uitzending. Alles wordt onthouden.")
        tip.setStyleSheet(f"color:{T.MUTED};")
        v.addWidget(tip)
        f = QFormLayout()
        f.setVerticalSpacing(10)
        v.addLayout(f)

        self.style = QComboBox()
        self.style.addItems(main.SUB_STYLES)
        f.addRow("Stijl:", self.style)

        self.font = QComboBox()
        self.font.addItem("(standaard)", "")
        for fam in QFontDatabase.families():
            if not fam.startswith("@"):
                self.font.addItem(fam, fam)
        self.font.setMaxVisibleItems(20)
        self.bold = QCheckBox("Vet")
        row = QHBoxLayout()
        row.addWidget(self.font, 1)
        row.addWidget(self.bold)
        f.addRow("Lettertype:", row)

        self.px = QSpinBox()
        self.px.setRange(14, 140)
        self.px.setSuffix(" px")
        self.px.setToolTip("Lettergrootte in pixels bij een beeldhoogte van 720; op een groter scherm schaalt hij mee.\n"
                           "Normaal = 38 px.")
        f.addRow("Grootte:", self.px)

        self.color = self._color_button("Tekstkleur kiezen")
        f.addRow("Tekstkleur:", self.color)

        self.border = QDoubleSpinBox()
        self.border.setRange(0, 10)
        self.border.setSingleStep(0.5)
        self.border.setDecimals(1)
        self.border.setToolTip("Dikte van de rand om de letters (0 = geen rand)")
        self.bcolor = self._color_button("Randkleur kiezen")
        row = QHBoxLayout()
        row.addWidget(self.border)
        row.addWidget(QLabel("kleur"))
        row.addWidget(self.bcolor)
        row.addStretch(1)
        f.addRow("Rand om de letters:", row)

        self.shadow = QSpinBox()
        self.shadow.setRange(0, 8)
        self.shadow.setToolTip("Schaduw onder de letters (0 = geen schaduw)")
        f.addRow("Schaduw:", self.shadow)

        self.box = QCheckBox("Donker vlak achter de tekst")
        self.box_alpha = QSlider(Qt.Horizontal)
        self.box_alpha.setRange(20, 100)
        self.box_alpha.setToolTip("Hoe donker het vlak is")
        row = QHBoxLayout()
        row.addWidget(self.box)
        row.addWidget(self.box_alpha, 1)
        f.addRow("Achtergrond:", row)

        self.pos = QComboBox()
        self.pos.addItems([x[0] for x in main.SUB_POS])
        f.addRow("Positie:", self.pos)

        bb = QHBoxLayout()
        reset = QPushButton("Standaard")
        reset.setToolTip("Terug naar: wit met zwarte rand, normaal formaat")
        reset.clicked.connect(self._reset)
        close = QPushButton("Sluiten")
        close.clicked.connect(self.accept)
        bb.addWidget(reset)
        bb.addStretch(1)
        bb.addWidget(close)
        v.addLayout(bb)

        self._load()
        self._busy = False
        self.style.currentIndexChanged.connect(self._style_chosen)
        for w in (self.font, self.pos):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.px, self.border, self.shadow):
            w.valueChanged.connect(self._changed)
        for w in (self.bold, self.box):
            w.toggled.connect(self._changed)
        self.box_alpha.valueChanged.connect(self._changed)
        self.resize(560, self.sizeHint().height())

    # ---------------------------------------------------------------- hulp
    def _color_button(self, title):
        b = QPushButton()
        b.setFixedSize(54, 28)
        b.color = "#FFFFFF"

        def pick():
            from PySide6.QtWidgets import QColorDialog
            from PySide6.QtGui import QColor
            c = QColorDialog.getColor(QColor(b.color), self, title)
            if c.isValid():
                self._set_color(b, c.name().upper())
                self._changed()
        b.clicked.connect(pick)
        return b

    @staticmethod
    def _set_color(b, col):
        b.color = col
        b.setStyleSheet(f"QPushButton {{ background:{col}; border:1px solid rgba(255,255,255,90); border-radius:6px; }}")

    def _load(self):
        m = self.main
        st = int(m.s.get("sub_style", 0))
        self.style.setCurrentIndex(st)
        if st in m.SUB_PRESETS:
            col, bcol, bsize, shadow, box = m.SUB_PRESETS[st]
        else:
            col, bcol = m.sub_val("sub_color"), m.sub_val("sub_border_color")
            bsize, shadow, box = m.sub_val("sub_border"), m.sub_val("sub_shadow"), m.sub_val("sub_box")
        i = self.font.findData(m.sub_val("sub_font") or "")
        self.font.setCurrentIndex(max(0, i))
        self.bold.setChecked(bool(m.sub_val("sub_bold")))
        self.px.setValue(int(m.sub_val("sub_px")))
        self._set_color(self.color, col)
        self._set_color(self.bcolor, bcol)
        self.border.setValue(float(bsize))
        self.shadow.setValue(int(shadow))
        self.box.setChecked(bool(box))
        self.box_alpha.setValue(int(m.sub_val("sub_box_alpha")))
        self.pos.setCurrentIndex(int(m.s.get("sub_pos", 0)))
        self._enable()
        self._look_at_load = self._look()

    def _enable(self):
        # alles blijft bruikbaar; alleen wat bij een donker vlak niet meetelt (rand) of zonder vlak (donkerte)
        box = self.box.isChecked()
        self.box_alpha.setEnabled(box)
        self.border.setEnabled(not box)
        self.bcolor.setEnabled(not box)

    def _look(self):
        return (self.color.color, self.bcolor.color, round(self.border.value(), 1), self.shadow.value(),
                self.box.isChecked(), self.bold.isChecked())

    def _style_chosen(self, i):
        if self._busy:
            return
        m = self.main
        m.s["sub_style"] = i
        if i in m.SUB_PRESETS:
            col, bcol, bsize, shadow, box = m.SUB_PRESETS[i]
            m.s.update(sub_color=col, sub_border_color=bcol, sub_border=bsize, sub_shadow=shadow, sub_box=box)
        self._busy = True
        self._load()
        self._busy = False
        m.set_sub("sub_style", i)

    def _changed(self, *_):
        if self._busy:
            return
        m = self.main
        st = self.style.currentIndex()
        vals = dict(sub_font=self.font.currentData() or "", sub_bold=self.bold.isChecked(), sub_px=self.px.value(),
                    sub_pos=self.pos.currentIndex())
        look_changed = self._look() != self._look_at_load
        if st != 0 or look_changed:
            vals.update(sub_color=self.color.color, sub_border_color=self.bcolor.color, sub_border=self.border.value(),
                        sub_shadow=self.shadow.value(), sub_box=self.box.isChecked(),
                        sub_box_alpha=self.box_alpha.value())
            # zelf iets aan de vormgeving veranderd: dan is het een eigen instelling
            pre = m.SUB_PRESETS.get(st)
            now = (vals["sub_color"], vals["sub_border_color"], vals["sub_border"], vals["sub_shadow"], vals["sub_box"])
            if st == 0 or pre is None or tuple(pre) != now:
                if st != 4:
                    self._busy = True
                    self.style.setCurrentIndex(4)
                    self._busy = False
                st = 4
        m.s.update(vals)
        m.s["sub_style"] = st
        self._enable()
        m.set_sub("sub_style", st)

    def _reset(self):
        m = self.main
        m.s.update(sub_font="", sub_bold=True, sub_px=38, sub_pos=0, sub_box_alpha=75)
        self.style.setCurrentIndex(1)       # roept _style_chosen aan
        if self.style.currentIndex() == 1:
            self._style_chosen(1)
