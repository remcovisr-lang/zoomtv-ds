"""Opnames plannen: per zender en per dag (tot 7 dagen vooruit) programma's aanvinken om op te nemen."""
import datetime as dt
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush, QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QComboBox, QLineEdit, QListWidget, QListWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QLabel, QPushButton, QSplitter, QWidget, QHeaderView,
                               QAbstractItemView)

import ui_theme as T
from guide import clean_overlaps, dag

REC = QColor("#ff4a4a")


class PlannerDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Opnames plannen — ZoomTV")
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint |
                            Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        T.fit_to_screen(self, 1250, 780)
        self.setObjectName("PlanDlg")
        self.setStyleSheet(f"#PlanDlg {{ background:{T.OSD_SOLID}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 10, 10, 10)

        top = QHBoxLayout()
        head = QLabel("Opnames plannen")
        head.setStyleSheet("font-size:15pt; font-weight:bold;")
        top.addWidget(head)
        top.addSpacing(20)
        top.addWidget(QLabel("Dag:"))
        self.day = QComboBox()
        self.day.setMinimumWidth(200)
        top.addWidget(self.day)
        top.addStretch(1)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color:{T.MUTED};")
        top.addWidget(self.info)
        v.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        # ---- links: groep + zoeken + zenders
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        self.group = QComboBox()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoek zender…")
        self.search.setClearButtonEnabled(True)
        self.chans = QListWidget()
        self.chans.setStyleSheet("QListWidget::item { padding:6px 4px; }")
        lv.addWidget(self.group)
        lv.addWidget(self.search)
        lv.addWidget(self.chans, 1)
        split.addWidget(left)
        # ---- rechts: programma's
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        self.chan_lbl = QLabel("Kies links een zender")
        self.chan_lbl.setStyleSheet("font-size:13pt; font-weight:bold;")
        rv.addWidget(self.chan_lbl)
        self.progs = QTreeWidget()
        self.progs.setColumnCount(3)
        self.progs.setHeaderLabels(["Opnemen", "Wanneer", "Programma"])
        self.progs.setRootIsDecorated(False)
        self.progs.setUniformRowHeights(True)
        self.progs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.progs.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.progs.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.progs.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.progs.setStyleSheet("QTreeWidget::item { padding:5px 2px; }")
        rv.addWidget(self.progs, 1)
        self.desc = QLabel("")
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet(f"color:{T.SUBTLE}; padding:6px 2px;")
        self.desc.setMinimumHeight(60)
        self.desc.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        rv.addWidget(self.desc)
        btns = QHBoxLayout()
        self.rec_btn = QPushButton("Opnemen")
        self.rec_btn.setIcon(T.micon("rec", 16))
        self.rec_btn.setToolTip("Gekozen programma's opnemen (Ctrl/Shift-klik = meerdere kiezen)")
        self.cancel_btn = QPushButton("Opname annuleren")
        self.cancel_btn.setIcon(T.micon("close", 16))
        self.series_btn = QPushButton("Elke aflevering…")
        self.series_btn.setIcon(T.micon("rec", 16))
        self.series_btn.setToolTip("Serie-opname: elke aflevering van dit programma op deze zender opnemen,\n"
                                   "ook afleveringen die later in de gids verschijnen")
        self.bell_btn = QPushButton("Herinner me")
        self.bell_btn.setIcon(T.micon("bell", 16))
        recs_btn = QPushButton("Alle opnames…")
        recs_btn.setIcon(T.micon("recs", 16))
        close = QPushButton("Sluiten")
        for b in (self.rec_btn, self.cancel_btn, self.series_btn, self.bell_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(recs_btn)
        btns.addWidget(close)
        rv.addLayout(btns)
        hint = QLabel("Klik op het rondje = opnemen aan/uit · dubbelklik = ook · Ctrl/Shift-klik = meerdere tegelijk")
        hint.setStyleSheet(f"color:{T.MUTED};")
        rv.addWidget(hint)
        split.addWidget(right)
        split.setSizes([330, 900])
        v.addWidget(split, 1)

        self.group.currentIndexChanged.connect(self.fill_channels)
        self.search.textChanged.connect(self.fill_channels)
        self.chans.currentRowChanged.connect(lambda _r: self.fill_progs())
        self.day.currentIndexChanged.connect(lambda _i: self.fill_progs())
        self.progs.itemSelectionChanged.connect(self._selected)
        self.progs.itemClicked.connect(self._clicked)
        self.progs.itemDoubleClicked.connect(lambda it, _c: self._toggle([it]))
        self.rec_btn.clicked.connect(lambda: self._set(self.progs.selectedItems(), True))
        self.cancel_btn.clicked.connect(lambda: self._set(self.progs.selectedItems(), False))
        self.bell_btn.clicked.connect(self._bell)
        self.series_btn.clicked.connect(self._series)
        recs_btn.clicked.connect(main.open_recordings)
        close.clicked.connect(self.close)
        self._fill_days()
        self._fill_groups()

    # ------------------------------------------------------------------ vullen
    def _fill_days(self):
        self.day.blockSignals(True)
        self.day.clear()
        self.day.addItem("Alle dagen (7 dagen vooruit)", None)
        today = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        for n in range(8):
            d = today + dt.timedelta(days=n)
            name = "Vandaag" if n == 0 else "Morgen" if n == 1 else dag(d, False).capitalize()
            self.day.addItem(f"{name}  {d:%d-%m}", d.timestamp())
        self.day.setCurrentIndex(1)
        self.day.blockSignals(False)

    def _fill_groups(self):
        m = self.main
        self.group.blockSignals(True)
        self.group.clear()
        for i in range(m.group.count()):
            raw = m.group.itemText(i)
            self.group.addItem(m.group_label(raw) if hasattr(m, "group_label") else raw, raw)
        self.group.setCurrentIndex(max(0, m.group.currentIndex()))
        self.group.blockSignals(False)
        self.fill_channels()

    def _programmes(self, c):
        m = self.main
        progs = m.epg._programmes(c) if m.epg else []
        if not progs and c.stream_id is not None and c.stream_id in getattr(m, "short_epg", {}):
            progs = m.short_epg[c.stream_id][1]
        return progs

    def fill_channels(self, *_):
        m = self.main
        q = self.search.text().strip().lower()
        want = m.channels[m.current].url if m.current is not None and m.current < len(m.channels) else None
        cur_url = self._chan().url if self._chan() is not None else want
        self.chans.blockSignals(True)
        self.chans.clear()
        pick = 0
        for i in m.channels_in_group(self.group.currentIndex()):
            c = m.channels[i]
            if q and q not in c.name.lower():
                continue
            if not self._programmes(c):
                continue                      # zonder gids valt er niets te plannen
            it = QListWidgetItem(c.name)
            it.setData(Qt.UserRole, i)
            ico = m.logos.icon(c.logo) if c.logo and m.s.get("show_logos", True) else None
            if ico is not None and not ico.isNull():
                it.setIcon(ico)
            self.chans.addItem(it)
            if c.url == cur_url:
                pick = self.chans.count() - 1
        self.chans.blockSignals(False)
        if self.chans.count():
            self.chans.setCurrentRow(pick)
        self.fill_progs()

    def _chan(self):
        it = self.chans.currentItem() if hasattr(self, "chans") else None
        if it is None:
            return None
        return self.main.channels[it.data(Qt.UserRole)]

    def fill_progs(self):
        m = self.main
        self.progs.clear()
        self.desc.setText("")
        it = self.chans.currentItem()
        if it is None:
            self.chan_lbl.setText("Geen zenders met gids in deze groep" if not self.chans.count() else "Kies links een zender")
            self._update_info()
            return
        idx = it.data(Qt.UserRole)
        c = m.channels[idx]
        self.chan_lbl.setText(c.name)
        day = self.day.currentData()
        now = time.time()
        lo, hi = (now, now + 8 * 86400) if day is None else (day, day + 86400)
        starts, stops, progs = clean_overlaps(self._programmes(c))
        bold = QFont(self.progs.font())
        bold.setBold(True)
        last_day = None
        n = 0
        for k, pr in enumerate(progs):
            if stops[k] <= max(lo, now) or starts[k] >= hi:
                continue
            st = pr[0].astimezone()
            when = f"{st:%H:%M}–{pr[1].astimezone():%H:%M}"
            if day is None:
                d = st.date()
                if d != last_day:                 # tussenkop per dag
                    last_day = d
                    h = QTreeWidgetItem(["", f"{dag(st, False).capitalize()} {st:%d-%m}", ""])
                    h.setFlags(Qt.ItemIsEnabled)
                    h.setFont(1, bold)
                    h.setForeground(1, QBrush(QColor(T.ACCENT)))
                    self.progs.addTopLevelItem(h)
            row = QTreeWidgetItem(["", when, pr[2] or "(geen titel)"])
            row.setData(0, Qt.UserRole, (idx, pr, starts[k], stops[k]))
            if starts[k] <= now:
                row.setText(1, when + "  (nu)")
            self._paint(row)
            self.progs.addTopLevelItem(row)
            n += 1
        if n == 0:
            empty = QTreeWidgetItem(["", "", "Geen programma's in de gids voor deze dag" if day is not None
                                     else "Geen programma's in de gids"])
            empty.setFlags(Qt.ItemIsEnabled)
            self.progs.addTopLevelItem(empty)
        self._update_info()

    def _rec_of(self, row):
        data = row.data(0, Qt.UserRole)
        if not data:
            return None
        idx, pr, a, b = data
        return self.main.rec_for_programme(self.main.channels[idx].url, a, b)

    def _paint(self, row):
        rec = self._rec_of(row)
        if rec is None:
            row.setText(0, "○")
            row.setForeground(0, QBrush(QColor(T.MUTED)))
            row.setToolTip(0, "Klik om op te nemen")
            for col in (1, 2):
                row.setForeground(col, QBrush(QColor(T.TEXT)))
        else:
            row.setText(0, ("●  bezig" if rec["status"] == "bezig" else "●  gepland")
                        + ("  ⟳" if rec.get("rule_eps") else ""))
            row.setForeground(0, QBrush(REC))
            row.setToolTip(0, "Klik om de opname te annuleren" + ("\n(hoort bij één doorlopende opname: "
                                                                     + rec["title"] + ")" if " + " in rec["title"] else ""))
            for col in (1, 2):
                row.setForeground(col, QBrush(QColor("#ffd0d0")))

    def _update_info(self):
        n = sum(1 for r in self.main.recs if r["status"] == "gepland")
        self.info.setText(f"{n} opname(s) gepland")

    # ------------------------------------------------------------------ acties
    def _selected(self):
        items = [i for i in self.progs.selectedItems() if i.data(0, Qt.UserRole)]
        if len(items) == 1:
            idx, pr, a, b = items[0].data(0, Qt.UserRole)
            st = pr[0].astimezone()
            self.desc.setText(f"<b>{pr[2]}</b> &nbsp; <span style='color:{T.MUTED}'>"
                              f"{dag(st, False)} {st:%d-%m %H:%M}–{pr[1].astimezone():%H:%M}</span><br>"
                              + (pr[3] or "<i>Geen omschrijving</i>")[:700])
        else:
            self.desc.setText(f"{len(items)} programma's gekozen" if items else "")

    def _clicked(self, item, col):
        if col == 0 and item.data(0, Qt.UserRole):
            self._toggle([item])

    def _toggle(self, items):
        for it in items:
            if it.data(0, Qt.UserRole):
                self._set([it], self._rec_of(it) is None)

    def _set(self, items, on):
        m = self.main
        for it in items:
            data = it.data(0, Qt.UserRole)
            if not data:
                continue
            idx, pr, a, b = data
            rec = self._rec_of(it)
            if on and rec is None and b > time.time():
                m.plan_programme(idx, pr)
            elif not on and rec is not None:
                m.cancel_recording(rec)
        for i in range(self.progs.topLevelItemCount()):
            r = self.progs.topLevelItem(i)
            if r.data(0, Qt.UserRole):
                self._paint(r)
        self._update_info()
        if getattr(m, "guide", None) is not None and m.guide.isVisible():
            m.guide.view.viewport().update()

    def _series(self):
        from PySide6.QtWidgets import QMenu
        items = [i for i in self.progs.selectedItems() if i.data(0, Qt.UserRole)]
        if not items:
            self.desc.setText("Kies eerst een programma in de lijst.")
            return
        idx, pr, a, b = items[0].data(0, Qt.UserRole)
        m = self.main
        c = m.channels[idx]
        menu = QMenu(self)
        rule = m.series_rule_for(c.url, pr[2])
        if rule:
            menu.addAction(T.micon("close"), f"Serie-opname '{pr[2]}' stoppen",
                           lambda: (m.remove_series_rule(rule), self.fill_progs()))
        else:
            menu.addAction(f"Elke aflevering rond {pr[0].astimezone():%H:%M} (geen nachtelijke herhalingen)",
                           lambda: (m.add_series_rule(idx, pr, True), self.fill_progs()))
            menu.addAction("Elke aflevering, op elk tijdstip",
                           lambda: (m.add_series_rule(idx, pr, False), self.fill_progs()))
        menu.exec(self.series_btn.mapToGlobal(self.series_btn.rect().bottomLeft()))

    def _bell(self):
        m = self.main
        for it in self.progs.selectedItems():
            data = it.data(0, Qt.UserRole)
            if data and data[2] > time.time():
                m.toggle_reminder(data[0], data[1])
