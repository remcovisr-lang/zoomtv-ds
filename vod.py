"""ZoomTV - Films en Series (Xtream VOD): postergrid, categorieën, detailpaneel, afleveringen."""
import vangnet
import hashlib
import os
import re
import threading
import time
from collections import deque

from PySide6.QtCore import Qt, QObject, Signal, QSize, QUrl, QTimer, QRect, QPoint
from PySide6.QtGui import QIcon, QPixmap, QPainter, QImage, QColor, QFont, QLinearGradient, QBrush
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QListWidget, QListWidgetItem, QLineEdit, QLabel,
                               QComboBox, QPushButton, QListView, QAbstractItemView, QSplitter, QScrollArea, QFrame)

import ui_theme as T

POSTER = QSize(186, 279)          # groter: beter leesbaar op een breed scherm
DETAIL_POSTER = QSize(200, 300)      # iets groter in het detailvak


def fmt_duration(d):
    """'01:42:52' of '5460' (seconden) -> '1 u 43 min'; '00:57:06' -> '57 min'. Anders ongewijzigd."""
    txt = str(d or "").strip()
    try:
        if ":" in txt:
            parts = [int(float(x)) for x in txt.split(":")]
            while len(parts) < 3:
                parts.insert(0, 0)
            sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
        else:
            sec = int(float(txt))
    except ValueError:
        return txt
    mins = int(round(sec / 60.0))
    if mins <= 0:
        return ""
    return f"{mins // 60} u {mins % 60:02d} min" if mins >= 60 else f"{mins} min"


def clean_ep_title(series, title):
    """Afleveringstitel zonder herhaalde serienaam en code:
    'Blue Planet II 4K HDR - S01E03 - Coral Reefs' -> 'Coral Reefs'."""
    import re
    t = (title or "").strip()
    if series and t.lower().startswith(series.strip().lower()):
        t = t[len(series.strip()):]
    t = re.sub(r"^[\s\-–:|·.]*", "", t)
    t = re.sub(r"^(?:S\d{1,2}\s*E\d{1,3}|\d{1,2}x\d{1,3})[\s\-–:|·.]*", "", t, flags=re.I)
    return t.strip()


def fmt_time(sec):
    sec = int(sec or 0)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"



_CAT_NEW = re.compile(r"(?i)\b(nieuw\w*|new|release\w*|recent\w*|laatst\w*|toegevoegd)\b|\b20\d\d\b")
_CAT_NL = re.compile(r"(?i)\bNL\b|nederland|gesproken|vlaams|dutch|belg")
_CAT_COLL = re.compile(r"(?i)\b(4k|uhd|hdr|marvel|dc|pixar|disney|collect\w*|saga|reeks|top\s*\d+|imdb|oscar\w*|"
                       r"sinterklaas|kerst\w*|christmas|halloween|feyenoord|ajax|psv|cabaret|stand.?up|concert\w*|"
                       r"kids|kinder\w*|bollywood|anime|3d)\b")


def group_categories(entries):
    """[(cid, naam, aantal, icoon)] -> [('NIEUW', [...]), ('NEDERLANDS', [...]), ('GENRES', [...]),
    ('COLLECTIES EN EXTRA', [...])]. Volgorde binnen een blok = die van de provider."""
    new, nl, coll, genre = [], [], [], []
    for e in entries:
        name = e[1] or ""
        if _CAT_NL.search(name):
            nl.append(e)
        elif _CAT_NEW.search(name):
            new.append(e)
        elif _CAT_COLL.search(name):
            coll.append(e)
        else:
            genre.append(e)
    return [("NIEUW", new), ("NEDERLANDS", nl), ("GENRES", genre), ("COLLECTIES EN EXTRA", coll)]

