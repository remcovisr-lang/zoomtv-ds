"""ZoomTV - Overal zoeken (Ctrl+F): zenders, programma's uit de TV-gids, films en series in één venster.

Typ een paar letters en je ziet meteen alles wat erbij past, netjes per soort. Enter of klikken = kijken /
openen, rechtsklik = meer keuzes. De TV-gids wordt één keer (op de achtergrond) op titel geordend, zodat
zoeken ook met honderdduizenden uitzendingen vlot blijft."""
import threading
import time
import unicodedata
from functools import lru_cache

from PySide6.QtCore import Qt, QTimer, QSize, QRect, QRectF, QEvent, QObject, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QLabel,
                               QPushButton, QButtonGroup, QMenu, QStyledItemDelegate, QStyle, QAbstractItemView)

import icons
import ui_theme as T

DAGEN = ["ma", "di", "wo", "do", "vr", "za", "zo"]

# rollen (gegevens per regel)
R_DATA = Qt.UserRole
R_TITLE, R_SUB, R_BADGE, R_BKIND, R_PCT = (int(Qt.UserRole) + n for n in range(1, 6))


def norm(s):
    """Kleine letters, zonder accenten: 'cafe' vindt ook 'Café'."""
    if not s:
        return ""
    if s.isascii():
        return s.lower()
    return _norm_slow(s)


