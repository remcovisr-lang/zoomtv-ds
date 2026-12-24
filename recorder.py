"""ZoomTV - opnemen en plannen.

Twee manieren van opnemen:
 * "speler": mpv schrijft de stream die je kijkt weg (stream-record). Geen extra verbinding.
 * "los":    eigen HTTP-verbinding op de achtergrond (MPEG-TS of HLS/m3u8).
"""
import datetime as dt
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

import ui_theme as T
from PySide6.QtCore import Qt, QTimer, QDateTime, QUrl, QSize, QFile
from PySide6.QtGui import QDesktopServices, QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QPushButton,
                               QHeaderView, QAbstractItemView, QFormLayout, QComboBox, QLineEdit, QDateTimeEdit,
                               QDialogButtonBox, QMessageBox, QLabel, QListWidget, QListWidgetItem, QWidget,
                               QStyledItemDelegate, QStyle)

STATUS_COLORS = {"gepland": "#7fb0ff", "bezig": "#ff5a5a", "klaar": "#7fd08a", "gestopt": "#d0b37f",
                 "mislukt": "#ff8a8a", "gemist": "#999999"}


def _dag(d):
    return f"{['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo'][d.weekday()]} {d:%d-%m %H:%M}"


def safe_name(s, n=70):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", s or "").strip(" ._")
    return s[:n] or "Opname"


def unique_path(path):
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(path):
        path = f"{base} ({i}){ext}"
        i += 1
    return path


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0


class HttpRecorder(threading.Thread):
    """Neemt een live-stream op via een eigen verbinding, met automatisch herverbinden."""

    def __init__(self, url, path, stop_ts, user_agent, referrer=""):
        super().__init__(daemon=True)
        self.url, self.path, self.stop_ts = url, path, stop_ts
        self.ua, self.ref = user_agent, referrer
        self.stop_event = threading.Event()
        self.bytes, self.error, self.reconnects = 0, "", 0

    def stop(self):
        self.stop_event.set()

    def _alive(self):
        return not self.stop_event.is_set() and time.time() < self.stop_ts

    def _open(self, url, timeout=20):
        h = {"User-Agent": self.ua}
        if self.ref:
            h["Referer"] = self.ref
        return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)

    def run(self):
        fails = 0
        with open(self.path, "ab") as f:
            while self._alive():
                try:
                    r = self._open(self.url)
                    ctype = (r.headers.get("Content-Type") or "").lower()
                    first = r.read(7)
                    if (first.startswith(b"#EXTM3U") or "mpegurl" in ctype
                            or self.url.split("?")[0].lower().endswith(".m3u8")):
                        body = first + r.read()
                        base = r.geturl()
                        r.close()
                        self._hls(f, base, body.decode("utf-8", "replace"))
                    else:
                        f.write(first)
                        self.bytes += len(first)
                        while self._alive():
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            self.bytes += len(chunk)
                        r.close()
                    fails = 0
                    self.error = ""
                except Exception as e:
                    fails += 1
                    self.error = str(e)
                if self._alive():
                    self.reconnects += 1
                    self.stop_event.wait(min(10, 1 + fails))

    def _hls(self, f, base, text):
        if "#EXT-X-STREAM-INF" in text:  # master-playlist: kies de hoogste kwaliteit
            lines = [l.strip() for l in text.splitlines()]
            best, best_bw = None, -1
            for i, l in enumerate(lines):
                if l.startswith("#EXT-X-STREAM-INF"):
                    m = re.search(r"BANDWIDTH=(\d+)", l)
                    bw = int(m.group(1)) if m else 0
                    nxt = next((x for x in lines[i + 1:] if x and not x.startswith("#")), None)
                    if nxt and bw > best_bw:
                        best, best_bw = urllib.parse.urljoin(base, nxt), bw
            if not best:
                raise RuntimeError("HLS: geen variant gevonden")
            base, text = best, None
        seen = set()
        while self._alive():
            if text is None:
                r = self._open(base)
                base = r.geturl()
                text = r.read().decode("utf-8", "replace")
                r.close()
            if "#EXT-X-KEY" in text and "METHOD=NONE" not in text:
                raise RuntimeError("HLS-stream is versleuteld; opnemen kan alleen via de speler")
            target, seq, has_seq, segs = 6.0, 0, False, []
            for l in text.splitlines():
                l = l.strip()
                if l.startswith("#EXT-X-TARGETDURATION:"):
                    target = float(l.split(":", 1)[1] or 6)
                elif l.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                    seq, has_seq = int(l.split(":", 1)[1] or 0), True
                elif l and not l.startswith("#"):
                    segs.append(urllib.parse.urljoin(base, l))
            for k, u in enumerate(segs):
                if not self._alive():
                    return
                key = seq + k if has_seq else u
                if key in seen:
                    continue
                seen.add(key)
                r = self._open(u, timeout=30)
                data = r.read()
                r.close()
                f.write(data)
                self.bytes += len(data)
            if "#EXT-X-ENDLIST" in text:   # geen live-stream maar een afgesloten lijst: klaar
                self.stop_event.set()
                return
            text = None
            self.stop_event.wait(max(1.0, target / 2))