class PosterLoader(QObject):
    """Laadt afbeeldingen asynchroon (max. 10 tegelijk), schaalt ze 'cover' naar een vaste maat, cache op schijf."""
    loaded = Signal(str)

    def __init__(self, parent, cache_dir, size=POSTER, user_agent="Mozilla/5.0"):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.size, self.ua, self.dir = size, user_agent, cache_dir
        self.icons, self.failed, self.pending = {}, set(), set()
        self.queue, self.active = deque(), 0
        os.makedirs(cache_dir, exist_ok=True)
        self.placeholder = self._placeholder()

    def _placeholder(self):
        pm = QPixmap(self.size)
        pm.fill(QColor(T.PANEL2))
        p = QPainter(pm)
        import icons
        ic = icons.pixmap("film", T.MUTED, 40)
        p.drawPixmap((pm.width() - 40) // 2, (pm.height() - 40) // 2, ic)
        p.end()
        return QIcon(pm)

    def _path(self, url):
        return os.path.join(self.dir, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".img")

    def icon(self, url):
        if not url or url in self.failed:
            return None
        if url in self.icons:
            return self.icons[url]
        p = self._path(url)
        if os.path.exists(p):
            with open(p, "rb") as f:
                if self._store(url, f.read()):
                    return self.icons[url]
        if url not in self.pending:
            self.pending.add(url)
            self.queue.append(url)
            self._pump()
        return None

    def _store(self, url, data):
        img = QImage()
        if not img.loadFromData(data) or img.isNull():
            self.failed.add(url)
            return False
        sc = img.scaled(self.size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x, y = (sc.width() - self.size.width()) // 2, (sc.height() - self.size.height()) // 2
        sc = sc.copy(x, y, self.size.width(), self.size.height())
        pm = QPixmap(self.size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QBrush(sc))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(pm.rect(), 8, 8)
        p.end()
        icon = QIcon()
        icon.addPixmap(pm, QIcon.Normal)
        icon.addPixmap(pm, QIcon.Selected)
        self.icons[url] = icon
        return True

    def _pump(self):
        while self.active < 10 and self.queue:
            url = self.queue.popleft()
            req = QNetworkRequest(QUrl(url))
            req.setRawHeader(b"User-Agent", self.ua.encode("utf-8", "ignore"))
            req.setTransferTimeout(20000)
            reply = self.nam.get(req)
            self.active += 1
            reply.finished.connect(lambda r=reply, u=url: self._done(r, u))

    def _done(self, reply, url):
        self.active -= 1
        self.pending.discard(url)
        data = bytes(reply.readAll()) if reply.error() == QNetworkReply.NoError else b""
        reply.deleteLater()
        if data and self._store(url, data):
            try:
                with open(self._path(url), "wb") as f:
                    f.write(data)
            except OSError:
                vangnet.quiet()
            self.loaded.emit(url)
        else:
            self.failed.add(url)
        self._pump()

    def clear_queue(self):
        for u in self.queue:
            self.pending.discard(u)
        self.queue.clear()


class _GridFit(QObject):
    """Postergrid over de hele breedte verdelen: kolombreedte = beschikbare breedte / aantal kolommen.
    Voorheen bleef rechts een lege strook over (soms bijna een hele kolom)."""

    def __init__(self, grid, base_w, h):
        super().__init__(grid)
        self.grid, self.base_w, self.h = grid, base_w, h
        grid.viewport().installEventFilter(self)

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.Resize:
            w = max(1, obj.width() - 12)
            cols = max(1, w // self.base_w)
            gw = w // cols
            if self.grid.gridSize().width() != gw:
                self.grid.setGridSize(QSize(gw, self.h))
        return False


class _ResumeGridDelegate(__import__("PySide6.QtWidgets", fromlist=["QStyledItemDelegate"]).QStyledItemDelegate):
    """Postergrid: in de categorie 'Verder kijken' een klein kruisje rechtsboven op elke poster."""

    def __init__(self, page):
        super().__init__(page.grid)
        self.page = page
        self.mouse = QPoint(-1, -1)

    @staticmethod
    def close_rect(rect):
        return QRect(rect.right() - 34, rect.top() + 10, 24, 24)

    def paint(self, p, opt, index):
        super().paint(p, opt, index)
        if not self.page.resume_mode:
            return
        from PySide6.QtWidgets import QStyle
        import icons
        cr = self.close_rect(opt.rect)
        hov = bool(opt.state & QStyle.State_MouseOver)
        on_x = cr.contains(self.mouse)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 80, 80, 235) if on_x else QColor(0, 0, 0, 190 if hov else 140))
        p.drawEllipse(cr)
        p.drawPixmap(QRect(cr.center().x() - 6, cr.center().y() - 6, 12, 12), icons.cached_pixmap("close", "#ffffff", 12))
        p.restore()


class _Bridge(QObject):
    data = Signal(object, object, str)     # categorieën, items, fout
    info = Signal(object, object, str)     # item, info-dict, fout


class VodPage(QWidget):
    """Films (kind='movie') of Series (kind='series')."""

    def __init__(self, main, kind):
        super().__init__()
        self.main, self.kind = main, kind
        self.cats, self.items, self.loaded, self.loading = [], [], False, False
        self.loaded_at = 0                    # wanneer de lijst van de server kwam (0 = nog niet / opnieuw)
        self.by_cat = {}
        self.sel_item, self.sel_info = None, None
        self._play_when_ready = None          # vanuit Zoeken: 'Afspelen' zodra de serie-info binnen is
        self.posters = main.posters
        self.bridge = _Bridge()
        self.bridge.data.connect(self._on_data)
        self.bridge.info.connect(self._on_info)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(10)

        # categorieën
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        t = QLabel("CATEGORIEËN")
        t.setObjectName("ColTitle")
        lv.addWidget(t)
        self.cat_list = QListWidget()
        self.cat_list.setIconSize(QSize(16, 16))
        self.cat_list.currentRowChanged.connect(lambda _: self.refresh())
        lv.addWidget(self.cat_list)
        left.setFixedWidth(260)
        h.addWidget(left)

        # postergrid
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoek " + ("film…" if kind == "movie" else "serie…"))
        import icons
        self.search.addAction(icons.icon("search", T.MUTED, 18), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.search_timer.start())
        self.sort = QComboBox()
        self.sort.addItems(["Nieuwste eerst", "A – Z", "Hoogste waardering", "Jaar (nieuw → oud)"])
        self.sort.currentIndexChanged.connect(lambda _: self.refresh())
        self.count = QLabel("")
        self.count.setObjectName("Muted")
        self.wipe = QPushButton()
        self.wipe.setIcon(T.micon("trash", 16))
        self.wipe.setToolTip("Verder kijken opruimen")
        self.wipe.setStyleSheet("QPushButton { padding:6px 10px; }")
        self.wipe.clicked.connect(lambda: __import__("home").resume_clear_dialog(self.main, self.kind))
        self.wipe.hide()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.wipe)
        bar.addWidget(self.sort)
        bar.addWidget(self.count)
        mv.addLayout(bar)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setIconSize(POSTER)
        self.grid.setGridSize(QSize(POSTER.width() + 22, POSTER.height() + 58))
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(True)
        self.grid.setLayoutMode(QListView.Batched)
        self.grid.setBatchSize(200)
        self.grid.setTextElideMode(Qt.ElideRight)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.verticalScrollBar().setSingleStep(40)
        self.grid.verticalScrollBar().valueChanged.connect(lambda _: self.poster_timer.start())
        self.grid.currentItemChanged.connect(self._select)
        self._grid_fit = _GridFit(self.grid, POSTER.width() + 22, POSTER.height() + 58)
        self.resume_mode = False
        self.grid.setMouseTracking(True)
        self.grid.setItemDelegate(_ResumeGridDelegate(self))
        import home as _home
        self._xfilter = _home._CloseClick(self.grid, _ResumeGridDelegate.close_rect,
                                          lambda li: self.main.remove_resume(self._resume_urls(self._item(li))) if self._item(li) else None,
                                          enabled=lambda: self.resume_mode)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.grid.itemActivated.connect(lambda it: self.play_selected())
        self.grid.setStyleSheet("QListWidget::item { padding:6px; border-radius:10px; }"
                                f"QListWidget::item:selected {{ background:{T.HOVER}; border:2px solid {T.ACCENT}; color:white; }}")
        mv.addWidget(self.grid, 1)
        self.msg = QLabel("")
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setObjectName("Muted")
        self.msg.setWordWrap(True)
        mv.addWidget(self.msg)
        h.addWidget(mid, 1)

        # detailpaneel
        self.detail = QFrame()
        self.detail.setObjectName("Detail")
        self.detail.setFixedWidth(520)
        dv = QVBoxLayout(self.detail)
        dv.setContentsMargins(16, 16, 16, 16)
        top = QHBoxLayout()
        self.d_poster = QLabel()
        self.d_poster.setFixedSize(DETAIL_POSTER)
        top.addWidget(self.d_poster, 0, Qt.AlignTop)
        meta = QVBoxLayout()
        self.d_title = QLabel("")
        self.d_title.setObjectName("DetailTitle")
        self.d_title.setWordWrap(True)
        self.d_meta = QLabel("")
        self.d_meta.setObjectName("DetailMeta")
        self.d_meta.setWordWrap(True)
        self.d_genre = QLabel("")
        self.d_genre.setObjectName("Muted")
        self.d_genre.setWordWrap(True)
        import icons
        self.d_play = QPushButton("Afspelen")
        self.d_play.setIcon(icons.icon("play", T.SEL_TEXT, 16))
        self.d_play.setObjectName("primary")
        self.d_play.clicked.connect(self.play_selected)
        self.d_restart = QPushButton("Vanaf het begin")
        self.d_restart.setIcon(T.micon("restart", 16))
        self.d_restart.clicked.connect(lambda: self.play_selected(from_start=True))
        meta.addWidget(self.d_title)
        meta.addWidget(self.d_meta)
        meta.addWidget(self.d_genre)
        meta.addStretch(1)
        meta.addWidget(self.d_play)
        meta.addWidget(self.d_restart)
        top.addLayout(meta, 1)
        dv.addLayout(top)
        self.d_plot = QLabel("")
        self.d_plot.setWordWrap(True)
        self.d_plot.setObjectName("InfoDesc")
        self.d_plot.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.d_cast = QLabel("")
        self.d_cast.setWordWrap(True)
        self.d_cast.setObjectName("Muted")
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(0, 8, 0, 0)
        iv.addWidget(self.d_plot)
        iv.addWidget(self.d_cast)
        iv.addStretch(1)
        sc.setWidget(inner)
        sc.setMaximumHeight(250 if kind == "series" else 10000)
        dv.addWidget(sc, 0 if kind == "series" else 1)
        if kind == "series":
            sh = QHBoxLayout()
            st = QLabel("SEIZOEN")
            st.setObjectName("ColTitle")
            self.season = QComboBox()
            self.season.currentIndexChanged.connect(self._fill_episodes)
            sh.addWidget(st)
            sh.addWidget(self.season, 1)
            dv.addLayout(sh)
            self.episodes = QListWidget()
            self.episodes.itemActivated.connect(lambda it: self.play_episode(it.data(Qt.UserRole)))
            self.episodes.itemDoubleClicked.connect(lambda it: self.play_episode(it.data(Qt.UserRole)))
            dv.addWidget(self.episodes, 1)
        self.detail.hide()
        h.addWidget(self.detail)

        self.poster_timer = QTimer(self)
        self.poster_timer.setSingleShot(True)
        self.poster_timer.setInterval(100)
        self.poster_timer.timeout.connect(self.load_visible_posters)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self.refresh)
        self.posters.loaded.connect(self._poster_loaded)

    # ------------------------------------------------------------------ data
    def showEvent(self, e):
        super().showEvent(e)
        self.ensure_loaded()
        QTimer.singleShot(50, self.load_visible_posters)

    def reset(self):
        self.loaded = self.loading = False
        self.loaded_at = 0
        self.cats, self.items, self.by_cat = [], [], {}
        self.cat_list.clear()
        self.grid.clear()
        self.detail.hide()

    # De lijsten van films/series worden op de pc bewaard: bij het starten staan ze er meteen, en op de
    # achtergrond worden ze hooguit eens per 12 uur ververst (of direct na 'Verversen').
    REFRESH_H = 12

    GROUP_CATS = True                     # categorieën in blokken (Nieuw, Nederlands, Genres, Collecties)
    NO_SOURCE = ("Voor films en series is een Xtream Codes-account nodig.\nVoeg een account toe via Instellingen > Account.")

    @property
    def xt(self):
        """Bron van de titels: het Xtream-account (Mijn media gebruikt hier de eigen bibliotheek)."""
        return self.main.xtream

    def _cache_file(self):
        return self.main._cache_path(f"vod_{self.kind}")

    def _cache_read(self):
        import pickle
        try:
            with open(self._cache_file(), "rb") as f:
                d = pickle.load(f)
            if d.get("v") == 1 and time.time() - d.get("t", 0) < 14 * 86400:
                return d
        except Exception:
            vangnet.quiet()
        return None

    def _cache_write(self, cats, items):
        import pickle
        try:
            path = self._cache_file()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                pickle.dump({"v": 1, "t": time.time(), "cats": cats, "items": items}, f, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(path + ".tmp", path)
        except Exception:
            vangnet.quiet()

    def ensure_loaded(self, quiet=False):
        """Lijst klaarzetten: eerst uit de opslag (meteen), dan zo nodig vers van de server (achtergrond)."""
        stale = time.time() - self.loaded_at > self.REFRESH_H * 3600
        if self.loading or (self.loaded and not stale):
            return
        xt = self.xt
        if not xt:
            if not quiet:
                self.msg.setText(self.NO_SOURCE)
            return
        self.loading = True
        if not self.loaded and not quiet:
            self.msg.setText("Laden…")
        first = not self.loaded

        def work():
            if first:
                d = self._cache_read()
                if d:
                    self.bridge.data.emit(d["cats"], d["items"], "cache:%f" % d["t"])
                    if time.time() - d["t"] < self.REFRESH_H * 3600:
                        return                        # opslag is vers genoeg: niet naar de server
            try:
                cats = xt.vod_categories(self.kind)
                items = xt.vod_items(self.kind)
                self._cache_write(cats, items)
                self.bridge.data.emit(cats, items, "")
            except Exception as e:
                self.bridge.data.emit([], [], str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_data(self, cats, items, err):
        if err.startswith("cache:"):
            # uit de opslag; mogelijk komt er nog een verse lijst achteraan
            self.loaded_at = float(err[6:])
            if time.time() - self.loaded_at < self.REFRESH_H * 3600:
                self.loading = False
            if self.loaded:
                return
        else:
            self.loading = False
            if err:
                self.main._log_err("films en series laden", err)
                if not self.loaded:                   # met een lijst uit de opslag: gewoon die houden
                    self.msg.setText("Films en series konden niet worden geladen.")
                return
            self.loaded_at = time.time()
            if self.loaded and [i.id for i in items] == [i.id for i in self.items] and cats == self.cats:
                return                                # niets veranderd: het scherm niet verstoren
            if self.loaded:
                self.cats, self.items = cats, items   # vers, maar wel veranderd: bijwerken met behoud van keuze
                self.by_cat = {}
                for it in items:
                    self.by_cat.setdefault(it.category_id, []).append(it)
                self.reload_resume()
                self.main.home.refresh()
                return
        self.loaded = True
        self.cats, self.items = cats, items
        self.by_cat = {}
        for it in items:
            self.by_cat.setdefault(it.category_id, []).append(it)
        self._build_cats()
        self.msg.setText("")
        self.refresh()
        self.main.home.refresh()

    def reload_resume(self, keep=True):
        """Na wissen uit 'Verder kijken': categorieën (met aantallen) en het grid bijwerken."""
        it = self.cat_list.currentItem()
        key = it.data(Qt.UserRole) if it else None
        self._build_cats()
        if keep and key:
            for r in range(self.cat_list.count()):
                if self.cat_list.item(r).data(Qt.UserRole) == key:
                    self.cat_list.blockSignals(True)
                    self.cat_list.setCurrentRow(r)
                    self.cat_list.blockSignals(False)
                    break
        self.refresh()

    def _build_cats(self):
        cats, items = self.cats, self.items
        self.cat_list.blockSignals(True)
        self.cat_list.clear()
        resume = self._resume_items()
        entries = [("__all", "Alles", len(items), None)]
        if resume:
            entries.append(("__resume", "Verder kijken", len(resume), "play"))
        entries.append(("__new", "Nieuw toegevoegd", min(200, len(items)), "sparkle"))
        from config import tidy_group
        clean = bool(self.main.s.get("clean_names", True))
        provider = [(cid, tidy_group((name or "").strip()) if clean else name, len(self.by_cat.get(cid, [])), None)
                    for cid, name in cats if self.by_cat.get(cid)]
        for key, name, n, icon in entries:
            self._add_cat(key, name, n, icon)
        # categorieën van de provider in een paar rustige blokken (de volgorde binnen een blok blijft die van
        # de provider): Nieuw, Nederlands, Genres, Collecties en extra
        for head, items in (group_categories(provider) if self.GROUP_CATS else [("", provider)]):
            if not items:
                continue
            if not head:                        # zonder kopjes (Mijn media: categorieën = je eigen mappen)
                for key, name, n, icon in items:
                    self._add_cat(key, name, n, icon)
                continue
            h = QListWidgetItem(head)
            h.setFlags(Qt.NoItemFlags)
            h.setData(Qt.UserRole, None)
            f = h.font()
            f.setBold(True)
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.82))
            h.setFont(f)
            h.setForeground(QColor(T.MUTED))
            self.cat_list.addItem(h)
            for key, name, n, icon in items:
                self._add_cat(key, name, n, icon)
        self.cat_list.setCurrentRow(1 if resume else 0)
        self.cat_list.blockSignals(False)

    def _add_cat(self, key, name, n, icon):
        li = QListWidgetItem(f"{name}   ·  {n}")
        if icon:
            li.setIcon(T.micon(icon, 16))
        li.setData(Qt.UserRole, key)
        self.cat_list.addItem(li)

    def _resume_items(self):
        out = []
        idx = {str(i.id): i for i in self.items}
        for key, v in sorted(self.main.s.get("vod_pos", {}).items(), key=lambda kv: -kv[1].get("ts", 0)):
            if v.get("kind") == self.kind and str(v.get("item_id")) in idx:
                out.append(idx[str(v["item_id"])])
        seen, res = set(), []
        for i in out:
            if i.id not in seen:
                seen.add(i.id)
                res.append(i)
        return res

    def refresh(self):
        it = self.cat_list.currentItem()
        key = it.data(Qt.UserRole) if it else "__all"
        q = self.search.text().strip().lower()
        if q:
            items = [i for i in self.items if q in i.name.lower()]
        elif key == "__all":
            items = list(self.items)
        elif key == "__resume":
            items = self._resume_items()
        elif key == "__new":
            items = sorted(self.items, key=lambda i: -i.added)[:200]
        else:
            items = list(self.by_cat.get(key, []))
        if key != "__resume" or q:
            s = self.sort.currentIndex()
            if s == 0:
                items.sort(key=lambda i: -i.added)
            elif s == 1:
                items.sort(key=lambda i: i.name.lower())
            elif s == 2:
                items.sort(key=lambda i: -i.rating)
            elif s == 3:
                items.sort(key=lambda i: i.year or "0", reverse=True)
        self.resume_mode = key == "__resume" and not q
        self.wipe.setVisible(self.resume_mode)
        self.posters.clear_queue()
        self.grid.setUpdatesEnabled(False)
        self.grid.blockSignals(True)       # leegmaken mag geen 'ander item gekozen' met een oud rijnummer geven
        self.grid.clear()
        self.grid.blockSignals(False)
        self.shown = items
        ph = self.posters.placeholder
        for n, i in enumerate(items):
            label = i.name if len(i.name) < 60 else i.name[:57] + "…"
            if i.year and i.year not in label:
                label += f"\n{i.year}"
            li = QListWidgetItem(self.posters.icons.get(i.poster) or ph, label)
            li.setData(Qt.UserRole, n)
            li.setToolTip(i.name + (f"  ({i.year})" if i.year else "") + (f"  ★ {i.rating:.1f}" if i.rating else ""))
            li.setSizeHint(QSize(POSTER.width() + 16, POSTER.height() + 52))
            self.grid.addItem(li)
        self.grid.setUpdatesEnabled(True)
        self.count.setText(f"{len(items)} {'films' if self.kind == 'movie' else 'series'}")
        self.msg.setText("" if items else ("Geen resultaten" if self.loaded else self.msg.text()))
        self.poster_timer.start()

    def load_visible_posters(self):
        if not self.isVisible() or not self.grid.count():
            return
        vp = self.grid.viewport().rect()
        first = self.grid.indexAt(vp.topLeft() + QPoint(12, 12)).row()
        first = max(0, first if first >= 0 else 0)
        per_row = max(1, vp.width() // self.grid.gridSize().width())
        rows = vp.height() // self.grid.gridSize().height() + 3
        for r in range(first, min(self.grid.count(), first + per_row * rows)):
            li = self.grid.item(r)
            i = self._item(li)
            if i is None:
                continue
            ic = self.posters.icon(i.poster)
            if ic:
                li.setIcon(ic)

    def _poster_loaded(self, url):
        if self.isVisible():
            self.poster_timer.start()
        if self.sel_item and url in (self.sel_item.poster, (self.sel_info or {}).get("poster")):
            self._show_poster()

    # ------------------------------------------------------------------ detail
    def _resume_urls(self, item):
        """Alle opgeslagen kijkposities van deze film/serie (bij een serie: alle afleveringen)."""
        return [u for u, v in self.main.s.get("vod_pos", {}).items()
                if v.get("kind") == self.kind and str(v.get("item_id")) == str(item.id)]

    def _grid_menu(self, pt):
        from PySide6.QtWidgets import QMenu
        li = self.grid.itemAt(pt)
        if li is None:
            return
        item = self._item(li)
        if item is None:
            return
        urls = self._resume_urls(item)
        menu = QMenu(self)
        T.menu_header(menu, item.name, "title")
        menu.addAction(T.micon("play"), "Afspelen / verder kijken", lambda: (self.grid.setCurrentItem(li), self.play_selected()))
        if urls:
            menu.addAction(T.micon("trash"), "Verwijderen uit Verder kijken", lambda: self.main.remove_resume(urls))
        menu.addSeparator()
        menu.addAction(T.micon("trash"), "Verder kijken opruimen…",
                       lambda: __import__("home").resume_clear_dialog(self.main, self.kind))
        menu.exec(self.grid.viewport().mapToGlobal(pt))

    def _item(self, li):
        """Film/serie bij een rooster-item; None als de lijst intussen al vervangen is."""
        try:
            n = li.data(Qt.UserRole)
            return self.shown[n] if isinstance(n, int) and 0 <= n < len(self.shown) else None
        except RuntimeError:
            return None

    def _select(self, cur, _prev=None):
        if not cur:
            return
        i = self._item(cur)
        if i is None:
            return
        self.sel_item, self.sel_info = i, None
        self.detail.show()
        self.d_title.setText(i.name)
        self.d_meta.setText(" · ".join(x for x in (i.year, f"★ {i.rating:.1f}" if i.rating else "") if x))
        self.d_genre.setText(i.genre)
        self.d_plot.setText(i.plot or "Informatie laden…")
        self.d_cast.setText("")
        self._show_poster()
        self._update_buttons()
        if self.kind == "series":
            self.season.clear()
            self.episodes.clear()
        xt = self.xt

        def work():
            try:
                info = xt.movie_info(i.id) if self.kind == "movie" else xt.series_info(i.id)
                self.bridge.info.emit(i, info, "")
            except Exception as e:
                self.bridge.info.emit(i, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _show_poster(self):
        i = self.sel_item
        info_url = (self.sel_info or {}).get("poster")
        ic = self.posters.icon(i.poster) or (self.posters.icon(info_url) if info_url else None) or self.posters.placeholder
        self.d_poster.setPixmap(ic.pixmap(POSTER).scaled(DETAIL_POSTER, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))

    def _on_info(self, item, info, err):
        if item is not self.sel_item:
            return
        if err or not info:
            self.d_plot.setText(item.plot or "Geen extra informatie beschikbaar" if err else "")
            return
        self.sel_info = info
        play_now = self._play_when_ready is not None and self._play_when_ready == item.id
        self._play_when_ready = None
        meta = [info.get("year") or item.year]
        if info.get("rating") or item.rating:
            meta.append(f"★ {(info.get('rating') or item.rating):.1f}")
        if info.get("duration"):
            meta.append(fmt_duration(info["duration"]))
        if self.kind == "series":
            n = len(info.get("seasons", {}))
            meta.append(f"{n} seizoen" + ("en" if n != 1 else ""))
        self.d_meta.setText(" · ".join(x for x in meta if x))
        self.d_genre.setText(info.get("genre") or item.genre)
        self.d_plot.setText(info.get("plot") or item.plot or "")
        extra = []
        if info.get("director"):
            extra.append(f"Regie: {info['director']}")
        if info.get("cast"):
            extra.append(f"Cast: {info['cast']}")
        self.d_cast.setText("\n".join(extra))
        self._show_poster()
        if self.kind == "series":
            self.season.blockSignals(True)
            self.season.clear()
            for sn, eps in info.get("seasons", {}).items():
                self.season.addItem(f"Seizoen {sn}  ({len(eps)} afl.)", sn)
            self.season.blockSignals(False)
            last = self._last_episode()
            if last:
                k = self.season.findData(last[0])
                self.season.setCurrentIndex(max(0, k))
            self._fill_episodes()
        self._update_buttons()
        if play_now:
            self.play_selected()

    def reveal(self, item, play=False):
        """Eén titel tonen (vanuit Zoeken): zoekveld op de naam, titel kiezen en de details openen."""
        self.search.blockSignals(True)
        self.search.setText(item.name)
        self.search.blockSignals(False)
        self.search_timer.stop()
        self.refresh()
        for r in range(self.grid.count()):
            li = self.grid.item(r)
            if getattr(self._item(li), "id", None) == item.id:
                self.grid.setCurrentItem(li)
                self.grid.scrollToItem(li)
                break
        self.grid.setFocus()
        if play and self.sel_item is not None and self.sel_item.id == item.id:
            if self.kind == "movie":
                self.play_selected()
            else:                               # serie: eerst de afleveringen ophalen
                self._play_when_ready = item.id

    def _fill_episodes(self, *_):
        if self.kind != "series" or not self.sel_info:
            return
        sn = self.season.currentData()
        self.episodes.clear()
        pos = self.main.s.get("vod_pos", {})
        watched = set(self.main.s.get("vod_watched", []))
        for e in self.sel_info.get("seasons", {}).get(sn, []):
            url = self.xt.episode_url(e["id"], e["ext"])
            mark = "✓ " if url in watched else ("◐ " if url in pos else "")
            dur = fmt_duration(e.get("duration"))
            dur = f"   ·   {dur}" if dur else ""
            name = clean_ep_title(self.sel_item.name if self.sel_item else "", e.get("title")) or f"Aflevering {e['num']}"
            li = QListWidgetItem(f"{mark}{e['num']}.  {name}{dur}")
            li.setData(Qt.UserRole, (sn, e))
            if e.get("plot"):
                li.setToolTip(e["plot"][:400])
            self.episodes.addItem(li)

    def _last_episode(self):
        """Laatst bekeken aflevering van de geselecteerde serie: (seizoen, aflevering)."""
        best = None
        for url, v in self.main.s.get("vod_pos", {}).items():
            if v.get("kind") == "series" and str(v.get("item_id")) == str(self.sel_item.id):
                if not best or v.get("ts", 0) > best[2]:
                    best = (v.get("season"), v.get("episode_id"), v.get("ts", 0))
        return best

    def _update_buttons(self):
        i = self.sel_item
        if not i:
            return
        if self.kind == "movie":
            url = self.xt.movie_url(i.id, (self.sel_info or {}).get("ext") or i.ext)
            pos = self.main.s.get("vod_pos", {}).get(url, {}).get("pos", 0)
            self.d_play.setText(f"Verder kijken ({fmt_time(pos)})" if pos > 30 else "Afspelen")
            self.d_restart.setVisible(pos > 30)
        else:
            last = self._last_episode()
            self.d_play.setText("Verder kijken" if last else "Afspelen vanaf aflevering 1")
            self.d_restart.setVisible(False)

    # ------------------------------------------------------------------ afspelen
    def play_selected(self, from_start=False):
        i = self.sel_item
        if not i:
            return
        if self.kind == "movie":
            ext = (self.sel_info or {}).get("ext") or i.ext
            url = self.xt.movie_url(i.id, ext)
            self.main.play_vod(url, i.name, dict(kind="movie", item_id=i.id, poster=i.poster,
                                                 plot=(self.sel_info or {}).get("plot") or i.plot or "",
                                                 os_name=i.name, os_year=i.year or (self.sel_info or {}).get("year") or "",
                                                 os_tmdb=(self.sel_info or {}).get("tmdb") or ""),
                               from_start=from_start)
            return
        if not self.sel_info:
            return
        seasons = self.sel_info.get("seasons", {})
        last = self._last_episode()
        if last:
            for e in seasons.get(last[0], []):
                if str(e["id"]) == str(last[1]):
                    return self.play_episode((last[0], e))
        it = self.episodes.currentItem() or (self.episodes.item(0) if self.episodes.count() else None)
        if it:
            self.play_episode(it.data(Qt.UserRole))

    def play_episode(self, data, from_start=False):
        sn, e = data
        xt = self.xt
        flat = [(s, ep) for s, eps in self.sel_info.get("seasons", {}).items() for ep in eps]
        k = next((n for n, (s, ep) in enumerate(flat) if ep["id"] == e["id"]), 0)
        queue = [(xt.episode_url(ep["id"], ep["ext"]), self._ep_title(s, ep),
                  dict(kind="series", item_id=self.sel_item.id, season=s, episode_id=ep["id"],
                       poster=self.sel_item.poster, os_name=self.sel_item.name,
                       os_year=self.sel_item.year or self.sel_info.get("year") or "",
                       os_tmdb=self.sel_info.get("tmdb") or "", os_season=s, os_episode=ep.get("num") or 0,
                       plot=ep.get("plot") or self.sel_info.get("plot") or self.sel_item.plot or ""))
                 for s, ep in flat[k:]]
        url, title, meta = queue[0]
        self.main.play_vod(url, title, meta, queue=queue[1:], from_start=from_start)

    def _ep_title(self, s, ep):
        name = clean_ep_title(self.sel_item.name, ep.get("title"))
        return f"{self.sel_item.name} – S{s}E{ep['num']:02d}" + (f" · {name}" if name else "")