@lru_cache(maxsize=200000)
def _norm_slow(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()


def when(d):
    d = d.astimezone()
    return f"{DAGEN[d.weekday()]} {d:%H:%M}"


def rank_of(name, q):
    """0 = begint ermee, 1 = een woord begint ermee, 2 = ergens middenin, None = geen treffer."""
    k = name.find(q)
    if k < 0:
        return None
    if k == 0:
        return 0
    return 1 if not name[k - 1].isalnum() else 2


class EpgIndex:
    """Alle programmatitels uit de gids, één keer opgezocht: titel -> [(zender, programma), ...]."""

    def __init__(self, key):
        self.key = key
        self.items = []

    def build(self, chans, epg):
        idx = {}
        for i, c in enumerate(chans):
            for p in epg._programmes(c):
                t = p[2]
                if not t:
                    continue
                k = norm(t)
                lst = idx.get(k)
                if lst is None:
                    idx[k] = [(i, p)]
                else:
                    lst.append((i, p))
            if not i % 250:
                time.sleep(0)        # de rest van ZoomTV (beeld, knoppen) laten doorlopen
        self.items = list(idx.items())
        return self


class _Bridge(QObject):
    index_ready = Signal(object)


class ResultDelegate(QStyledItemDelegate):
    """Tekent de resultaten als nette kaartjes: plaatje, titel, onderregel en rechts een label."""

    def __init__(self, dlg):
        super().__init__(dlg)
        self.dlg = dlg
        self.f_title = QFont()
        self.f_title.setPointSizeF(11.5)
        self.f_title.setBold(True)
        self.f_sub = QFont()
        self.f_sub.setPointSizeF(9.5)
        self.f_head = QFont()
        self.f_head.setPointSizeF(8.5)
        self.f_head.setBold(True)
        self.f_head.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        self.f_badge = QFont()
        self.f_badge.setPointSizeF(8.5)
        self.f_badge.setBold(True)

    def sizeHint(self, opt, index):
        data = index.data(R_DATA)
        kind = data[0] if data else index.data(R_BKIND) or "head"
        h = {"head": 36, "msg": 64, "movie": 74, "series": 74, "more": 40, "recent": 44}.get(kind, 58)
        return QSize(200, h)               # breedte: de lijst rekt elke regel zelf op tot de volle breedte

    def paint(self, p, opt, index):
        data = index.data(R_DATA)
        kind = data[0] if data else index.data(R_BKIND) or "head"
        r = opt.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if kind == "head":
            p.setFont(self.f_head)
            p.setPen(QColor(T.MUTED))
            p.drawText(r.adjusted(14, 10, -10, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(R_TITLE) or "")
            p.restore()
            return
        if kind == "msg":
            p.setFont(self.f_sub)
            p.setPen(QColor(T.MUTED))
            p.drawText(r.adjusted(14, 0, -14, 0), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap,
                       index.data(R_TITLE) or "")
            p.restore()
            return
        sel = bool(opt.state & QStyle.State_Selected)
        hov = bool(opt.state & QStyle.State_MouseOver)
        card = QRectF(r.adjusted(3, 2, -3, -2))
        if sel or hov:
            path = QPainterPath()
            path.addRoundedRect(card, 12, 12)
            p.fillPath(path, QColor(T.SEL_BG) if sel else QColor(255, 255, 255, 24))
        c_title = QColor(T.SEL_TEXT if sel else "#ffffff")
        c_sub = QColor(T.SEL_SUB if sel else T.MUTED)
        x = r.left() + 14

        if kind in ("more", "recent"):
            name = "clock" if kind == "recent" else "search"
            col = (T.SEL_TEXT if sel else (T.MUTED if kind == "recent" else T.ACCENT))
            p.drawPixmap(QRect(x, r.top() + (r.height() - 18) // 2, 18, 18), icons.cached_pixmap(name, col, 18))
            p.setFont(self.f_sub if kind == "recent" else self.f_title)
            p.setPen(c_title if kind == "recent" or sel else QColor(T.ACCENT))
            p.drawText(QRect(x + 30, r.top(), r.width() - 60, r.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       index.data(R_TITLE) or "")
            p.restore()
            return

        # plaatje: zenderlogo of filmposter
        if kind in ("movie", "series"):
            box = QRect(x, r.top() + 6, 44, r.height() - 12)
        else:
            box = QRect(x, r.top() + (r.height() - 34) // 2, 60, 34)
        self._paint_image(p, box, data, sel)
        tx = box.right() + 16

        # rechts: label (NU / opname / herinnering / terugkijken / waardering)
        badge, bkind = index.data(R_BADGE) or "", index.data(R_BKIND) or ""
        right = r.right() - 14
        if badge or bkind:
            right = self._paint_badge(p, r, right, badge, bkind, index.data(R_PCT), sel)

        w = max(40, right - tx - 12)
        fm = QFontMetrics(self.f_title)
        p.setFont(self.f_title)
        p.setPen(c_title)
        title = fm.elidedText(index.data(R_TITLE) or "", Qt.ElideRight, w)
        sub = index.data(R_SUB) or ""
        if sub:
            p.drawText(QRect(tx, r.top() + 8, w, r.height() // 2 - 6), Qt.AlignLeft | Qt.AlignBottom, title)
            p.setFont(self.f_sub)
            p.setPen(c_sub)
            p.drawText(QRect(tx, r.top() + r.height() // 2 + 2, w, r.height() // 2 - 8), Qt.AlignLeft | Qt.AlignTop,
                       QFontMetrics(self.f_sub).elidedText(sub, Qt.ElideRight, w))
        else:
            p.drawText(QRect(tx, r.top(), w, r.height()), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.restore()

    def _paint_image(self, p, box, data, sel):
        ic = self.dlg.image_for(data)
        if ic is not None and not ic.isNull():
            if data[0] in ("movie", "series"):
                pm = ic.pixmap(QSize(150, 225))
                path = QPainterPath()
                path.addRoundedRect(QRectF(box), 6, 6)
                p.setClipPath(path)
                p.drawPixmap(box, pm)
                p.setClipping(False)
            else:
                ic.paint(p, box, Qt.AlignCenter)
            return
        # nog geen plaatje: rustig vlakje met een pictogram
        path = QPainterPath()
        path.addRoundedRect(QRectF(box), 6, 6)
        p.fillPath(path, QColor(0, 0, 0, 30) if sel else QColor(255, 255, 255, 18))
        name = {"movie": "film", "series": "series"}.get(data[0], "tv")
        s = 18
        p.drawPixmap(QRect(box.center().x() - s // 2, box.center().y() - s // 2, s, s),
                     icons.cached_pixmap(name, T.SEL_SUB if sel else T.MUTED, s))

    def _paint_badge(self, p, r, right, text, kind, pct, sel):
        """Tekent het label rechts en geeft terug waar de tekst links ervan moet stoppen."""
        cy = r.center().y()
        fm = QFontMetrics(self.f_badge)
        p.setFont(self.f_badge)
        if kind == "live":                      # NU-pil met voortgang eronder
            tw = fm.horizontalAdvance(text) + 18
            pill = QRectF(right - max(tw, 64), cy - 15, max(tw, 64), 20)
            path = QPainterPath()
            path.addRoundedRect(pill, 10, 10)
            p.fillPath(path, QColor(T.RED))
            p.setPen(QColor("white"))
            p.drawText(pill, Qt.AlignCenter, text)
            if pct is not None:
                bar = QRectF(pill.left(), cy + 10, pill.width(), 4)
                p.fillRect(bar, QColor(0, 0, 0, 40) if sel else QColor(255, 255, 255, 50))
                p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * max(0.0, min(1.0, pct)), 4),
                           QColor(T.SEL_TEXT) if sel else QColor("white"))
            return int(pill.left())
        icon_name = {"bell": "bell", "rec": "rec", "catchup": "restart", "fav": "starfill", "resume": "play",
                     "rating": "star"}.get(kind)
        col = {"bell": T.ACCENT, "rec": "#ff6b75", "fav": T.ACCENT, "resume": T.ACCENT}.get(kind, T.MUTED)
        if sel:
            col = T.SEL_TEXT
        x = right
        if text:
            tw = fm.horizontalAdvance(text)
            p.setPen(QColor(col))
            p.drawText(QRect(x - tw, r.top(), tw, r.height()), Qt.AlignVCenter | Qt.AlignRight, text)
            x -= tw + 6
        if icon_name:
            s = 16
            p.drawPixmap(QRect(x - s, cy - s // 2, s, s), icons.cached_pixmap(icon_name, col, s))
            x -= s
        return x - 4


class SearchDialog(QDialog):
    """Eén zoekvenster voor alles."""
    SECTIONS = (("chan", "ZENDERS"), ("live", "NU OP TV"), ("later", "STRAKS OP TV"), ("movie", "FILMS"),
                ("series", "SERIES"), ("past", "TERUGKIJKEN"))
    FILTER_OF = {"chan": "chan", "live": "prog", "later": "prog", "past": "prog", "movie": "movie", "series": "series"}
    LIMIT_ALL = {"chan": 6, "live": 5, "later": 5, "movie": 8, "series": 6, "past": 4}
    LIMIT_ONE = 400
    MORE_LABEL = {"chan": "zenders", "live": "uitzendingen", "later": "uitzendingen", "past": "uitzendingen",
                  "movie": "films", "series": "series"}

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Zoeken — ZoomTV")
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        T.fit_to_screen(self, 1060, 780)
        self._index, self._indexing = None, False
        self._found, self._q, self._filter, self._notes, self._favs = {}, "", "all", [], set()
        self.bridge = _Bridge()
        self.bridge.index_ready.connect(self._index_done)

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 18, 24, 14)
        v.setSpacing(10)
        head = QLabel("Zoeken")
        head.setStyleSheet("font-size:18pt; font-weight:bold; color:white;")
        v.addWidget(head)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Zoek een zender, programma, film of serie…   (of typ een zendernummer)")
        self.q.setClearButtonEnabled(True)
        self.q.addAction(icons.icon("search", T.MUTED, 20), QLineEdit.LeadingPosition)
        self.q.setStyleSheet("QLineEdit { font-size:14pt; padding:10px 12px; border-radius:14px; }")
        self.q.textChanged.connect(lambda _t: self.timer.start())
        self.q.installEventFilter(self)
        v.addWidget(self.q)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_group = QButtonGroup(self)
        self.chips = {}
        for key, label in (("all", "Alles"), ("chan", "Zenders"), ("prog", "Programma's"), ("movie", "Films"),
                           ("series", "Series")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setProperty("label", label)
            b.setStyleSheet("QPushButton { padding:6px 16px; border-radius:15px; }")
            b.clicked.connect(lambda _=False, k=key: self.set_filter(k))
            self.chip_group.addButton(b)
            chips.addWidget(b)
            self.chips[key] = b
        self.chips["all"].setChecked(True)
        chips.addStretch(1)
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        chips.addWidget(self.info)
        v.addLayout(chips)

        self.res = QListWidget()
        self.res.setItemDelegate(ResultDelegate(self))
        self.res.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.res.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.res.verticalScrollBar().setSingleStep(28)
        self.res.setMouseTracking(True)
        self.res.setStyleSheet("QListWidget { background:rgba(0,0,0,40); padding:6px; }")
        self.res.itemClicked.connect(self.activate)
        self.res.setContextMenuPolicy(Qt.CustomContextMenu)
        self.res.customContextMenuRequested.connect(self.menu)
        self.res.installEventFilter(self)
        v.addWidget(self.res, 1)
        hint = QLabel("Enter of klik = kijken / openen  ·  ↑ ↓ = kiezen  ·  rechtsklik = meer keuzes "
                      "(herinnering, opnemen, terugkijken)  ·  Esc = sluiten")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(220)
        self.timer.timeout.connect(self.search)
        main.logos.loaded.connect(self._image_loaded)
        main.posters.loaded.connect(self._image_loaded)
        for pg in (main.films, main.series):
            pg.bridge.data.connect(lambda *_a: QTimer.singleShot(0, self._vod_arrived))

    # ------------------------------------------------------------------ openen
    def open(self, text=""):
        m = self.main
        if m.xtream:                       # films/series alvast (op de achtergrond) ophalen
            for pg in (m.films, m.series):
                pg.ensure_loaded()
        self._ensure_index()
        self.show()
        self.raise_()
        self.activateWindow()
        self.q.setFocus()
        if text:
            self.q.setText(text)
        else:
            self.q.selectAll()
        self.search()

    def _image_loaded(self, _url):
        if self.isVisible():
            self.res.viewport().update()

    def _vod_arrived(self):
        if self.isVisible() and len(self._q) >= 2:
            self.search(keep=True)

    # ------------------------------------------------------------------ TV-gids-index
    def _index_key(self):
        m = self.main
        return (id(m.epg), id(m.channels), len(m.channels))

    def _ensure_index(self):
        m = self.main
        if not m.epg or not m.channels:
            return None
        key = self._index_key()
        if self._index is not None and self._index.key == key:
            return self._index
        if not self._indexing:
            self._indexing = True
            chans, epg = m.channels, m.epg

            def work():
                try:
                    idx = EpgIndex(key).build(chans, epg)
                except Exception:
                    idx = None
                self.bridge.index_ready.emit(idx)
            threading.Thread(target=work, daemon=True).start()
        old = self._index                     # zelfde zenders, alleen een nieuwere gids: oude index even gebruiken
        return old if old is not None and old.key[1:] == key[1:] else None

    def _index_done(self, idx):
        self._indexing = False
        if idx is None:
            return
        self._index = idx
        if idx.key != self._index_key():       # intussen nieuwe gids/zenders: opnieuw
            self._ensure_index()
            return
        if self.isVisible() and len(self._q) >= 3:
            self.search(keep=True)

    # ------------------------------------------------------------------ zoeken
    def search(self, keep=False):
        m = self.main
        raw = self.q.text().strip()
        q = norm(raw)
        self._q = q
        found = {k: [] for k, _l in self.SECTIONS}
        notes = []
        if q.isdigit() or len(q) >= 2:
            found["chan"] = self._find_channels(q)
        if len(q) >= 2 and not q.isdigit():
            for kind, page in (("movie", m.films), ("series", m.series)):
                found[kind] = self._find_vod(page, q)
                if page.loading:
                    notes.append("films en series worden geladen…")
        if len(q) >= 3 and not q.isdigit():
            r = self._find_progs(q)
            if r is None:
                notes.append("TV-gids wordt doorzocht…" if self._indexing else
                             ("TV-gids is nog niet geladen" if not m.epg else ""))
            else:
                found["live"], found["later"], found["past"] = r
        self._found = found
        self._notes = [n for n in dict.fromkeys(notes) if n]
        self.render(keep)

    def _find_channels(self, q):
        m = self.main
        hidden = set(m.s.get("hidden_groups", []))
        favs = set(m.s.get("favorites", []))
        out = []
        if q.isdigit():
            for i, c in enumerate(m.channels):
                num = str(c.number)
                if c.group not in hidden and num.startswith(q):
                    out.append((0 if num == q else 1, len(num), num, i))
        else:
            for i, c in enumerate(m.channels):
                if c.group in hidden:
                    continue
                rk = rank_of(norm(c.name), q)
                if rk is not None:
                    out.append((rk, c.url not in favs, len(c.name), i))
        out.sort()
        return [t[-1] for t in out]

    def _find_vod(self, page, q):
        out = []
        for it in page.items:
            rk = rank_of(norm(it.name), q)
            if rk is not None:
                out.append((rk, -(it.added or 0), it.name, it))
        out.sort(key=lambda t: t[:3])
        return [t[-1] for t in out]

    def _find_progs(self, q):
        m = self.main
        idx = self._ensure_index()
        if idx is None:
            return None
        now = time.time()
        hidden = set(m.s.get("hidden_groups", []))
        chans = m.channels
        live, later, past = [], [], []
        n = 0
        for k, lst in idx.items:
            if q not in k:
                continue
            for i, p in lst:
                c = chans[i]
                if c.group in hidden:
                    continue
                st, en = p[0].timestamp(), p[1].timestamp()
                if en <= now:
                    if m.can_catchup(c, p):
                        past.append((-st, c.number, i, p))
                elif st <= now:
                    live.append((st, c.number, i, p))
                else:
                    later.append((st, c.number, i, p))
                n += 1
            if n > 5000:
                break
        for lst in (live, later, past):
            lst.sort(key=lambda t: t[:2])
        return ([(i, p) for *_a, i, p in live], [(i, p) for *_a, i, p in later], [(i, p) for *_a, i, p in past])

    # ------------------------------------------------------------------ tonen
    def set_filter(self, key):
        self._filter = key
        if key in self.chips:
            self.chips[key].setChecked(True)
        self.render()
        self.res.setFocus() if self.res.count() else None

    def render(self, keep=False):
        lst = self.res
        row = lst.currentRow() if keep else -1
        scroll = lst.verticalScrollBar().value() if keep else 0
        lst.setUpdatesEnabled(False)
        lst.clear()
        self._favs = set(self.main.s.get("favorites", []))
        f = self._filter
        total = 0
        if not self._q:
            self._render_start()
        else:
            for key, label in self.SECTIONS:
                if f != "all" and self.FILTER_OF[key] != f:
                    continue
                rows = self._found.get(key) or []
                if not rows:
                    continue
                total += len(rows)
                cap = self.LIMIT_ALL[key] if f == "all" else self.LIMIT_ONE
                self._head(f"{label}  ·  {len(rows)}")
                for r in rows[:cap]:
                    self._add(key, r)
                if len(rows) > cap and f == "all":
                    it = self._row(("more", self.FILTER_OF[key]),
                                   f"Alle {len(rows)} {self.MORE_LABEL[key]} tonen")
                    it.setToolTip("Toon alleen deze soort")
            if not total:
                too_short = len(self._q) < 2 and not self._q.isdigit()
                self._msg("Typ nog een letter…" if too_short else
                          f"Niets gevonden voor '{self.q.text().strip()}'." +
                          ("" if self._notes else "  Tip: probeer een deel van de naam."))
        lst.setUpdatesEnabled(True)
        self._update_chips()
        if keep and 0 <= row < lst.count():
            lst.setCurrentRow(row)
            lst.verticalScrollBar().setValue(scroll)
        else:
            first = self._first_selectable()
            if first is not None:
                lst.setCurrentItem(first)
            lst.scrollToTop()

    def _render_start(self):
        rec = [x for x in self.main.s.get("search_recent", []) if x][:8]
        if rec:
            self._head("RECENT GEZOCHT")
            for t in rec:
                self._row(("recent", t), t)
        self._msg("Zoekt tegelijk in je zenders, de TV-gids (vanaf 3 letters), films en series. "
                  "Een zendernummer werkt ook, bijv. 101.")

    def _update_chips(self):
        counts = {"chan": len(self._found.get("chan") or []),
                  "prog": sum(len(self._found.get(k) or []) for k in ("live", "later", "past")),
                  "movie": len(self._found.get("movie") or []), "series": len(self._found.get("series") or [])}
        counts["all"] = sum(counts.values())
        for key, b in self.chips.items():
            n = counts.get(key, 0)
            txt = b.property("label") + (f"   {n}" if self._q and n else "")
            if b.text() != txt:
                b.setText(txt)
        bits = []
        if self._q and counts["all"]:
            bits.append(f"{counts['all']} resultaten")
        bits += self._notes
        self.info.setText("  ·  ".join(bits))

    def _first_selectable(self):
        for r in range(self.res.count()):
            it = self.res.item(r)
            if it.flags() & Qt.ItemIsSelectable:
                return it
        return None

    def _next_selectable(self, row):
        if row < 0:
            return None
        for r in range(row + 1, self.res.count()):
            it = self.res.item(r)
            if it.flags() & Qt.ItemIsSelectable:
                return it
        return None

    def _head(self, text):
        it = QListWidgetItem(text)
        it.setFlags(Qt.NoItemFlags)
        it.setData(R_TITLE, text)
        it.setData(R_BKIND, "head")
        self.res.addItem(it)
        return it

    def _msg(self, text):
        it = QListWidgetItem(text)
        it.setFlags(Qt.NoItemFlags)
        it.setData(R_TITLE, text)
        it.setData(R_BKIND, "msg")
        self.res.addItem(it)
        return it

    def _row(self, data, title, sub="", badge="", bkind="", pct=None, tip=""):
        it = QListWidgetItem(title)
        it.setData(R_DATA, data)
        it.setData(R_TITLE, title)
        it.setData(R_SUB, sub)
        it.setData(R_BADGE, badge)
        it.setData(R_BKIND, bkind)
        if pct is not None:
            it.setData(R_PCT, float(pct))
        if tip:
            it.setToolTip(tip)
        self.res.addItem(it)
        return it

    def _add(self, key, r):
        m = self.main
        now = time.time()
        if key == "chan":
            c = m.channels[r]
            cur = m.now_next(c, fetch=False)[0]
            sub = (f"Nu: {cur[2]}   {cur[0].astimezone():%H:%M}–{cur[1].astimezone():%H:%M}" if cur
                   else (c.group or ""))
            fav = c.url in self._favs
            return self._row(("chan", r), f"{c.number}  {c.name}", sub, "", "fav" if fav else "")
        if key in ("live", "later", "past"):
            i, p = r
            c = m.channels[i]
            st, en = p[0].timestamp(), p[1].timestamp()
            sub = f"{when(p[0])}–{p[1].astimezone():%H:%M}   ·   {c.number}  {c.name}"
            badge, bkind, pct = "", "", None
            if m.find_overlap(c.url, st, en):
                badge, bkind = "OPNAME", "rec"
            elif m.find_reminder(c.url, st):
                badge, bkind = "", "bell"
            elif key == "live":
                left = int((en - now) // 60)
                badge, bkind, pct = f"NU · nog {left} min" if left >= 1 else "NU", "live", (now - st) / max(1.0, en - st)
            elif key == "past":
                badge, bkind = "terugkijken", "catchup"
            tip = (p[3] or "")[:600] if len(p) > 3 else ""
            return self._row(("prog", i, p), p[2] or "", sub, badge, bkind, pct, tip)
        it = r                                     # film of serie
        pos = self._resume_pct(key, it)
        sub = "  ·  ".join(x for x in (it.year, it.genre) if x)
        if pos:
            badge, bkind = f"verder · {pos}%", "resume"
        elif it.rating:
            badge, bkind = f"{it.rating:.1f}", "rating"
        else:
            badge, bkind = "", ""
        return self._row((key, it), it.name, sub, badge, bkind, None, (it.plot or "")[:600])

    def _resume_pct(self, kind, item):
        best = 0
        for v in self.main.s.get("vod_pos", {}).values():
            if v.get("kind") == kind and str(v.get("item_id")) == str(item.id) and v.get("dur"):
                best = max(best, int(100 * v.get("pos", 0) / v["dur"]))
        return best

    def image_for(self, data):
        m = self.main
        kind = data[0]
        if kind in ("chan", "prog"):
            i = data[1]
            if i >= len(m.channels):
                return None
            url = m.channels[i].logo
            return (m.logos.icons.get(url) or m.logos.icon(url)) if url else None
        if kind in ("movie", "series"):
            url = data[1].poster
            return (m.posters.icons.get(url) or m.posters.icon(url)) if url else None
        return None

    # ------------------------------------------------------------------ toetsen
    def eventFilter(self, obj, e):
        if e.type() == QEvent.KeyPress:
            k = e.key()
            if obj is self.q:
                if k in (Qt.Key_Down, Qt.Key_PageDown):
                    it = self._next_selectable(self.res.currentRow()) or self._first_selectable()
                    if it is not None:
                        self.res.setFocus()
                        self.res.setCurrentItem(it)
                    return True
                if k in (Qt.Key_Return, Qt.Key_Enter):
                    it = self.res.currentItem() or self._first_selectable()
                    if it is not None:
                        self.activate(it)
                    return True
            elif obj is self.res:
                if k in (Qt.Key_Return, Qt.Key_Enter):
                    it = self.res.currentItem()
                    if it is not None:
                        self.activate(it)
                    return True
                first = self._first_selectable()
                if k == Qt.Key_Up and first is not None and self.res.currentRow() == self.res.row(first):
                    self.q.setFocus()
                    return True
                if e.text() and e.text().isprintable() and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
                    self.q.setFocus()          # gewoon doortypen
                    self.q.insert(e.text())
                    return True
                if k == Qt.Key_Backspace:
                    self.q.setFocus()
                    self.q.backspace()
                    return True
        return super().eventFilter(obj, e)

    # ------------------------------------------------------------------ doen
    def _remember(self):
        t = self.q.text().strip()
        if len(t) < 2:
            return
        s = self.main.s
        s["search_recent"] = [t] + [x for x in s.get("search_recent", []) if x.lower() != t.lower()][:11]

    def _watch(self, i):
        m = self.main
        self.close()
        if not m.player_mode:
            m.go("live")
        m.play(i)

    def activate(self, it):
        try:
            data = it.data(R_DATA)
        except RuntimeError:      # lijst is net opnieuw opgebouwd
            return
        if not data:
            return
        kind, m = data[0], self.main
        if kind == "recent":
            self.q.setText(data[1])
            self.q.setFocus()
            self.q.end(False)
            return
        if kind == "more":
            return self.set_filter(data[1])
        self._remember()
        if kind == "chan":
            return self._watch(data[1])
        if kind == "prog":
            i, p = data[1], data[2]
            now = time.time()
            if p[0].timestamp() <= now < p[1].timestamp():
                return self._watch(i)
            if p[1].timestamp() <= now:
                self.close()
                return m.catchup_play(i, p)
            m.toggle_reminder(i, p)
            return self.search(keep=True)
        if kind in ("movie", "series"):
            self.close()
            m.show_vod_item(kind, data[1])

    def menu(self, pos):
        it = self.res.itemAt(pos)
        data = it.data(R_DATA) if it else None
        if not data or data[0] in ("recent", "more"):
            return
        m, now = self.main, time.time()
        menu = QMenu(self)
        ico = lambda n: icons.icon(n, T.TEXT, 18)
        kind = data[0]
        if kind == "chan":
            i = data[1]
            c = m.channels[i]
            T.menu_header(menu, f"{c.number}  {c.name}", "title")
            menu.addAction(ico("play"), "Kijken", lambda: self._watch(i))
            fav = c.url in m.s.get("favorites", [])
            menu.addAction(ico("starfill" if fav else "star"),
                           "Verwijderen uit favorieten" if fav else "Toevoegen aan favorieten",
                           lambda: (m.toggle_fav(i), self.search(keep=True)))
        elif kind == "prog":
            i, p = data[1], data[2]
            c = m.channels[i]
            T.menu_header(menu, p[2] or "Programma", "title")
            T.menu_header(menu, f"{when(p[0])}–{p[1].astimezone():%H:%M}  ·  {c.name}", "sub")
            if p[0].timestamp() <= now < p[1].timestamp():
                menu.addAction(ico("play"), "Nu kijken", lambda: self._watch(i))
            if m.can_catchup(c, p):
                menu.addAction(ico("restart"), "Vanaf het begin" if p[1].timestamp() > now else "Terugkijken",
                               lambda: (self._remember(), self.close(), m.catchup_play(i, p)))
            if p[0].timestamp() > now:
                on = m.find_reminder(c.url, p[0].timestamp())
                menu.addAction(ico("bell"), "Herinnering weghalen" if on else "Herinner me",
                               lambda: (m.toggle_reminder(i, p), self.search(keep=True)))
            if p[1].timestamp() > now:
                menu.addAction(ico("rec"), "Opnemen", lambda: (m.record_programme(i, p), self.search(keep=True)))
        else:
            item = data[1]
            T.menu_header(menu, item.name, "title")
            menu.addAction(ico("info"), "Details en afleveringen" if kind == "series" else "Details",
                           lambda: self.activate(it))
            menu.addAction(ico("play"), "Afspelen", lambda: (self._remember(), self.close(),
                                                              m.show_vod_item(kind, item, play=True)))
        menu.exec(self.res.mapToGlobal(pos))