class ScheduleDialog(QDialog):
    """Handmatig een opname plannen."""

    def __init__(self, main, channel_index=None, start=None, stop=None, title=""):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Opname plannen")
        self.setMinimumWidth(520)
        f = QFormLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoek zender…")
        self.search.textChanged.connect(self._fill)
        self.channel = QComboBox()
        f.addRow("Zender zoeken:", self.search)
        f.addRow("Zender:", self.channel)
        self.title = QLineEdit(title)
        self.title.setPlaceholderText("bijv. Formule 1 GP Abu Dhabi")
        f.addRow("Titel:", self.title)
        now = QDateTime.currentDateTime()
        self.start = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int(start)) if start else now.addSecs(60))
        self.stop = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int(stop)) if stop else now.addSecs(3660))
        for e in (self.start, self.stop):
            e.setDisplayFormat("ddd dd-MM-yyyy  HH:mm")
            e.setCalendarPopup(True)
        f.addRow("Start:", self.start)
        f.addRow("Einde:", self.stop)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Plannen")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self._preselect = channel_index if channel_index is not None else main.current
        self._fill()

    def _fill(self):
        m = self.main
        q = self.search.text().strip().lower()
        self.channel.clear()
        picks = []
        if not q:
            if self._preselect is not None:
                picks.append(self._preselect)
            favs = set(m.s["favorites"])
            picks += [i for i, c in enumerate(m.channels) if c.url in favs and i != self._preselect]
        else:
            picks = [i for i, c in enumerate(m.channels) if q in c.name.lower()][:150]
        for i in picks:
            c = m.channels[i]
            self.channel.addItem(f"{c.number}  {c.name}", i)

    def _ok(self):
        if self.channel.currentData() is None:
            QMessageBox.warning(self, "Opname", "Kies een zender.")
            return
        if self.stop.dateTime() <= self.start.dateTime():
            QMessageBox.warning(self, "Opname", "Het einde moet na de start liggen.")
            return
        self.accept()

    def values(self):
        return (self.channel.currentData(), self.start.dateTime().toSecsSinceEpoch(),
                self.stop.dateTime().toSecsSinceEpoch(), self.title.text().strip())


CARD_W, CARD_H = 320, 118


class RecCardDelegate(QStyledItemDelegate):
    """Opname als kaartje: statuslabel, zenderlogo, titel, zender, dag en tijd, en bestand/voortgang/fout."""
    LABELS = {"gepland": "Gepland", "bezig": "● Neemt op", "klaar": "Opgenomen", "gestopt": "Gestopt",
              "mislukt": "Mislukt", "gemist": "Gemist"}

    def __init__(self, main, parent):
        super().__init__(parent)
        self.main = main

    def sizeHint(self, opt, index):
        return QSize(CARD_W, CARD_H)

    def paint(self, p, opt, index):
        from PySide6.QtGui import QPainter, QPainterPath, QFont, QFontMetrics, QPen
        from PySide6.QtCore import QRectF, QRect
        d = index.data(Qt.UserRole + 1) or {}
        r = QRectF(opt.rect).adjusted(6, 6, -6, -6)
        sel = bool(opt.state & QStyle.State_Selected)
        hov = bool(opt.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, QColor(255, 255, 255, 40 if sel else (30 if hov else 14)))
        if sel or hov:
            p.setPen(QPen(QColor(T.ACCENT) if sel else QColor(255, 255, 255, 170), 1.5))
            p.drawPath(path)
        st = d.get("status", "")
        col = QColor(STATUS_COLORS.get(st, "#ddd"))
        f = QFont(self.main.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        lab = self.LABELS.get(st, st.capitalize())
        lw = QFontMetrics(f).horizontalAdvance(lab) + 16
        pill = QRectF(r.right() - lw - 10, r.top() + 10, lw, 20)
        pp = QPainterPath()
        pp.addRoundedRect(pill, 10, 10)
        bg = QColor(col)
        bg.setAlpha(45)
        p.fillPath(pp, bg)
        p.setPen(col)
        p.drawText(pill, Qt.AlignCenter, lab)
        # logo van de zender
        x = r.left() + 12
        m = self.main
        i = m.channel_by_url(d.get("channel_url", "")) if hasattr(m, "channel_by_url") else None
        logo_r = QRect(int(x), int(r.top() + 12), 54, 30)
        c = m.channels[i] if i is not None else None
        ic = (m.logos.icons.get(c.logo) or m.logos.icon(c.logo)) if c is not None and c.logo and m.s.get("show_logos") else None
        if ic is not None:
            ic.paint(p, logo_r, Qt.AlignLeft | Qt.AlignVCenter)
        else:
            lp = QPainterPath()
            lp.addRoundedRect(QRectF(logo_r), 6, 6)
            p.fillPath(lp, QColor(255, 255, 255, 20))
        tw = int(r.width() - 24)
        f2 = QFont(self.main.font())
        f2.setPointSizeF(11)
        f2.setBold(True)
        p.setFont(f2)
        p.setPen(QColor("white"))
        p.drawText(QRectF(x, r.top() + 48, tw, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f2).elidedText(d.get("title") or "(zonder titel)", Qt.ElideRight, tw))
        f3 = QFont(self.main.font())
        f3.setPointSizeF(9)
        p.setFont(f3)
        p.setPen(QColor(T.SUBTLE))
        try:
            when = (f"{_dag(dt.datetime.fromtimestamp(d['start']))}–"
                    f"{dt.datetime.fromtimestamp(d['stop']):%H:%M}")
        except Exception:
            when = ""
        p.drawText(QRectF(x, r.top() + 70, tw, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f3).elidedText(f"{d.get('channel_name', '')}  ·  {when}", Qt.ElideRight, tw))
        info = d.get("info") or ""
        if info:
            p.setPen(QColor("#ff8a8a") if info.startswith("⚠") else QColor(T.MUTED))
            p.drawText(QRectF(x, r.top() + 88, tw, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(f3).elidedText(info, Qt.ElideMiddle, tw))
        p.restore()


class RecordingsDialog(QDialog):
    COLS = ["Status", "Zender", "Titel", "Start", "Einde", "Bestand / info"]

    def __init__(self, main, embedded=False):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Opnames en planning — ZoomTV")
        if embedded:   # als pagina in het hoofdvenster
            self.setWindowFlags(Qt.Widget)
        else:
            self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
            T.fit_to_screen(self, 1100, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        t = QLabel("OPNAMES EN PLANNING")
        t.setObjectName("ColTitle")
        v.addWidget(t)
        # opnames als kaartjes (zoals op het startscherm); Ctrl/Shift+klik = meerdere kiezen
        from PySide6.QtWidgets import QListView
        self.table = QListWidget()
        self.table.setViewMode(QListView.IconMode)
        self.table.setFlow(QListView.LeftToRight)
        self.table.setWrapping(True)
        self.table.setResizeMode(QListView.Adjust)
        self.table.setMovement(QListView.Static)
        self.table.setUniformItemSizes(True)
        self.table.setGridSize(QSize(CARD_W + 12, CARD_H + 12))
        self.table.setSpacing(0)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setMouseTracking(True)
        self.table.setItemDelegate(RecCardDelegate(main, self.table))
        self.table.setStyleSheet("QListWidget { background:transparent; border:none; }")
        self.table.itemDoubleClicked.connect(lambda _it: self.play_selected())
        v.addWidget(self.table, 1)
        # Lege lijst: uitleg met twee knoppen midden in de tabel in plaats van een groot leeg vlak
        self.empty = QWidget(self.table.viewport())
        ev = QVBoxLayout(self.empty)
        ev.addStretch(1)
        ico = QLabel()
        ico.setPixmap(T.ui_qicon("rec", 44, T.MUTED).pixmap(48, 48))
        ico.setAlignment(Qt.AlignCenter)
        ev.addWidget(ico)
        et = QLabel("Nog geen opnames")
        et.setAlignment(Qt.AlignCenter)
        et.setStyleSheet("font-size:16pt; font-weight:bold; color:white; background:transparent;")
        ev.addWidget(et)
        ex = QLabel("Rechtsklik op een programma in de TV-gids om het op te nemen (ook elke aflevering),\n"
                    "of druk tijdens het kijken op O om direct op te nemen wat je ziet.")
        ex.setAlignment(Qt.AlignCenter)
        ex.setObjectName("Muted")
        ex.setStyleSheet("font-size:11pt; background:transparent;")
        ev.addWidget(ex)
        eb = QHBoxLayout()
        eb.addStretch(1)
        for text, icon, fn in (("Naar de TV-gids", "guide", main.open_guide),
                               ("Opnames plannen (7 dagen)…", "rec", getattr(main, "open_planner", self.new)),
                               ("Opname met eigen tijden…", "clock", self.new)):
            b = QPushButton("  " + text)
            b.setIcon(T.micon(icon, 16))
            b.clicked.connect(fn)
            eb.addWidget(b)
        eb.addStretch(1)
        ev.addSpacing(8)
        ev.addLayout(eb)
        ev.addStretch(2)
        self.empty.setStyleSheet("background:transparent;")
        self.table.viewport().installEventFilter(self)
        bar = QHBoxLayout()
        # tekst alleen waar het icoon niet genoeg zegt; anders alleen het icoon met uitleg in de tooltip
        for text, icon, fn, tip in (("Nieuwe opname plannen…", "plus", self.new, ""),
                                    ("Stoppen / annuleren", "stop", self.cancel, ""),
                                    ("", "play", self.play_selected, "Opname afspelen (of dubbelklik)"),
                                    ("", "trash", self.remove, "Verwijderen (je kiest: alleen uit de lijst, of ook het bestand)"),
                                    ("", "folder", self.open_dir, "Opnamemap openen")):
            b = QPushButton(text)
            b.setIcon(T.micon(icon, 16))
            if tip:
                b.setToolTip(tip)
                b.setIconSize(QSize(18, 18))
                b.setStyleSheet("QPushButton { padding:6px 10px; }")
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        self.note = QLabel("")
        self.note.setStyleSheet("color:#999;")
        bar.addWidget(self.note)
        v.addLayout(bar)
        # ---- serie-opnames (elke aflevering van een programma)
        st = QLabel("SERIE-OPNAMES  ·  elke aflevering wordt vanzelf ingepland zodra hij in de gids staat")
        st.setObjectName("ColTitle")
        v.addWidget(st)
        sr = QHBoxLayout()
        self.rules = QListWidget()
        self.rules.setFixedHeight(120)
        self._rules_box = sr
        self.rules.setStyleSheet("QListWidget::item { padding:5px 4px; }")
        sr.addWidget(self.rules, 1)
        rb = QVBoxLayout()
        stop_rule = QPushButton("Serie-opname stoppen")
        stop_rule.setIcon(T.micon("close", 16))
        stop_rule.setToolTip("Stopt deze serie-opname en haalt de nog geplande afleveringen weg")
        stop_rule.clicked.connect(self.remove_rule)
        rb.addWidget(stop_rule)
        hint = QLabel("Nieuwe serie-opname: rechtsklik op een programma\nin de TV-gids → Elke aflevering opnemen")
        hint.setStyleSheet("color:#999;")
        rb.addWidget(hint)
        rb.addStretch(1)
        sr.addLayout(rb)
        v.addLayout(sr)
        self._rules_sig = None
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def selected(self):
        it = self.table.currentItem()
        if it is None or not it.isSelected():
            its = self.table.selectedItems()
            it = its[0] if its else None
        if it is None:
            return None
        rid = it.data(Qt.UserRole)
        return next((x for x in self.main.recs if x["id"] == rid), None)

    def refresh(self):
        # geplande en lopende opnames eerst (op begintijd), daarna de gemaakte (nieuwste eerst)
        recs = sorted(self.main.recs, key=lambda x: (x["status"] not in ("bezig", "gepland"),
                                                     x["start"] if x["status"] in ("bezig", "gepland") else -x["start"]))
        ids = [r["id"] for r in recs]
        if ids != [self.table.item(i).data(Qt.UserRole) for i in range(self.table.count())]:
            sel = {i.data(Qt.UserRole) for i in self.table.selectedItems()}
            self.table.clear()
            for rec in recs:
                it = QListWidgetItem(rec.get("title") or "")
                it.setData(Qt.UserRole, rec["id"])
                it.setSizeHint(QSize(CARD_W, CARD_H))
                self.table.addItem(it)
                if rec["id"] in sel:
                    it.setSelected(True)
        for i, rec in enumerate(recs):           # voortgang/status bijwerken zonder de lijst opnieuw te bouwen
            info = os.path.basename(rec.get("file", "")) if rec.get("file") else ""
            live = self.main.rec_progress(rec)
            if live:
                info = f"{live}"
            if rec.get("error"):
                info = f"⚠ {rec['error']}"
            self.table.item(i).setData(Qt.UserRole + 1, dict(rec, info=info))
            self.table.item(i).setToolTip(f"{rec.get('title') or ''}\n{rec['channel_name']}  ·  "
                                          f"{_dag(dt.datetime.fromtimestamp(rec['start']))}"
                                          + (f"\n{info}" if info else ""))
        self.table.viewport().update()
        rules = self.main.s.get("series_rules", [])
        sig = [(r["id"], len(r.get("skip", []))) for r in rules] + [sum(1 for x in self.main.recs if x.get("rule_eps"))]
        if sig != self._rules_sig:
            self._rules_sig = sig
            self.rules.clear()
            for rule in rules:
                n = sum(1 for x in self.main.recs if x["status"] == "gepland"
                        and any(rid == rule["id"] for rid, _s in x.get("rule_eps", [])))
                when = ("rond %02d:%02d" % divmod(rule["minute"], 60)) if rule.get("minute") is not None else "elk tijdstip"
                li = QListWidgetItem(f"⟳  {rule['title']}   ·  {rule['channel_name']}  ·  {when}  ·  {n} gepland")
                li.setData(Qt.UserRole, rule["id"])
                self.rules.addItem(li)
            if not rules:
                self.rules.addItem("Nog geen serie-opnames.")
            # zonder serie-opnames: lijst klein (één regel) in plaats van een groot leeg vak
            self.rules.setFixedHeight(120 if rules else 40)
        self.empty.setVisible(self.table.count() == 0)
        self.empty.resize(self.table.viewport().size())
        n_plan = sum(1 for x in self.main.recs if x["status"] == "gepland")
        n_live = sum(1 for x in self.main.recs if x["status"] == "bezig")
        self.note.setText(f"{n_live} bezig · {n_plan} gepland · ZoomTV moet open blijven voor geplande opnames")

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if obj is self.table.viewport() and e.type() == QEvent.Resize and hasattr(self, "empty"):
            self.empty.resize(obj.size())
        return super().eventFilter(obj, e)

    def remove_rule(self):
        it = self.rules.currentItem()
        rid = it.data(Qt.UserRole) if it else None
        rule = next((r for r in self.main.s.get("series_rules", []) if r["id"] == rid), None)
        if rule is None:
            return
        if QMessageBox.question(self, "Serie-opname stoppen",
                                f"Serie-opname '{rule['title']}' ({rule['channel_name']}) stoppen?\n"
                                "Nog geplande afleveringen worden weggehaald; al opgenomen afleveringen blijven staan."
                                ) != QMessageBox.Yes:
            return
        self.main.remove_series_rule(rule)
        self._rules_sig = None
        self.refresh()

    def new(self):
        self.main.schedule_dialog()
        self.refresh()

    def cancel(self):
        rec = self.selected()
        if rec:
            self.main.cancel_recording(rec)
            self.refresh()

    def selected_all(self):
        ids = {i.data(Qt.UserRole) for i in self.table.selectedItems()}
        recs = [x for x in self.main.recs if x["id"] in ids]
        if not recs and self.selected():
            recs = [self.selected()]
        return recs

    def remove(self):
        recs = self.selected_all()
        if not recs:
            return
        if any(r["status"] == "bezig" for r in recs):
            QMessageBox.information(self, "Opname", "Stop de lopende opname eerst.")
            return
        files = []
        for r in recs:
            for f in r.get("parts") or ([r["file"]] if r.get("file") else []):
                if f and os.path.exists(f) and f not in files:
                    files.append(f)
        what = f"{len(recs)} opnames" if len(recs) > 1 else f"'{recs[0].get('title') or recs[0]['channel_name']}'"
        only = None
        if files:
            mb = QMessageBox(self)
            mb.setWindowTitle("Opname verwijderen")
            mb.setIcon(QMessageBox.Question)
            size = sum(os.path.getsize(f) for f in files)
            mb.setText(f"{what} uit de lijst halen.\n\nOok het opgenomen bestand verwijderen? "
                       f"({len(files)} bestand{'en' if len(files) != 1 else ''}, {fmt_size(size)})\n"
                       "Het gaat naar de Prullenbak, dus je kunt het nog terughalen.")
            both = mb.addButton("Lijst en bestand", QMessageBox.DestructiveRole)
            only = mb.addButton("Alleen uit de lijst", QMessageBox.AcceptRole)
            mb.addButton("Annuleren", QMessageBox.RejectRole)
            mb.setDefaultButton(only)
            mb.exec()
            clicked = mb.clickedButton()
            if clicked not in (both, only):
                return
            if clicked is both:
                failed = []
                for f in files:
                    try:
                        if not QFile.moveToTrash(f):
                            os.remove(f)              # geen prullenbak beschikbaar: echt verwijderen
                    except OSError:
                        failed.append(os.path.basename(f))
                if failed:
                    QMessageBox.warning(self, "Opname verwijderen",
                                        "Deze bestanden konden niet verwijderd worden (in gebruik?):\n" + "\n".join(failed))
        for r in recs:
            if r in self.main.recs:
                self.main.recs.remove(r)
        self.main.save_recs()
        self.refresh()

    def play_selected(self, *_):
        rec = self.selected()
        if rec and rec.get("file") and os.path.exists(rec["file"]):
            self.main.play_file(rec["file"], f"Opname: {rec['channel_name']} – {rec.get('title') or ''}")

    def open_dir(self):
        d = self.main.rec_dir()
        os.makedirs(d, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))


def new_rec(channel, start, stop, title):
    return {"id": uuid.uuid4().hex[:12], "channel_url": channel.url, "channel_name": channel.name,
            "title": title or "", "start": float(start), "stop": float(stop), "status": "gepland",
            "file": "", "error": ""}
