"""ZoomTV - IPTV-kijker op basis van mpv (geen EVR), met Superzoom.

Starten:  start.bat   (of:  py zoomtv.py)
"""
import datetime as dt
import json
import re
import os
import uuid
import sys
import threading
import time

APP_NAME = "ZoomTV"
APP_VERSION = "7.9.1"
APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
# Bij ZoomTV.exe (PyInstaller) staan de DLL's en het icoon in de map _internal
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def _harden_dll_search():
    """Voorkomt R6034 / DLL-conflicten: laad DLL's alleen uit de app-map, Python en Windows,
    niet uit mappen van andere programma's die in de PATH staan."""
    original = os.environ.get("PATH", "")
    if sys.platform != "win32":
        os.environ["PATH"] = os.pathsep.join(dict.fromkeys([RES_DIR, APP_DIR])) + os.pathsep + original
        return
    import ctypes
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    keep_roots = [sysroot, os.path.dirname(sys.executable), sys.base_prefix, sys.prefix, APP_DIR, RES_DIR]
    keep_roots = [os.path.normcase(os.path.abspath(r)) for r in keep_roots if r]
    kept, dropped, suspects = [], [], []
    for p in original.split(os.pathsep):
        if not p.strip():
            continue
        np_ = os.path.normcase(os.path.abspath(os.path.expandvars(p.strip())))
        if any(np_ == r or np_.startswith(r + os.sep) for r in keep_roots):
            kept.append(p)
        else:
            dropped.append(p)
            for dll in ("msvcr90.dll", "msvcr80.dll", "msvcr100.dll", "vulkan-1.dll",
                        "d3dcompiler_47.dll", "libmpv-2.dll", "mpv-2.dll"):
                if os.path.exists(os.path.join(p, dll)):
                    suspects.append(os.path.join(p, dll))
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys([RES_DIR, APP_DIR] + kept))
    try:
        # LOAD_LIBRARY_SEARCH_DEFAULT_DIRS: app-map, System32 en via add_dll_directory toegevoegde mappen
        ctypes.windll.kernel32.SetDefaultDllDirectories(0x00001000)
    except Exception:
        pass
    # Ook elke map ín de app met DLL's (bijv. _internal\PySide6, _internal\shiboken6): nieuwere PySide6-versies
    # zetten hun Qt-DLL's daar en vonden ze voorheen via PATH ("DLL load failed while importing QtCore").
    dll_dirs = [RES_DIR, APP_DIR]
    if getattr(sys, "frozen", False):
        for root, dirs, files in os.walk(RES_DIR):
            if root.count(os.sep) - RES_DIR.count(os.sep) > 3:
                dirs[:] = []
                continue
            if any(f.lower().endswith((".dll", ".pyd")) for f in files):
                dll_dirs.append(root)
    for d_ in dict.fromkeys(dll_dirs):
        try:
            os.add_dll_directory(d_)
        except Exception:
            pass
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys(dll_dirs)) + os.pathsep + os.environ["PATH"]
    try:
        d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "ZoomTV")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "diagnose.txt"), "w", encoding="utf-8") as f:
            f.write("Genegeerde PATH-mappen:\n" + "\n".join("  " + x for x in dropped) + "\n\n")
            f.write("Mogelijke stoorzenders (DLL's die ZoomTV nu negeert):\n" +
                    ("\n".join("  " + x for x in suspects) or "  geen gevonden") + "\n")
    except OSError:
        pass


_harden_dll_search()

# Bouwcontrole (bouw_exe.ps1 start de nieuwe ZoomTV.exe zo één keer): lukt het laden van Qt en mpv?
if os.environ.get("ZOOMTV_BUILDCHECK"):
    try:
        from PySide6 import QtCore, QtGui, QtWidgets, QtNetwork  # noqa: F401
        import mpv  # noqa: F401
        sys.exit(0)
    except BaseException as _e:
        if isinstance(_e, SystemExit):
            raise
        try:
            with open(os.environ["ZOOMTV_BUILDCHECK"], "w", encoding="utf-8") as _f:
                _f.write(f"{type(_e).__name__}: {_e}")
        except OSError:
            pass
        sys.exit(3)

import hashlib
from collections import deque

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QSize, QUrl, QRectF, QByteArray, QRect, QEvent, QPoint
from PySide6.QtGui import (QAction, QKeySequence, QShortcut, QIcon, QPixmap, QPainter, QImage, QCursor, QActionGroup,
                           QFont, QColor)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (QGridLayout, QTabWidget, QScrollArea, QWidgetAction, QSlider, QAbstractItemView, QPlainTextEdit, QStackedWidget, QFrame, QToolButton, QProgressBar, QSizePolicy, 
    QApplication, QMainWindow, QWidget, QSplitter, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QLineEdit, QComboBox, QLabel, QMessageBox, QDialog, QFormLayout,
    QCheckBox, QSpinBox, QPushButton, QFileDialog, QDialogButtonBox, QMenu, QInputDialog,
)

import iptv_core as core
import display_modes as dmodes
from guide import GuideDialog, LiveStrip
from channellist import ChannelListView, ChannelDelegate, ChannelOverlay
import recorder as rec_mod
import ui_theme as T
import icons
from home import HomePage
from vod import VodPage, PosterLoader, fmt_time
from osd import ChannelBanner, VolumeOsd, StatusOsd, MiniGuide, LoadingCard, StreamInfoOsd
from controls import ControlBar, TopNav, ClickCatcher
from extras import ReminderPopup, GroupManager
from search import SearchDialog

from config import *  # noqa: F401,F403  (instellingen, lijsten, standaardwaarden)
from config import _group_prefix, _group_rest  # noqa: F401
from settings_ui import SideTabs, SettingsDialog  # noqa: F401


class Bridge(QObject):
    key = Signal(str)
    playlist_loaded = Signal(object, object, str)
    epg_loaded = Signal(object, str)
    short_epg_loaded = Signal()
    hz_done = Signal(bool, str, int, str)
    call = Signal(object)            # functie uitvoeren in de hoofdthread (vanuit een achtergrondtaak)


class LogoLoader(QObject):
    """Laadt zenderlogo's asynchroon, max. 12 tegelijk, met cache op schijf."""
    loaded = Signal(str)

    def __init__(self, parent, user_agent):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.ua = user_agent
        self.icons, self.big = {}, {}
        self.failed, self.pending = set(), set()
        self.queue, self.active = deque(), 0
        os.makedirs(LOGO_DIR, exist_ok=True)

    @staticmethod
    def _path(url):
        return os.path.join(LOGO_DIR, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".img")

    def icon(self, url):
        """Geeft het icoon als het al bekend is, anders None (en start het laden)."""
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

    def pixmap(self, url):
        return self.big.get(url)

    def _store(self, url, data):
        img = QImage()
        if not img.loadFromData(data) or img.isNull():
            self.failed.add(url)
            return False
        canvas = QPixmap(LOGO_SIZE)
        canvas.fill(Qt.transparent)
        scaled = img.scaled(LOGO_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(canvas)
        painter.drawImage((LOGO_SIZE.width() - scaled.width()) // 2,
                          (LOGO_SIZE.height() - scaled.height()) // 2, scaled)
        painter.end()
        icon = QIcon()
        icon.addPixmap(canvas, QIcon.Normal)
        icon.addPixmap(canvas, QIcon.Selected)  # geen blauwe tint bij geselecteerde zender
        self.icons[url] = icon
        self.big[url] = QPixmap.fromImage(img.scaled(QSize(120, 60), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        return True

    def _pump(self):
        while self.active < 12 and self.queue:
            url = self.queue.popleft()
            req = QNetworkRequest(QUrl(url))
            req.setRawHeader(b"User-Agent", self.ua.encode("utf-8", "ignore"))
            req.setTransferTimeout(15000)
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
                pass
            self.loaded.emit(url)
        else:
            self.failed.add(url)
        self._pump()

    def clear_queue(self):
        for url in self.queue:
            self.pending.discard(url)
        self.queue.clear()


class MenuOpacityFilter(QObject):
    """Rechtsklik- en knopmenu's krijgen dezelfde doorzichtigheid als de OSD's."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Polish and isinstance(obj, QMenu) and not obj.property("zt_soft"):
            # doorzichtige achtergrond, zodat de ronde hoeken en het verloop echt zacht zijn
            # (anders tekent Windows er een harde rechthoek met schaduw omheen)
            obj.setProperty("zt_soft", True)
            obj.setAttribute(Qt.WA_TranslucentBackground, True)
            obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        if e.type() == QEvent.Show and isinstance(obj, QMenu):
            try:
                obj.setWindowOpacity(max(0.35, min(1.0, float(self.main.s.get("osd_opacity", 1.0)))))
            except Exception:
                pass
        if e.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.main._user_act = time.time()          # voor het OLED-rustscherm
        if e.type() == QEvent.Wheel and isinstance(obj, QMenu) and not getattr(self, "_rewheel", False):
            # lange menu's (bijv. alle groepen): per scrolstap 3 regels i.p.v. 1
            self._rewheel = True
            try:
                for _ in range(2):
                    QApplication.sendEvent(obj, e)
            finally:
                self._rewheel = False
        if e.type() == QEvent.Hide and isinstance(obj, QMenu):
            self.main._menu_closed_at = time.time()     # de klik die een menu sluit is geen klik op het beeld
        if e.type() == QEvent.Show and isinstance(obj, (QMenu, QDialog)):
            # een menu of venster gaat open: muisaanwijzer meteen tonen (ook als hij net verborgen was)
            try:
                self.main.set_cursor_hidden(False)
                self.main._last_move = time.time()
            except Exception:
                pass
        return False


ui_qicon = T.ui_qicon


class KeypadFilter(QObject):
    """Ctrl + numpad 4/6/8/2 afvangen vóórdat Qt er een andere sneltoets van maakt
    (Qt verwart Num 6 met '6' en Ctrl+Num 2 met 'Ctrl+↓')."""
    MAP = {Qt.Key_4: "SZ-", Qt.Key_6: "SZ+", Qt.Key_8: "CROP+", Qt.Key_2: "CROP-",
           Qt.Key_Left: "SZ-", Qt.Key_Right: "SZ+", Qt.Key_Up: "CROP+", Qt.Key_Down: "CROP-"}

    def __init__(self, main):
        super().__init__(main)
        self.main = main

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.ShortcutOverride, QEvent.KeyPress):
            mods = e.modifiers()
            if (mods & Qt.KeypadModifier) and (mods & Qt.ControlModifier) and e.key() in self.MAP:
                if isinstance(QApplication.focusWidget(), (QLineEdit, QSpinBox, QComboBox)):
                    return False
                if t == QEvent.ShortcutOverride:
                    e.accept()               # geen sneltoets: lever als gewone toets af
                    return False
                self.main.handle_key(self.MAP[e.key()])   # ingedrukt houden = blijven verstellen
                return True
        return False


class GroupList(QListWidget):
    """Groepenkolom; biedt dezelfde methodes als de vroegere keuzelijst."""
    currentIndexChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.currentRowChanged.connect(self.currentIndexChanged)

    def currentIndex(self):
        return self.currentRow()

    def setCurrentIndex(self, i):
        self.setCurrentRow(i)

    def itemText(self, i):
        it = self.item(i)
        return it.data(Qt.UserRole) if it else ""

    def currentText(self):
        return self.itemText(self.currentRow())

    def findText(self, t):
        return next((i for i in range(self.count()) if self.itemText(i) == t), -1)

    def set_groups(self, names, counts, label=None):
        self.clear()
        for n in names:
            it = QListWidgetItem(f"{label(n) if label else n}" + (f"   ·  {counts[n]}" if counts.get(n) else ""))
            it.setData(Qt.UserRole, n)
            self.addItem(it)

    class _NoPopup:
        @staticmethod
        def isVisible():
            return False

    def view(self):
        return self._NoPopup


class VideoWidget(QWidget):
    QT_KEYS = {Qt.Key_Up: "UP", Qt.Key_Down: "DOWN", Qt.Key_Left: "LEFT", Qt.Key_Right: "RIGHT",
               Qt.Key_Return: "ENTER", Qt.Key_Enter: "ENTER"}

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setStyleSheet("background:black;")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 180)
        self.idle = True        # mpv speelt niets af -> wij tekenen het vlak zelf (anders oude resten op het scherm)

    def paintEvent(self, e):
        if not self.idle:
            return              # mpv tekent het beeld
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), Qt.black)
            f = QFont(self.font())
            f.setPointSizeF(max(14.0, self.height() / 14))
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 28))
            p.drawText(self.rect(), Qt.AlignCenter, "ZoomTV")
        finally:
            p.end()

    def keyPressEvent(self, e):
        name = self.QT_KEYS.get(e.key())
        if name:
            if e.modifiers() & Qt.ControlModifier and name in ("UP", "DOWN", "LEFT", "RIGHT"):
                name = "Ctrl+" + name
            self.main.handle_key(name)
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(150, self.main.update_superzoom)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.main.handle_key("MBTN_LEFT")
        elif e.button() == Qt.MiddleButton:
            self.main.handle_key("MBTN_MID")

    def mouseDoubleClickEvent(self, e):
        self.main.handle_key("MBTN_LEFT_DBL")

    def contextMenuEvent(self, e):
        self.main.show_context_menu(e.globalPos())

    def wheelEvent(self, e):
        self.main.handle_key("WHEEL_UP" if e.angleDelta().y() > 0 else "WHEEL_DOWN")


class MainWindow(QMainWindow):
    APP_VERSION = APP_VERSION
    def __init__(self, mpv_module):
        super().__init__()
        self.mpv = mpv_module
        self.s = load_settings()
        self.channels, self.epg = [], None
        self.current, self.previous = None, None
        self.want_play, self.last_start, self.retries = False, 0.0, 0
        self.zoom_mode, self.crop_gen, self._sz_a = 0, 0, None
        self.digits = ""
        self._startup_done = False
        self.osd_edit = False      # indeling aanpassen (OSD's verslepen) bezig
        self.shifted = False      # zelf teruggespoeld/gepauzeerd: dan niet meer "live"
        self.player = None
        self.xtream, self.short_epg = None, {}
        self.recs = self.s.setdefault("recordings", [])
        for r in self.recs:            # na een crash: lopende opnames opnieuw oppakken
            if r["status"] == "bezig":
                r["status"] = "gepland"
        self.rec_threads, self.live_rec, self.rec_dialog = {}, None, None
        self.bridge = Bridge()
        self.bridge.key.connect(self.handle_key)
        self.bridge.playlist_loaded.connect(self.on_playlist)
        self.bridge.epg_loaded.connect(self.on_epg)
        self.bridge.hz_done.connect(self._on_hz_done)
        self.bridge.call.connect(lambda fn: fn())
        self.bridge.short_epg_loaded.connect(self.update_info)

        self.setWindowTitle(APP_NAME)
        self.resize(1400, 820)
        self.logos = LogoLoader(self, self.s["user_agent"] or core.DEFAULT_UA)
        self.logos.loaded.connect(self.on_logo)
        blank = QPixmap(LOGO_SIZE)
        blank.fill(Qt.transparent)
        self.blank_icon = QIcon(blank)
        self.logo_timer = QTimer(self)
        self.logo_timer.setSingleShot(True)
        self.logo_timer.setInterval(120)
        self.logo_timer.timeout.connect(self.load_visible_logos)
        self._build_ui()
        self._build_menu()
        self._attach_menu()
        self.banner = ChannelBanner(self)
        self.vol_osd = VolumeOsd(self)
        self.status_osd = StatusOsd(self)
        self.info_osd = StreamInfoOsd(self)
        self.loading = LoadingCard(self)
        self.mini = MiniGuide(self)
        self.zoom_modes = ZOOM_MODES
        self.ctl = ControlBar(self)
        self.topnav = TopNav(self)
        self.catcher = ClickCatcher(self)
        self.layout_editor = None
        self._last_pos, self._last_move, self._cursor_hidden = None, time.time(), False
        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.setInterval(260)
        self.click_timer.timeout.connect(self.on_single_click)
        # Let op: op Windows kan het mpv-venster de focus pakken; ZoomTV telt dan als 'inactief'.
        # OSD's daarom NIET verbergen bij inactief (ze horen bij ons venster en verdwijnen vanzelf
        # achter andere programma's), alleen de muislaag weer tonen als we terugkomen.
        QApplication.instance().applicationStateChanged.connect(
            lambda st: st == Qt.ApplicationActive and self.player_mode and self.catcher.show_layer())
        self._build_shortcuts()
        self.menu_filter = MenuOpacityFilter(self)
        QApplication.instance().installEventFilter(self.menu_filter)
        self.keypad_filter = KeypadFilter(self)
        QApplication.instance().installEventFilter(self.keypad_filter)

        self.overlay = ChannelOverlay(self)
        self.setAcceptDrops(True)          # videobestand op het venster slepen = afspelen
        # OLED-rustscherm: gepauzeerd beeld na een paar minuten zwart
        from osd import BlankScreen
        self.blank = BlankScreen(self)
        self._user_act = time.time()
        self._paused_since = None
        self._blank_pos = None
        self.blank_timer = QTimer(self)
        self.blank_timer.setInterval(1000)
        self.blank_timer.timeout.connect(self.check_blank)
        self.blank_timer.start()
        # HDR-stand van de MSI-monitor volgen (via MSI Gaming Intelligence)
        self._msi_mtime = None
        self.msi_timer = QTimer(self)
        self.msi_timer.setInterval(4000)
        self.msi_timer.timeout.connect(self.follow_msi_hdr)
        self.msi_timer.start()
        self.edge_timer = QTimer(self)
        self.edge_timer.setInterval(120)
        self.edge_timer.timeout.connect(self.check_edge)
        self.edge_timer.start()           # ook in het venster: balk over het kleine beeld
        self.digit_timer = QTimer(self)
        self.digit_timer.setSingleShot(True)
        self.digit_timer.setInterval(1500)
        self.digit_timer.timeout.connect(self.commit_digits)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(1000)
        self.poll_timer.timeout.connect(self.poll)
        self.auto_timer = QTimer(self)
        self.auto_timer.setInterval(10 * 60 * 1000)
        self.auto_timer.timeout.connect(self.auto_update)
        self.auto_timer.start()
        self.epg_timer = QTimer(self)
        self.epg_timer.setInterval(30000)
        self.epg_timer.timeout.connect(self.update_info)
        self.epg_timer.timeout.connect(lambda: self.list.viewport().update())
        self.sleep, self._slept = None, False          # slaaptimer
        self.sleep_timer = QTimer(self)
        self.sleep_timer.setInterval(1000)
        self.sleep_timer.timeout.connect(self._sleep_tick)

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        self.tech = QLabel("")
        self.tech.setObjectName("Muted")
        self.posters = PosterLoader(self, os.path.join(SETTINGS_DIR, "posters"),
                                    user_agent=self.s["user_agent"] or core.DEFAULT_UA)
        central = QWidget()
        central.setObjectName("Central")
        ch = QHBoxLayout(central)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(0)
        self.sidebar = self._build_sidebar()
        ch.addWidget(self.sidebar)
        content = QWidget()
        cv = QVBoxLayout(content)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        ch.addWidget(content, 1)
        self.topbar = self._build_topbar()
        cv.addWidget(self.topbar)
        self.stack = QStackedWidget()
        cv.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        # ---- Live TV: groepen | zenders | preview + info
        self.split = QSplitter(Qt.Horizontal)
        self.split.setHandleWidth(8)
        self.split.setChildrenCollapsible(False)
        gcol = QWidget()
        gv = QVBoxLayout(gcol)
        gv.setContentsMargins(10, 10, 0, 10)
        t = QLabel("GROEPEN")
        t.setObjectName("ColTitle")
        self.group = GroupList()
        self.group.currentIndexChanged.connect(self.refresh_list)
        self.group.currentIndexChanged.connect(self._sync_overlay_group)
        self.group.currentIndexChanged.connect(self._update_group_head)
        self.group.setContextMenuPolicy(Qt.CustomContextMenu)
        self.group.customContextMenuRequested.connect(self.group_menu)
        gv.addWidget(t)
        gv.addWidget(self.group)
        self.groups_col = gcol

        side = QWidget()
        v = QVBoxLayout(side)
        v.setContentsMargins(4, 10, 4, 10)
        t2 = QLabel("ZENDERS")
        t2.setObjectName("ColTitle")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoek zender…   (Ctrl+F = overal zoeken)")
        self.search.addAction(icons.icon("search", T.MUTED, 18), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_list)
        self.list = ChannelListView(self)
        self.list.setUniformItemSizes(True)
        self.list.setIconSize(LOGO_SIZE if self.s["show_logos"] else QSize(0, 0))
        self.fav_set = set(self.s["favorites"])
        self.list.setItemDelegate(ChannelDelegate(self))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(26)
        self.list.verticalScrollBar().valueChanged.connect(lambda _: self.logo_timer.start())
        self.list.itemClicked.connect(self.on_item)
        self.list.itemActivated.connect(self.on_item_activated)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.list_menu)
        gh = QWidget()
        gh.setObjectName("GroupHead")
        ghl = QHBoxLayout(gh)
        ghl.setContentsMargins(0, 0, 0, 0)
        ghl.setSpacing(2)
        prev_g = QPushButton("‹")
        prev_g.setToolTip("Vorige groep")
        prev_g.clicked.connect(lambda: self.step_group(-1))
        self.group_btn = QPushButton("Groep: Alle zenders")
        self.group_btn.setObjectName("GroupName")
        self.group_btn.setCursor(Qt.PointingHandCursor)
        self.group_btn.setToolTip("Klik om een groep te kiezen")
        self.group_btn.clicked.connect(self.choose_group_popup)
        next_g = QPushButton("›")
        next_g.setToolTip("Volgende groep")
        next_g.clicked.connect(lambda: self.step_group(1))
        for b in (prev_g, next_g):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedWidth(34)
        ghl.addWidget(prev_g)
        ghl.addWidget(self.group_btn, 1)
        ghl.addWidget(next_g)
        self.group_head = gh
        t2.hide()
        v.addWidget(gh)
        v.addWidget(self.search)
        v.addWidget(self.list)
        self.side = side

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(4, 10, 10, 10)
        rv.setSpacing(10)
        self.video = VideoWidget(self)
        self.video.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.info_bar = self._build_info_panel()
        # Flexibele indeling (Instellingen > Uiterlijk > Indeling aanpassen…): volgorde van de kolommen
        # (beeld / groepen / zenders) en wat er onder het beeld staat (gidsstrook / infovak / niets).
        self.strip = LiveStrip(self)
        self.vsplit = QSplitter(Qt.Vertical)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setHandleWidth(8)
        self.vsplit.addWidget(self.video)
        self.vsplit.addWidget(self.strip)
        self.vsplit.addWidget(self.info_bar)
        self.vsplit.setStretchFactor(0, 3)
        rv.addWidget(self.vsplit)
        self.right_col = right
        self._right_layout = rv
        for w in (right, gcol, side):
            self.split.addWidget(w)
        self.apply_live_layout(initial=True)

        self.home = HomePage(self)
        self.films = VodPage(self, "movie")
        self.series = VodPage(self, "series")
        self.recs_page = rec_mod.RecordingsDialog(self, embedded=True)
        import media as media_mod             # Mijn media: films en series van de eigen pc
        self.media_lib, self.mfilms, self.mseries = media_mod.make_pages(self)
        self.media_page = media_mod.make_hub(self, self.mfilms, self.mseries)
        self.pages = {"home": self.home, "live": self.split, "movies": self.films,
                      "series": self.series, "media": self.media_page, "recs": self.recs_page}
        for w in self.pages.values():
            self.stack.addWidget(w)
        self.player_mode = False
        self.vod, self.vod_queue = None, []

        self.account = QLabel("")
        self.account.setObjectName("Muted")
        self.rec_label = QLabel("")
        self.rec_label.setStyleSheet(f"color:{T.RED}; font-weight:bold; padding:0 10px;")
        self.statusBar().setSizeGripEnabled(False)

    # ------------------------------------------------------------ zijbalk (MYTV-hoofdmenu)
    # ------------------------------------------------------------ flexibele indeling Live TV
    LIVE_PRESETS = {
        "gids": (["video", "groups", "channels"], "gids"),
        "klassiek": (["groups", "channels", "video"], "info"),
    }

    def live_order(self):
        order = [k for k in (self.s.get("live_order") or []) if k in ("video", "groups", "channels")]
        if sorted(order) != ["channels", "groups", "video"]:
            order = list(self.LIVE_PRESETS.get(self.s.get("live_layout") or "gids", self.LIVE_PRESETS["gids"])[0])
        return order

    def live_bottom(self):
        b = self.s.get("live_bottom")
        if b not in ("gids", "info", "geen"):
            b = self.LIVE_PRESETS.get(self.s.get("live_layout") or "gids", self.LIVE_PRESETS["gids"])[1]
        return b

    def _split_key(self):
        return "splitter_" + "-".join(self.live_order())

    def apply_live_layout(self, initial=False):
        """Kolommen in de gekozen volgorde zetten en het juiste vak onder het beeld tonen (zonder herstart)."""
        if not initial and hasattr(self, "split"):
            self.s[getattr(self, "_cur_split_key", self._split_key())] = self.split.sizes()
        order = self.live_order()
        widgets = {"video": self.right_col, "groups": self.groups_col, "channels": self.side}
        pos = 0
        for key in order:
            w = widgets[key]
            if key == "channels" and getattr(self, "player_mode", False):
                continue                                   # zenderlijst zit nu in de overlay
            self.split.insertWidget(pos, w)
            pos += 1
        vi = self.split.indexOf(self.right_col)
        for k in range(self.split.count()):
            self.split.setStretchFactor(k, 1 if k == vi else 0)
        cols = bool(self.s.get("groups_column", False))
        self.groups_col.setVisible(cols and not getattr(self, "player_mode", False))
        self.group_head.setVisible(not cols)
        bottom = self.live_bottom()
        self.live_extra = {"gids": self.strip, "info": self.info_bar}.get(bottom)
        if not getattr(self, "player_mode", False):
            self.strip.setVisible(bottom == "gids")
            self.info_bar.setVisible(bottom == "info")
        self._cur_split_key = self._split_key()
        saved = self.s.get(self._cur_split_key)
        if saved and len(saved) == self.split.count() and sum(saved) > 0:
            self.split.setSizes(saved)
        else:
            sizes = {"video": 1300, "groups": 250, "channels": 560}
            self.split.setSizes([sizes[k] for k in order if not (k == "channels" and getattr(self, "player_mode", False))])
        if bottom == "gids":
            self.vsplit.setSizes([620, 380, 0])
            QTimer.singleShot(0, lambda: self.strip.refresh(follow=True))
        elif bottom == "info":
            self.vsplit.setSizes([600, 0, 400])

    def edit_live_layout(self):
        """Venster: kolommen in volgorde slepen, groepenkolom aan/uit, wat er onder het beeld staat."""
        from PySide6.QtWidgets import QAbstractItemView, QRadioButton, QButtonGroup
        d = QDialog(self)
        d.setWindowTitle("Indeling Live TV")
        T.fit_to_screen(d, 520, 520)
        v = QVBoxLayout(d)
        lab = QLabel("Sleep de onderdelen in de volgorde van links naar rechts. Alles wordt meteen toegepast.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        names = {"video": "Beeld", "groups": "Groepen (kolom)", "channels": "Zenderlijst"}
        lst = QListWidget()
        lst.setDragDropMode(QAbstractItemView.InternalMove)
        lst.setDefaultDropAction(Qt.MoveAction)
        for k in self.live_order():
            it = QListWidgetItem(("⠿   " + names[k]))
            it.setData(Qt.UserRole, k)
            lst.addItem(it)
        lst.setFixedHeight(130)
        v.addWidget(lst)
        cols = QCheckBox("Groepen als aparte kolom (anders: uitklaplijst boven de zenders)")
        cols.setChecked(bool(self.s.get("groups_column", False)))
        v.addWidget(cols)
        t = QLabel("ONDER HET BEELD")
        t.setObjectName("ColTitle")
        v.addWidget(t)
        grp = QButtonGroup(d)
        opts = (("gids", "TV-gids van de gekozen groep"), ("info", "Programma-informatie van de zender"),
                ("geen", "Niets (beeld zo groot mogelijk)"))
        for key, txt in opts:
            rb = QRadioButton(txt)
            rb.setProperty("key", key)
            rb.setChecked(key == self.live_bottom())
            grp.addButton(rb)
            v.addWidget(rb)
        presets = QHBoxLayout()
        for key, txt in (("gids", "Standaard: beeld + gids"), ("klassiek", "Klassiek")):
            b = QPushButton(txt)
            b.clicked.connect(lambda _=False, k=key: set_preset(k))
            presets.addWidget(b)
        presets.addStretch(1)
        v.addLayout(presets)
        v.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)

        def apply(*_a):
            self.s["live_order"] = [lst.item(r).data(Qt.UserRole) for r in range(lst.count())]
            self.s["groups_column"] = cols.isChecked()
            chk = grp.checkedButton()
            self.s["live_bottom"] = chk.property("key") if chk else "gids"
            self.apply_live_layout()
            self.refresh_groups()
            save_settings(self.s)

        def set_preset(key):
            order, bottom = self.LIVE_PRESETS[key]
            lst.clear()
            for k in order:
                it = QListWidgetItem("⠿   " + names[k])
                it.setData(Qt.UserRole, k)
                lst.addItem(it)
            for b in grp.buttons():
                b.setChecked(b.property("key") == bottom)
            apply()
        lst.model().rowsMoved.connect(apply)
        cols.toggled.connect(apply)
        grp.buttonClicked.connect(apply)
        if self.page_key() != "live":
            self.go("live")
        d.exec()

    def _build_sidebar(self):
        bar = QFrame()
        bar.setObjectName("SideBar")
        bar.setFixedWidth(214)
        v = QVBoxLayout(bar)
        v.setContentsMargins(0, 0, 0, 14)
        v.setSpacing(2)
        logo = QLabel("zoom<b>TV</b>")
        logo.setObjectName("Logo")
        logo.setAlignment(Qt.AlignCenter)
        v.addWidget(logo, 0, Qt.AlignLeft)
        self.nav = {}
        items = [("home", "home", "Home"), ("live", "tv", "Live TV"), ("movies", "film", "Films"),
                 ("series", "series", "Series"), ("media", "folder", "Mijn media"), ("recs", "rec", "Opnames"),
                 (None, "guide", "TV-gids"),
                 (None, "search", "Zoeken"), (None, "settings", "Instellingen")]
        actions = {"guide": self.open_guide, "search": lambda: self.open_search(), "settings": self.open_settings}
        for key, icon, label in items:
            b = QPushButton(f"  {label}")
            b.setIcon(ui_qicon(icon))
            b.setIconSize(QSize(22, 22))
            b.setCursor(Qt.PointingHandCursor)
            if key:
                b.setCheckable(True)
                b.clicked.connect(lambda _=False, k=key: self.go(k))
                self.nav[key] = b
            else:
                b.clicked.connect(actions[icon])
            v.addWidget(b)
        v.addStretch(1)
        q = QPushButton("  Afsluiten")          # sluit ZoomTV af ('Stoppen' leek op 'afspelen stoppen')
        q.setIcon(ui_qicon("quit"))
        q.setIconSize(QSize(22, 22))
        q.setObjectName("SideQuit")
        q.setCursor(Qt.PointingHandCursor)
        q.setToolTip("ZoomTV afsluiten")
        q.clicked.connect(self.quit_app)
        v.addWidget(q)
        q.hide()          # dubbel met het kruisje op de titelbalk en ☰ > ZoomTV > Afsluiten
        return bar

    def step_group(self, d):
        n = self.group.count()
        if n:
            self.group.setCurrentIndex((self.group.currentIndex() + d) % n)

    def choose_group_popup(self):
        m = QMenu(self)
        m.setStyleSheet("QMenu { menu-scrollable: 1; }")
        for i in range(self.group.count()):
            it = self.group.item(i)
            a = m.addAction(it.text(), lambda i=i: self.group.setCurrentIndex(i))
            a.setCheckable(True)
            a.setChecked(i == self.group.currentIndex())
        m.exec(self.group_btn.mapToGlobal(self.group_btn.rect().bottomLeft()))

    def _update_group_head(self, i=None):
        i = self.group.currentIndex() if i is None else i
        it = self.group.item(i) if i is not None and i >= 0 else None
        if it is None:
            self.group_btn.setText("Groep: –")
            return
        name = self.group_label(self.group.itemText(i))
        txt = it.text()
        cnt = txt.split("·")[-1].strip() if "·" in txt else ""
        self.group_btn.setText(f"Groep:  {name}" + (f"  ({cnt})" if cnt else ""))

    def _build_topbar(self):
        bar = QFrame()
        bar.setObjectName("TopBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 12, 0)
        h.setSpacing(0)
        bar.setFixedHeight(54)
        self.page_title = QLabel("Home")
        self.page_title.setObjectName("PageTitle")
        h.addWidget(self.page_title)
        h.addStretch(1)
        self.rec_top = QLabel("")
        self.rec_top.setStyleSheet(f"color:{T.RED}; font-weight:bold; padding:0 14px;")
        h.addWidget(self.rec_top)
        self.acc_btn = QToolButton()
        self.acc_btn.setIcon(icons.icon("user", T.TEXT, 18))
        self.acc_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.acc_btn.setCursor(Qt.PointingHandCursor)
        self.acc_btn.setPopupMode(QToolButton.InstantPopup)
        self.acc_btn.setToolTip("Ander account kiezen")
        self.acc_btn.setStyleSheet("QToolButton{border:none; padding:0 10px;} QToolButton::menu-indicator{image:none;}")
        self.acc_menu = QMenu(self.acc_btn)
        self.acc_menu.aboutToShow.connect(self._fill_account_menu)
        self.acc_btn.setMenu(self.acc_menu)
        h.addWidget(self.acc_btn)
        self.acc_top = QLabel("")             # accountstatus: staat nu in het accountmenu (rustiger balk)
        self.acc_top.setObjectName("Muted")
        self.clock = QLabel("")
        self.clock.setObjectName("Clock")
        h.addSpacing(16)
        h.addWidget(self.clock)
        from controls import IconButton
        self.winfs_btn = IconButton("zoom", "#ffffff")
        self.winfs_btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.winfs_btn.set_icon_size(22)
        self.winfs_btn.setToolTip("Programma volledig scherm / venster (F11)")
        self.winfs_btn.setCursor(Qt.PointingHandCursor)
        self.winfs_btn.setStyleSheet("QToolButton { font-size:15pt; padding:4px 12px; border:none; background:transparent; }"
                                     "QToolButton:hover { background:rgba(255,255,255,40); border-radius:6px; }")
        self.winfs_btn.clicked.connect(self.toggle_window_fs)
        quit_btn = IconButton("quit", "#ffffff")
        quit_btn.setObjectName("quit")
        quit_btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
        quit_btn.set_icon_size(22)
        quit_btn.setToolTip("ZoomTV afsluiten")
        quit_btn.setCursor(Qt.PointingHandCursor)
        quit_btn.setStyleSheet(f"QToolButton {{ font-size:15pt; padding:4px 12px; border:none; background:transparent; }}"
                               f"QToolButton:hover {{ background:{T.RED}; color:white; border-radius:6px; }}")
        quit_btn.clicked.connect(self.quit_app)
        self.menu_btn = IconButton("menu", "#ffffff")
        self.menu_btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.menu_btn.set_icon_size(22)
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.setStyleSheet("QToolButton { padding:4px 12px; border:none; background:transparent; }"
                                    "QToolButton:hover { background:rgba(255,255,255,40); border-radius:6px; }"
                                    "QToolButton::menu-indicator { image:none; }")
        self.menu_btn.setToolTip("Menu")
        h.addWidget(self.menu_btn)
        h.addWidget(self.winfs_btn)
        quit_btn.hide()                        # afsluiten staat al onderaan in de zijbalk (niet dubbel)
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(10000)
        self.clock_timer.timeout.connect(self._tick_clock)
        self.clock_timer.start()
        QTimer.singleShot(0, self._tick_clock)
        return bar

    def _tick_clock(self):
        n = dt.datetime.now()
        dagen = ["ma", "di", "wo", "do", "vr", "za", "zo"]
        maanden = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]
        self.clock.setText(f"{n:%H:%M}  •  {dagen[n.weekday()]} {n.day} {maanden[n.month - 1]}")

    def _build_info_panel(self):
        panel = QFrame()
        panel.setObjectName("InfoPanel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(6)
        head = QHBoxLayout()
        self.info_logo = QLabel()
        self.info_logo.setFixedSize(120, 60)
        self.info_logo.setAlignment(Qt.AlignCenter)
        self.info_logo.hide()
        self.info_chan = QLabel("")
        self.info_chan.setObjectName("InfoChannel")
        head.addWidget(self.info_logo)
        head.addWidget(self.info_chan, 1)
        head.addWidget(self.tech, 0, Qt.AlignRight | Qt.AlignTop)
        v.addLayout(head)
        self.info = QLabel("Kies een zender in de lijst.\nNog een klik, Enter of dubbelklik op het beeld = volledig beeld.")
        self.info.setObjectName("InfoNow")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        prow = QHBoxLayout()
        self.info_time = QLabel("")
        self.info_time.setObjectName("InfoTime")
        self.info_prog = QProgressBar()
        self.info_prog.setTextVisible(False)
        self.info_prog.setRange(0, 1000)
        prow.addWidget(self.info_time)
        prow.addWidget(self.info_prog, 1)
        v.addLayout(prow)
        self.info_desc = QLabel("")
        self.info_desc.setObjectName("InfoDesc")
        self.info_desc.setWordWrap(True)
        self.info_desc.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        v.addWidget(self.info_desc)
        t = QLabel("DAARNA")
        t.setObjectName("ColTitle")
        v.addWidget(t)
        self.info_next = QListWidget()
        self.info_next.setFocusPolicy(Qt.NoFocus)
        self.info_next.setSelectionMode(QAbstractItemView.NoSelection)
        self.info_next.setStyleSheet(f"QListWidget {{ background:transparent; padding:0; }} QListWidget::item {{ padding:3px 2px; }}")
        v.addWidget(self.info_next, 1)
        self._next_title = t
        # lege stand: alleen de uitleg, geen lege balk en geen losse kop 'DAARNA'
        self.info_prog.hide()
        t.hide()
        self.info_next.hide()
        return panel

    # ------------------------------------------------------------ navigatie
    def go(self, key):
        if self.player_mode:
            self.exit_player()
        w = self.pages.get(key)
        if w is None:
            return
        self.stack.setCurrentWidget(w)
        if key != "live":
            self.hide_osds()
        for k, b in self.nav.items():
            b.setChecked(k == key)
        self.page_title.setText({"home": "Home", "live": "Live TV", "movies": "Films", "series": "Series",
                                 "media": "Mijn media", "recs": "Opnames"}.get(key, ""))
        if key == "live":
            self.list.setFocus()

    def page_key(self):
        w = self.stack.currentWidget()
        return next((k for k, p in self.pages.items() if p is w), "home")

    def _build_menu(self):
        mb = self.menuBar()
        m = self.menu_file = mb.addMenu("&Bestand")
        self._act(m, "Playlist openen (URL)…", self.open_url, "Ctrl+O")
        self._act(m, "Playlist openen (bestand)…", self.open_file, "Ctrl+Shift+O")
        self._act(m, "Videobestand afspelen…", self.open_media_file)
        self._act(m, "Xtream Codes-account…", self.open_settings, "Ctrl+K")
        self._act(m, "Zenders en TV-gids verversen", self.reload_all, "F5")
        m.addSeparator()
        self._act(m, "Instellingen…", self.open_settings, "Ctrl+,")
        m.addSeparator()
        self._act(m, "Back-up maken…", self.do_backup)
        self._act(m, "Back-up terugzetten…", self.do_restore)
        m.addSeparator()
        self._act(m, "Afsluiten", self.close, "Alt+F4")
        b = self.menu_view = mb.addMenu("&Beeld")
        T.menu_header(b, "Kijken")
        self._act(b, "TV-gids  (G)", self.open_guide)
        self._act(b, "Zoeken: zenders, TV-gids, films en series…", self.open_search, "Ctrl+F")
        self._act(b, "Groepen beheren…", self.manage_groups)
        self._act(b, "Volledig beeld (kijkmodus)  (F / dubbelklik)", self.toggle_fullscreen)
        self._act(b, "Venster volledig scherm  (F11)", self.toggle_window_fs)
        T.menu_header(b, "Uiterlijk")
        self._act(b, "Indeling aanpassen (slepen)…", self.edit_layout)
        self._act(b, "Knoppen in de balk…", self.edit_bar_buttons)
        lg = self._act(b, "Zenderlogo's tonen", lambda: None)
        lg.setCheckable(True)
        lg.setChecked(self.s["show_logos"])
        lg.toggled.connect(self.toggle_logos)
        T.menu_header(b, "Zoom")
        self._act(b, "Volgende zoomstand  (Z)", self.next_zoom)
        for i, name in enumerate(ZOOM_MODES):
            self._act(b, f"   {name}", lambda i=i: self.set_zoom(i, remember=True))
        self._act(b, "Inzoomen  (+)", lambda: self.manual_zoom(ZOOM_STEP))
        self._act(b, "Uitzoomen  (−)", lambda: self.manual_zoom(-ZOOM_STEP))
        self._act(b, "Zoom resetten  (R)", self.reset_manual)
        self._act(b, "Deinterlacing wisselen: auto → aan → uit  (D)", self.cycle_deint)
        r = self.menu_rec = mb.addMenu("&Opnemen")
        self._act(r, "● Opnemen wat je kijkt / stoppen  (O)", self.record_now)
        self._act(r, "Huidig programma opnemen (tot het einde)", self.record_current_programme)
        self._act(r, "Opnames plannen (gids, 7 dagen vooruit)…", self.open_planner)
        self._act(r, "Opname met eigen tijden…", self.schedule_dialog)
        r.addSeparator()
        self._act(r, "Opnames en planning…  (P)", self.open_recordings)
        a = self.menu_audio = mb.addMenu("&Geluid")
        self._act(a, "Audiospoor wisselen  (A)", self.next_audio)
        self._act(a, "Ondertitels wisselen  (S)", lambda: self.cycle("sid", "Ondertitels"))
        self._act(a, "Dempen  (M)", self.toggle_mute)
        h = self.menu_help = mb.addMenu("&Help")
        mb.hide()
        self._act(h, "Sneltoetsen", self.show_keys, "F1")
        h.addSeparator()
        self._act(h, "Controleer mijn systeem…", self.open_selftest)
        self._act(h, "Diagnose kopiëren", self.copy_diagnosis)
        self._act(h, "Foutenlogboek openen", self.open_error_log)
        self._act(h, f"Over ZoomTV {APP_VERSION}", self.show_about)

    def _attach_menu(self):
        # ☰ toont hetzelfde (gegroepeerde) menu als de rechtermuisknop. De klassieke menubalk blijft
        # verborgen bestaan: daar hangen de sneltoetsen (Ctrl+F, F5, Ctrl+K, …) aan.
        self.menu_btn.clicked.connect(self.show_main_menu)

    def _act(self, menu, text, fn, key=None):
        act = QAction(text, self)
        if key:
            act.setShortcut(QKeySequence(key))
        act.triggered.connect(fn)
        menu.addAction(act)
        self.addAction(act)  # blijft werken als menubalk verborgen is (fullscreen)
        return act

    def _build_shortcuts(self):
        mapping = {"F": "f", "F11": "F11", "Esc": "ESC", "N": "n", "Home": "HOME", "Z": "z", "+": "+", "=": "+", "-": "-",
                   "R": "r", "M": "m", "G": "g", "L": "l", "O": "o", "P": "p", "T": "t", "E": "e", "Space": "SPACE", "PgUp": "PGUP", "PgDown": "PGDWN",
                   "I": "i", "A": "a", "S": "s", "D": "d", "Backspace": "BS", "Ctrl+D": "Ctrl+d", "Ctrl+A": "Ctrl+a",
                   "Ctrl+Up": "Ctrl+UP", "Ctrl+Down": "Ctrl+DOWN", "Ctrl+Left": "Ctrl+LEFT",
                   "Ctrl+Right": "Ctrl+RIGHT", "[": "[", "]": "]", "Shift+Left": "Shift+LEFT", "Shift+Right": "Shift+RIGHT", "End": "END",
 "Alt+Up": "Alt+UP", "Alt+Down": "Alt+DOWN", **{str(i): str(i) for i in range(10)}}
        for seq, name in mapping.items():
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(lambda n=name: self.handle_key(n))

    # ------------------------------------------------------------ mpv
    def init_player(self):
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        try:   # logboek van de vorige keer bewaren (na vastlopen + herstart was het anders kwijt)
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 0:
                os.replace(LOG_FILE, LOG_FILE + ".vorige")
        except Exception:
            pass
        kw = dict(wid=str(int(self.video.winId())), vo="gpu-next,gpu",
                  input_default_bindings=False, input_vo_keyboard=True, osc=False,
                  idle=True, keep_open=False, log_file=LOG_FILE,
                  load_scripts=False, ytdl=False)   # geen ingebouwde mpv-scripts (YouTube/OSC) nodig
        kw.update(self._builtin_script_off())
        if sys.platform == "win32":
            kw["gpu_api"] = "d3d11"
            iv, _fps = self._present_plan()
            if iv > 1:
                kw["d3d11_sync_interval"] = iv
            # LET OP (dec 2026, gemeten op 360 Hz-hoofdscherm + 240 Hz-tweede scherm): met flip model haperde het
            # tweede scherm in een vast ritme (elke 0,73 s) en liepen beeld en geluid uit elkaar, ook zonder
            # VSR, AI-shader en Superzoom. Zonder flip model niet.
            # Zonder flip model laat Windows (DWM) onze OSD-vensters altijd netjes boven het beeld zien,
            # ook in volledig scherm (met flip model kan Windows ze 'overslaan').
            # Daarom: altijd zonder flip starten; alleen bij HDR-beeld schakelt _flip_tick over (en daarna terug).
            kw["d3d11_flip"] = False
        try:
            self.player = self.mpv.MPV(**kw)
        except Exception:
            kw.pop("d3d11_flip", None)          # oudere libmpv zonder deze optie
            kw.pop("d3d11_sync_interval", None)
            try:
                self.player = self.mpv.MPV(**kw)
            except Exception:
                kw.pop("log_file", None)
                self.player = self.mpv.MPV(**kw)
        self.player = CachedPlayer(self.player)
        self._sync_iv = kw.get("d3d11_sync_interval", 1)
        self._flip_on = bool(kw.get("d3d11_flip"))
        self._flip_busy = None
        self._set_fps_override()
        try:
            self.windowHandle().screenChanged.connect(lambda *_: QTimer.singleShot(800, self.update_present))
        except Exception:
            pass
        for k, val in HQ_OPTIONS:
            try:
                self.player[k] = val
            except Exception:
                pass
        self.set_deint(self.s.get("deint", "auto"), quiet=True)
        self.apply_settings()
        try:
            self.player["volume"] = int(self.s["volume"])
        except Exception:
            pass
        for key in MPV_KEYS:
            name = MPV_ALIAS.get(key, key)

            def cb(state, *_a, n=name):
                if state and state[0] in "dp":
                    self.bridge.key.emit(n)
            try:
                self.player.register_key_binding(key, cb, mode="force")
            except Exception:
                pass
        self.poll_timer.start()
        self.epg_timer.start()
        self.rec_timer = QTimer(self)
        self.rec_timer.setInterval(5000)
        self.rec_timer.timeout.connect(self.scheduler_tick)
        self.rec_timer.start()
        QTimer.singleShot(4000, self.scheduler_tick)
        self.update_account_button()
        self.load_playlist()
        try:
            self.init_tray()
        except Exception:
            self.tray = None
        self.remote = None
        self.apply_remote(quiet=True)
        try:
            from updater import Updater
            self.updater = Updater(self, APP_VERSION, bool(getattr(sys, "frozen", False)))
            QTimer.singleShot(45000, lambda: self.updater.check())      # rustig na het opstarten
        except Exception:
            self.updater = None

    # mpv laadt standaard een aantal ingebouwde Lua-scripts (stats, console, auto-profiles, select, ...).
    # ZoomTV gebruikt die niet. Lua-fouten daarin geven op Windows een 'exception 0xe24c4a02' die de
    # crash-logger telkens opving - en het steeds opnieuw uitschrijven van alle threads kon zelf een
    # echte crash veroorzaken (vooral bij snel zappen met de gids open). Dus: uit, voor zover deze mpv ze kent.
    BUILTIN_SCRIPTS = ("load_stats_overlay", "load_console", "load_auto_profiles", "load_select",
                       "load_commands", "load_positioning", "load_context_menu", "load_osd_console")

    def _builtin_script_off(self):
        probe, known = None, set()
        try:
            probe = self.mpv.MPV(vo="null", ao="null", idle=True, load_scripts=False, ytdl=False, osc=False)
            known = {str(o).replace("-", "_") for o in (probe._get_property("options") or [])}
        except Exception:
            known = set()
        finally:
            try:
                probe.terminate()
            except Exception:
                pass
        return {k: False for k in self.BUILTIN_SCRIPTS if k in known}

    def prop(self, name):
        """Lees een mpv-*property* (actuele status). Let op: player["x"] leest een *optie*."""
        try:
            ok, v = self.player.cached(name)
            if ok:
                return v
            return self.player._get_property(name, self.mpv.lazy_decoder)
        except Exception:
            return None

    def apply_settings(self):
        p, s = self.player, self.s
        if not p:
            return
        mode = s.get("hwdec_mode") or ("auto-safe" if s.get("hwdec", True) else "no")
        codecs = s.get("hw_codecs") or ",".join(k for k, _ in HW_CODECS)
        if codecs == "none":
            mode = "no"
        if s.get("rtx_vsr") and mode in ("auto-safe", "auto", "nvdec", "nvdec-copy") and sys.platform == "win32":
            mode = "d3d11va"            # RTX VSR werkt via de D3D11-videoprocessor: beeld moet D3D11 zijn
        opts = {
            "hwdec": mode,
            "hwdec-codecs": codecs if codecs != "none" else "all",
            "video-output-levels": s.get("output_levels") or "auto",
            "vd-lavc-threads": str(int(s.get("sw_threads", 0) or 0)),
            **QUALITY.get(s.get("quality", "hoog"), QUALITY["hoog"])[1],
            "audio-spdif": self.SPDIF_FOR.get(self.audio_mode(), ""),
            "audio-device": s.get("audio_device") or "auto",
            "audio-channels": s.get("audio_out") or "auto-safe",
            "alang": s.get("alang") or "",
            "interpolation": "yes" if s["interpolation"] else "no",
            "cache-secs": str(max(2, int(s["buffer"]))),
            "demuxer-readahead-secs": str(max(2, int(s["buffer"]))),
            # Startbuffer: pas beginnen (en na een hapering pas verdergaan) als er zoveel seconden binnen is.
            # Zonder dit speelt een live-zender met maar ~0,3 s voorraad: elke kleine netwerkhik = hapering.
            "cache-pause-initial": "yes" if int(s.get("prebuffer", 2) or 0) > 0 else "no",
            "cache-pause-wait": str(max(1, int(s.get("prebuffer", 2) or 1))),
            "user-agent": s["user_agent"] or core.DEFAULT_UA,
            "tone-mapping": s.get("tone_mapping") or "auto",
            "af": self.audio_filters(),
            "audio-exclusive": "yes" if s.get("audio_exclusive") else "no",
            **self.sub_options(),
        }
        for k, v in opts.items():
            try:
                p[k] = v
            except Exception:
                pass
        dev = s.get("audio_device") or "auto"
        if (s.get("audio_recent") or [None])[0] != dev:
            s["audio_recent"] = [dev] + [d for d in s.get("audio_recent", []) if d != dev][:5]
        self._pt_checked = None
        self._hdr_peak_set = None        # helderheid opnieuw zetten; de HDR-doorgifte zelf alleen als die verandert
        self._perf_light = None          # 4K-aanpassing opnieuw bepalen met de nieuwe instellingen
        if hasattr(self, "_sync_iv"):
            self.update_present()
        self.update_hdr()
        if getattr(self, "_deint", None) != s.get("deint", "auto"):
            self.set_deint(s.get("deint", "auto"), quiet=True)
        self._vsr_failed = False
        self.update_vsr(force=True)
        self._apply_shaders()
        return self.apply_extra_options()

    # ------------------------------------------------------------ RTX Video Super Resolution
    def vsr_state(self):
        return getattr(self, "_vsr_scale", 0.0)

    def _vsr_want(self):
        """Gewenste VSR-schaalfactor voor het huidige beeld en scherm (0 = geen VSR)."""
        want = 0.0
        if self.s.get("rtx_vsr") and not getattr(self, "_vsr_failed", False) and not self.video.idle:
            vp = self.prop("video-params") or {}
            vh = vp.get("h") or 0
            hdr = (vp.get("gamma") or "") in ("pq", "hlg")
            scr = self.screen()
            target_h = scr.geometry().height() * scr.devicePixelRatio() if scr else \
                self.video.height() * self.video.devicePixelRatioF()
            if vh and not hdr:
                f = target_h / vh
                if f >= 1.2:
                    want = round(min(4.0, f) * 4) / 4          # in stapjes van 0,25 (niet steeds opnieuw)
        return want

    def update_vsr(self, force=False):
        """NVIDIA RTX VSR via mpv's d3d11vpp-filter. Schaalfactor = schermhoogte / beeldhoogte (max 4×).
        Uit bij HDR (VSR werkt op 8-bit) of als het beeld al (bijna) schermvullend is."""
        p = self.player
        if not p:
            return
        want = self._vsr_want()
        cur = getattr(self, "_vsr_scale", 0.0)
        if not force and abs(want - cur) < 0.26:
            return
        if cur:
            try:
                p.command_async("vf", "remove", "@vsr")
            except Exception:
                pass
        self._vsr_scale = 0.0
        self._vsr_changed_at = time.time()
        if self.vod is not None and not self.video.idle:
            # Film/serie: na het aan/uitzetten van de VSR-filter bleef het beeld soms staan tot je zelf
            # met de tijdlijn versprong. Dat doen we nu meteen zelf (onmerkbaar: naar dezelfde plek).
            QTimer.singleShot(350, self._vod_kick)
        if not want:
            QTimer.singleShot(0, self._apply_shaders)      # zonder VSR mag de AI-shader weer meedoen
        if want:
            def done(err, *_):
                if err:
                    self._vsr_failed = True
                    self._vsr_scale = 0.0
                    self.bridge.key.emit("__VSR_FAIL__")
            try:
                p.command_async("vf", "add", f"@vsr:d3d11vpp=format=nv12:scaling-mode=nvidia:scale={want:g}",
                                callback=done)
                self._vsr_scale = want
                QTimer.singleShot(0, self._apply_shaders)      # AI-shader is dan overbodig
            except Exception:
                self._vsr_failed = True
                self.osd("RTX Video Super Resolution werkt hier niet (alleen Windows + NVIDIA RTX)", 4000)

    def update_hdr(self):
        """HDR doorgeven aan/uit volgens de instelling; bij 'Automatisch' alleen als het beeld HDR is.
        Let op: 'target-colorspace-hint' wisselen laat Windows de beeldketen opnieuw opbouwen (beeld staat
        dan even stil). Daarom alleen wisselen als het echt moet, en nooit tijdens het openen van een
        zender (dan is het beeldtype nog onbekend). De helderheid (HDR-stand) is los te wijzigen."""
        p = self.player
        if not p:
            return
        mode = self.s.get("hdr_mode") or "auto"
        vp = self.prop("video-params") or {}
        gamma = vp.get("gamma") or ""
        if not gamma and mode == "auto":
            return                                    # nog geen beeld: stand laten zoals hij is
        is_hdr = gamma in ("pq", "hlg")
        self._win_hdr_auto(is_hdr and mode != "uit")
        want = mode == "aan" or (mode == "auto" and is_hdr)
        if want != getattr(self, "_hdr_hint", None):
            self._hdr_hint = want
            try:
                p["target-colorspace-hint"] = "yes" if want else "no"
            except Exception:
                pass
        self._apply_hdr_peak(want, is_hdr)

    def _apply_hdr_peak(self, want, is_hdr):
        """Maximale helderheid (HDR-stand / instelling) - alleen zetten als hij verandert, en zonder te wachten."""
        peak = int(self.s.get("sdr_peak") or 0)
        hpeak = self.hdr_profile_peak() or int(self.s.get("hdr_peak") or 0)
        if want and is_hdr and getattr(self, "_flip_on", False):
            target = str(hpeak) if hpeak else "auto"      # echte HDR: tot de helderheid van het scherm
        elif want:
            target = "auto"
        else:
            target = str(peak) if peak else "auto"         # HDR omgezet naar SDR
        if target == getattr(self, "_hdr_peak_set", None):
            return
        self._hdr_peak_set = target
        try:
            self.player.command_async("set", "target-peak", target)
        except Exception:
            try:
                self.player["target-peak"] = target
            except Exception:
                pass

    # ---- HDR-standen (True Black 500, Peak 1300, ...)
    def hdr_profile_peak(self):
        key = self.s.get("hdr_profile") or ""
        return next((nits for k, _n, nits in HDR_PROFILES if k == key), 0)

    def set_hdr_profile(self, key):
        self.s["hdr_profile"] = key
        self.save_now()
        self.update_hdr()                      # alleen de helderheid verandert (beeld loopt gewoon door)
        label = next((n for k, n, _p in HDR_PROFILES if k == key), key)
        nits = self.hdr_profile_peak() or int(self.s.get("hdr_peak") or 0)
        vp = self.prop("video-params") or {}
        is_hdr = (vp.get("gamma") or "") in ("pq", "hlg")
        real = is_hdr and getattr(self, "_flip_on", False)
        self.osd(f"HDR-stand: {label}" + (f"  ·  max. {nits} nits" if nits else "")
                 + ("" if real else "\n(werkt zodra er HDR-beeld echt als HDR naar het scherm gaat)"), 2600)

    # ------------------------------------------------------------ Mijn media / bestanden van de pc
    def _media_settings_changed(self, old):
        if (list(self.s.get("media_dirs") or []), self.s.get("tmdb_key", "")) != old:
            self.media_page.rescan()
        self.media_page.update_note()

    def play_media_file(self, path):
        """Een videobestand van de pc afspelen (met hervatten, zoals een film)."""
        import media as media_mod
        info = media_mod.parse_name(path)
        title = info["title"] + (f" – S{info['season']}E{info['episode']:02d}" if info["kind"] == "series" else "")
        if info["kind"] == "series" and info.get("ep_title"):
            title += f" · {info['ep_title']}"
        self.play_vod(path, title, dict(kind="movie", item_id=path, local=True))

    def open_media_file(self):
        import media as media_mod
        exts = " ".join("*" + e for e in sorted(media_mod.VIDEO_EXT))
        path, _ = QFileDialog.getOpenFileName(self, "Videobestand afspelen", self.s.get("last_media_dir", ""),
                                              f"Video ({exts});;Alle bestanden (*)")
        if path:
            self.s["last_media_dir"] = os.path.dirname(path)
            self.play_media_file(path)

    def _drop_files(self, e):
        import media as media_mod
        return [u.toLocalFile() for u in (e.mimeData().urls() if e.mimeData().hasUrls() else [])
                if u.isLocalFile() and os.path.splitext(u.toLocalFile())[1].lower() in media_mod.VIDEO_EXT]

    def dragEnterEvent(self, e):
        if self._drop_files(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = self._drop_files(e)
        if files:
            e.acceptProposedAction()
            self.play_media_file(files[0])

    def follow_msi_hdr(self):
        """Stand in MSI Gaming Intelligence gewijzigd? Dan dezelfde HDR-stand in ZoomTV kiezen. Alleen bij een
        wijziging (of bij het opstarten), zodat een eigen keuze als 'Rustig' blijft staan tot de monitor wisselt."""
        if sys.platform != "win32" or not self.s.get("hdr_follow_msi", True):
            return
        import msi_gi
        t = msi_gi.newest_mtime()
        if not t or t == self._msi_mtime:
            return
        first = self._msi_mtime is None
        self._msi_mtime = t
        key, why = msi_gi.current_mode()
        if key is None:
            return
        if key != (self.s.get("hdr_profile") or ""):
            if first:
                self.s["hdr_profile"] = key
                self.update_hdr()
            else:
                self.set_hdr_profile(key)
            self._log_note(f"HDR-stand gevolgd van MSI Gaming Intelligence: {key} ({why})")

    def cycle_hdr_profile(self):
        keys = [k for k, _n, _p in HDR_PROFILES]
        cur = self.s.get("hdr_profile") or ""
        self.set_hdr_profile(keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0])

    def hdr_menu(self, parent):
        hm = QMenu("HDR-stand", parent)
        hm.setIcon(T.micon("sparkle"))
        T.menu_header(hm, "Kies dezelfde stand als op je monitor  ·  H = volgende")
        grp = QActionGroup(hm)
        cur = self.s.get("hdr_profile") or ""
        for key, label, nits in HDR_PROFILES:
            a = hm.addAction(label + (f"   ·  {nits} nits" if nits else ""), lambda k=key: self.set_hdr_profile(k))
            a.setCheckable(True)
            a.setChecked(key == cur)
            grp.addAction(a)
        return hm

    # ---- HDR van Windows automatisch aan (instelling 'win_hdr_auto')
    _hdr_initial = {}       # scherm -> stond Windows-HDR aan vóórdat ZoomTV eraan kwam
    _hdr_dev = None
    _hdr_dev_t = 0
    _sdr_since = None

    def _hdr_screen(self, now):
        """Scherm waarop ZoomTV staat (precies via Windows; hooguit elke 5 s opnieuw bepalen)."""
        import winhdr
        if self._hdr_dev is None or now - self._hdr_dev_t > 5:
            self._hdr_dev_t = now
            try:
                self._hdr_dev = winhdr.device_of_window(int(self.winId())) or self.screen_device()
            except Exception:
                self._hdr_dev = self.screen_device()
        return self._hdr_dev

    def _win_hdr_auto(self, is_hdr):
        """Schakelaar 'HDR van Windows automatisch': HDR-beeld -> Windows-HDR aan op het scherm van ZoomTV;
        gewoon (SDR) beeld -> na 15 s weer uit; niets meer aan het spelen -> na een minuut terug zoals het
        was. Bij afsluiten ook terug zoals het was."""
        import winhdr
        if not winhdr.AVAILABLE or not self.s.get("win_hdr_auto"):
            return
        now = time.time()
        playing = not self.video.idle and (self.current is not None or self.vod is not None)
        if not playing:
            if self._sdr_since is None:
                self._sdr_since = now
            elif now - self._sdr_since > 60 and self._hdr_initial:
                self.win_hdr_restore()
            return
        dev = self._hdr_screen(now)
        want = bool(is_hdr)
        if not want:
            if self._sdr_since is None:
                self._sdr_since = now
                return
            if now - self._sdr_since < 15:            # zappen: niet meteen heen en weer schakelen
                return
        else:
            self._sdr_since = None
        key = (dev, want)
        if getattr(self, "_hdr_done", None) == key:
            return
        self._hdr_done = key
        # venster verhuisd: vorige scherm terug zoals het was
        for old in [d for d in self._hdr_initial if d != dev]:
            self.win_hdr_restore(old)
        st = winhdr.state(dev)
        if st is None or not st[0]:
            if want:
                self._log_note(f"HDR-beeld op {dev}: Windows-HDR {st} ({winhdr.LAST})")
                self.osd("HDR-beeld, maar Windows meldt dat dit scherm geen HDR kan aanzetten", 3500)
            return
        self._hdr_initial.setdefault(dev, st[1])
        if st[1] == want:
            return
        ok = winhdr.set_hdr(dev, want)
        self._log_note(f"{'HDR' if want else 'SDR'}-beeld op {dev}: Windows-HDR {'aan' if want else 'uit'} "
                       f"{'gezet' if ok else 'mislukt'} ({winhdr.LAST})")
        if ok:
            self.osd("HDR aangezet in Windows" if want else "HDR uitgezet in Windows", 2500)
            self._whdr_at = time.time()
            QTimer.singleShot(2500, lambda: self._after_win_hdr(want))
        else:
            self.osd("HDR omschakelen in Windows lukte niet (zie foutenlogboek)", 3500)

    def win_hdr_restore(self, only=None):
        """Windows-HDR terug zoals het stond voordat ZoomTV eraan kwam (alle schermen, of alleen `only`)."""
        import winhdr
        devs = [only] if only else list(self._hdr_initial)
        for dev in devs:
            init = self._hdr_initial.pop(dev, None)
            if init is None:
                continue
            st = winhdr.state(dev)
            if st and st[1] != init:
                ok = winhdr.set_hdr(dev, init)
                self._log_note(f"Windows-HDR op {dev} terug naar {'aan' if init else 'uit'}: "
                               f"{'gelukt' if ok else winhdr.LAST}")
        self._hdr_done = None
        self._sdr_since = None

    def _reload_after_hdr(self):
        """Na het aanzetten van Windows-HDR: zender/film opnieuw openen (vanaf dezelfde plek)."""
        try:
            if self.vod is not None:
                v = self.vod
                pos = self.prop("time-pos") or 0
                self.play_vod(v["url"], v["title"], v["meta"], queue=getattr(self, "vod_queue", None),
                              start_at=pos)
            elif self.current is not None:
                self.play(self.current, internal=True)
        except Exception:
            pass

    # ---- 360 Hz: niet elk beeld 360× per seconde opbouwen
    def _screen_hz(self):
        try:
            hz = float(self.screen().refreshRate() or 0)
        except Exception:
            hz = 0.0
        try:
            cur = dmodes.current(self.screen_device()) if dmodes.AVAILABLE else None
            if cur and cur[2]:
                hz = float(cur[2])
        except Exception:
            pass
        return hz

    def _present_plan(self):
        """(sync-interval, effectieve Hz). Boven 150 Hz tekent mpv maar elke 2e/3e verversing een nieuw beeld,
        zo dicht mogelijk bij 120 Hz. Op 360 Hz: interval 3 = 120 Hz. Dat is voor 25/50 fps-tv en films ruim
        genoeg (met 'vloeiend' aan) en scheelt de videokaart tweederde van het werk - genoeg om haperen,
        weggevallen beelden en 'Audio/Video desynchronisation' te voorkomen."""
        hz = self._screen_hz()
        if sys.platform != "win32" or not self.s.get("render_cap", True) or hz <= 150:
            return 1, hz
        iv = max(1, round(hz / 120.0))
        return iv, hz / iv

    def _exact_hz(self):
        """Precieze verversing van het scherm waarop ZoomTV NU staat (bijv. 239,972 of 359,966 Hz)."""
        hz = 0.0
        try:
            hz = float(self.screen().refreshRate() or 0)        # Qt: per scherm, met decimalen
        except Exception:
            pass
        whole = self._screen_hz()                                # Windows: hele getallen (240, 360)
        if not hz or (whole and abs(hz - whole) > 1.5):
            hz = whole
        return hz

    def _set_fps_override(self):
        """De klok van de speler gelijkzetten aan de verversing van het scherm waarop ZoomTV staat - op elk scherm
        de eigen Hz. In een venster op een tweede scherm meet mpv anders de klok van het hoofdscherm."""
        iv = getattr(self, "_sync_iv", 1)
        hz = self._exact_hz()
        val = f"{hz / iv:.3f}" if hz else "0"
        try:
            self.player.command_async("set", "display-fps-override", val)
        except Exception:
            pass

    def update_present(self):
        """Na een schermwissel (ander scherm of andere Hz) het tekentempo opnieuw bepalen."""
        if not self.player or sys.platform != "win32":
            return
        # Het interval zelf ligt vast vanaf de start (wisselen = beeldketen opnieuw opbouwen = kans op
        # vastlopen). Alleen het tempo dat mpv verwacht, rekenen we opnieuw uit voor het huidige scherm.
        p = self.player
        iv = getattr(self, "_sync_iv", 1)
        hz = self._screen_hz()
        eff = hz / iv if iv else hz
        try:
            from PySide6.QtGui import QGuiApplication
            prim = QGuiApplication.primaryScreen()
            second = self.screen() is not None and prim is not None and self.screen() != prim
            other_hz = second and abs(float(prim.refreshRate() or 0) - self._exact_hz()) > 1.5
        except Exception:
            second = other_hz = False
        try:
            if other_hz or (iv > 1 and hz and eff < 59):
                # Tweede scherm met een andere Hz dan het hoofdscherm: Windows stelt beide schermen samen op. Zodra er
                # op het hoofdscherm iets beweegt (muis over Verkenner) krijgt mpv hier het ritme van dát scherm
                # (360 i.p.v. 240 Hz) en rekent 'display-resample' verkeerd: haperen en versneld beeld. Met het
                # geluid als klok maakt dat ritme niet uit. Bevestigd door de gebruiker op 22 dec 2026.
                # Ander scherm met minder Hz (bijv. 360 -> 144 Hz): met het vaste interval tekent mpv dan te
                # langzaam, en 'display-resample' trekt het geluid daarnaar - beeld en geluid liepen uit elkaar.
                # Hier daarom het geluid de baas laten zijn (beelden worden zo nodig overgeslagen).
                if not getattr(self, "_vs_safe", False):
                    self._vs_before = self._opt("video-sync") or "display-resample"
                    self._vs_safe = True
                if other_hz:
                    self._set_fps_override()
                else:
                    p.command_async("set", "display-fps-override", "0")
                p.command_async("set", "video-sync", "audio")
                self._log_note(f"{'tweede scherm' if other_hz else 'ander scherm'} ({hz:.0f} Hz, interval {iv}): "
                               f"beeld volgt het geluid")
            else:
                if getattr(self, "_vs_safe", False):
                    self._vs_safe = False
                    p.command_async("set", "video-sync", getattr(self, "_vs_before", "display-resample"))
                # Elk scherm zijn eigen klok: de speler rekent met de Hz van het scherm waarop ZoomTV NU staat.
                # In een venster op het tweede scherm meet mpv anders de klok van het hoofdscherm (360 Hz).
                self._set_fps_override()
                self._log_note(f"scherm {'2' if second else '1'}: klok van de speler op {self._exact_hz():.3f} Hz")
            # en beeld en geluid meteen opnieuw gelijkzetten (precies terug naar dezelfde plek)
            try:
                self._zoom_for_screen()      # 16:9-scherm: Superzoom -> Normaal; breed scherm: weer Superzoom
            except Exception:
                pass
            changed = getattr(self, "_present_hz", None) not in (None, hz)
            self._present_hz = hz
            pos = self.prop("time-pos")
            if changed and pos is not None and (self.vod is not None or self.current is not None):
                if getattr(self, "_vs_safe", False):
                    # Naar 'beeld volgt het geluid': mpv zet zijn snelheidscorrectie (bijv. 0,993x) pas terug bij het
                    # eerstvolgende beeld. Springen we meteen, dan vergeet hij dat en blijft alles 0,8% te traag
                    # spelen. Dus eerst een paar beelden laten lopen, dan pas gelijkzetten - en het nog controleren.
                    QTimer.singleShot(400, self._resync_here)
                    QTimer.singleShot(3000, lambda: self._speed_check(2))
                else:
                    p.command_async("seek", f"{float(pos):.3f}", "absolute+exact")
        except Exception:
            pass

    def _resync_here(self):
        """Beeld en geluid gelijkzetten: precies terug naar dezelfde plek."""
        pos = self.prop("time-pos")
        if self.player and pos is not None and (self.vod is not None or self.current is not None):
            self.player.command_async("seek", f"{float(pos):.3f}", "absolute+exact")

    def _speed_check(self, tries):
        """Volgt het beeld het geluid, dan hoort de snelheid precies 1 te zijn. Zo niet: even naar de schermklok en
        weer terug; daarmee zet mpv de correctie alsnog op 1."""
        if tries <= 0 or not self.player or not getattr(self, "_vs_safe", False):
            return
        if self._flip_busy or self._opt("pause") or self.prop("seeking") or self.prop("paused-for-cache"):
            QTimer.singleShot(2000, lambda: self._speed_check(tries))
            return
        v, a = self.prop("video-speed-correction"), self.prop("audio-speed-correction")
        if v is None or a is None or (abs(float(v) - 1) < 1e-4 and abs(float(a) - 1) < 1e-4):
            return
        self._log_note(f"snelheid stond nog op {float(v):.4f}/{float(a):.4f}: teruggezet naar 1")
        self.player.command_async("set", "video-sync", "display-resample")

        def back():
            if self.player and getattr(self, "_vs_safe", False):
                self.player.command_async("set", "video-sync", "audio")
                QTimer.singleShot(1500, lambda: self._speed_check(tries - 1))
        QTimer.singleShot(400, back)

    # ---- flip-modus alleen bij HDR-beeld (7.9.0)
    # Echte HDR kan alleen met Direct3D's 'flip-modus'. Bij gewoon beeld laat die een tweede scherm met een andere
    # Hz haperen, dus staat hij alleen aan zolang er HDR-beeld is. mpv bouwt bij het wisselen zelf de beeldketen
    # opnieuw op (het beeld staat dan heel even stil). ZoomTV mag daarbij NOOIT op mpv wachten: mpv heeft het
    # venster van ZoomTV nodig, en dan wachten ze op elkaar (zo liep 6.2 vast). Vandaar CachedPlayer.hold().
    _flip_on = False
    _flip_busy = None       # tijdens het wisselen: {"t": start, "want": .., "done": tijd of None}
    _flip_since = None      # (gewenst, sinds)
    _flip_fails = 0
    _whdr_at = 0

    def _flip_wanted(self, is_hdr):
        return bool(is_hdr and (self.s.get("hdr_flip") or self.s.get("win_hdr_auto"))
                    and (self.s.get("hdr_mode") or "auto") != "uit" and self._flip_fails < 2)

    def _flip_tick(self):
        """Elke keer bij poll(): moet de flip-modus aan of uit? Pas wisselen als het beeld even hetzelfde blijft."""
        if sys.platform != "win32" or not self.player or self._flip_busy:
            return
        now = time.time()
        if self.video.idle:
            want, need = False, 10
        else:
            gamma = (self.prop("video-params") or {}).get("gamma") or ""
            if not gamma:
                return                                  # zender/film is nog aan het openen
            want = self._flip_wanted(gamma in ("pq", "hlg"))
            # terug naar SDR: samen met het uitzetten van Windows-HDR (na 15 s), dus maar één onderbreking
            need = 1 if want else (20 if self.s.get("win_hdr_auto") else 5)
        if want == self._flip_on:
            self._flip_since = None
            return
        if self._flip_since is None or self._flip_since[0] != want:
            self._flip_since = (want, now)
            return
        if now - self._flip_since[1] < need or not self._flip_can(now):
            return
        self._switch_flip(want)

    def _flip_can(self, now):
        return not (now - getattr(self, "last_start", 0) < 2 or now - getattr(self, "_rr_changed_at", 0) < 3
                    or now - self._whdr_at < 3.5 or getattr(self, "trick_speed", 0)
                    or self.prop("seeking") or self.prop("paused-for-cache"))

    def _switch_flip(self, want, back=False):
        p = self.player
        st = {"t": time.time(), "want": want, "done": None, "err": None, "back": back}
        self._flip_busy, self._flip_since = st, None
        self._flip_on = want
        self._vsr_changed_at = st["t"]                  # beeldbewaking even rust geven (12 s)
        self._flip_margin()

        def done(err, *_):                              # komt uit de mpv-thread: alleen onthouden
            st["err"], st["done"] = err, time.time()
        p.hold(True)
        try:
            p.command_async("set", "d3d11-flip", "yes" if want else "no", callback=done)
        except Exception as e:
            st["err"], st["done"] = e, time.time()
        QTimer.singleShot(150, self._flip_wait)

    def _flip_wait(self):
        """Wachten tot mpv klaar is - met een klokje, niet door het venster stil te zetten."""
        st, now = self._flip_busy, time.time()
        if not st or not self.player:
            return
        if st["done"] is None:
            if now - st["t"] > 10 and not st.get("noted"):
                st["noted"] = True
                self._log_note("flip-modus: mpv antwoordt al 10 s niet op het omschakelen")
                self.osd("Omschakelen naar HDR duurt te lang. Start ZoomTV opnieuw als het beeld stil blijft staan.", 6000)
            QTimer.singleShot(150, self._flip_wait)
            return
        if now - st["done"] < 1.2:                      # mpv bouwt na zijn antwoord nog aan de beeldketen
            QTimer.singleShot(150, self._flip_wait)
            return
        self.player.hold(False)
        self._flip_busy = None
        self._hdr_peak_set = None                       # helderheid hoort bij de nieuwe stand
        if st["err"]:
            self._flip_fails += 1
            self._flip_on = not st["want"]
            self._flip_margin()
            self._log_note(f"flip-modus {'aan' if st['want'] else 'uit'}: mislukt ({st['err']})")
        else:
            self._log_note(f"flip-modus {'aan (HDR-beeld)' if st['want'] else 'uit (gewoon beeld)'} "
                           f"in {st['done'] - st['t']:.1f} s")
            if st["back"]:                                    # was al terugzetten na een mislukking: nu opnieuw openen
                self._reload_after_hdr()
            else:
                QTimer.singleShot(3000, lambda: self._flip_check(st["want"]))
                QTimer.singleShot(4000, lambda: self._speed_check(2))
        self.update_hdr()

    def _flip_check(self, want):
        """Is er na het wisselen weer een beelduitgang? Zo niet: terug en de zender/film opnieuw openen."""
        if self._flip_busy or self._flip_on != want or self.video.idle or self.prop("current-vo"):
            return
        self._log_note("flip-modus: geen beeld na het omschakelen, teruggezet en opnieuw geopend")
        self._flip_fails = 2                            # deze keer niet meer proberen (tot de volgende start)
        if want:
            self._switch_flip(False, back=True)
        else:
            self._reload_after_hdr()

    def _after_win_hdr(self, want):
        """Windows-HDR is net omgezet. Moet de flip-modus ook om, dan bouwt dat de beeldketen al opnieuw op;
        anders de zender/film opnieuw openen (zoals voorheen)."""
        if self._flip_busy:
            return
        flip = self._flip_wanted(want)
        if sys.platform == "win32" and self.player and not self.video.idle and flip != self._flip_on:
            self._switch_flip(flip)
        else:
            self._reload_after_hdr()

    def _flip_margin(self):
        """In volledig beeld met flip-modus: één zwarte pixelrij onderaan (zie enter_player)."""
        if not self.player_mode:
            return
        bottom = 1 if self._flip_on else 0
        self._right_layout.setContentsMargins(0, 0, 0, bottom)
        if bottom:
            self.right_col.setObjectName("RightCol")
            self.right_col.setAttribute(Qt.WA_StyledBackground, True)
            self.right_col.setStyleSheet("#RightCol { background: #000000; }")

    # ------------------------------------------------------------ geluidsuitgang per apparaat
    # Elk geluidsapparaat krijgt een eigen 'soort aansluiting':
    #   pcm     - gewoon (headset, speakers, Arctis via USB): Windows mengt, mpv decodeert alles zelf
    #   optisch - optisch/coax (licht) naar een 5.1-versterker: AC3/DTS gaan onbewerkt door; al het andere
    #             meerkanaals geluid (E-AC3, AAC 5.1, ...) codeert mpv zelf naar Dolby Digital 5.1
    #             (optisch kan geen E-AC3 en geen 6 losse kanalen aan, alleen Dolby Digital/DTS)
    #   hdmi    - HDMI naar een AV-receiver: alles onbewerkt (ook E-AC3, TrueHD, DTS-HD)
    AUDIO_MODES = [("pcm", "Standaard (headset / luidsprekers)"),
                   ("optisch", "Optisch of coax naar 5.1-versterker (Dolby Digital)"),
                   ("hdmi", "HDMI naar AV-receiver (alles onbewerkt)")]
    SPDIF_FOR = {"pcm": "", "optisch": "ac3,dts", "hdmi": "ac3,eac3,dts,dts-hd,truehd"}

    def audio_devices(self):
        """[(naam, omschrijving)] van de echte geluidsapparaten (WASAPI), plus 'auto'."""
        out = [("auto", "Standaardapparaat van Windows")]
        for d in (self.prop("audio-device-list") or []):
            n, desc = d.get("name") or "", d.get("description") or ""
            if n and n != "auto" and (n.startswith("wasapi/") or sys.platform != "win32"):
                out.append((n, desc or n))
        return out

    def audio_dev_name(self, dev=None):
        dev = dev or self.s.get("audio_device") or "auto"
        return next((d for n, d in self.audio_devices() if n == dev), dev)

    @staticmethod
    def guess_audio_mode(desc):
        d = (desc or "").lower()
        if any(k in d for k in ("spdif", "s/pdif", "optical", "optisch", "toslink", "digital audio", "digitale")):
            return "optisch"
        if any(k in d for k in ("hdmi", "nvidia high definition", "avr", "receiver", "display audio")):
            return "hdmi"
        return "pcm"

    def audio_mode(self, dev=None):
        dev = dev or self.s.get("audio_device") or "auto"
        m = (self.s.get("audio_dev_mode") or {}).get(dev)
        if m:
            return m
        if dev == "auto":                     # oude instelling 'passthrough' nog meenemen
            return "hdmi" if self.s.get("passthrough") else "pcm"
        return self.guess_audio_mode(self.audio_dev_name(dev))

    def set_audio_mode(self, mode, dev=None):
        dev = dev or self.s.get("audio_device") or "auto"
        self.s.setdefault("audio_dev_mode", {})[dev] = mode
        self._pt_checked = None
        self._apply_af()
        self.save_now()
        self.osd(f"Geluid naar {self.audio_dev_name(dev)}:\n{dict(self.AUDIO_MODES)[mode]}", 3500)

    def set_audio_device(self, dev, quiet=False):
        self.s["audio_device"] = dev
        rec = [d for d in self.s.get("audio_recent", []) if d != dev]
        self.s["audio_recent"] = [dev] + rec[:5]
        self._pt_checked = None
        try:
            self.player["audio-device"] = dev
        except Exception:
            pass
        self._apply_af()
        self.save_now()
        if not quiet:
            self.osd(f"Geluid naar: {self.audio_dev_name(dev)}\n({dict(self.AUDIO_MODES)[self.audio_mode(dev)]})", 3500)

    def next_audio_device(self):
        """Ctrl+A: wisselen tussen de geluidsapparaten die je eerder koos (bijv. headset ↔ 5.1-versterker)."""
        known = {n for n, _d in self.audio_devices()}
        rec = [d for d in self.s.get("audio_recent", []) if d in known]
        if len(rec) < 2:
            m = self.audio_device_menu(self)
            m.exec(self.mapToGlobal(self.rect().center()))
            return
        cur = self.s.get("audio_device") or "auto"
        nxt = rec[1] if rec and rec[0] == cur else rec[0]
        self.set_audio_device(nxt)

    def audio_device_menu(self, parent):
        menu = QMenu("Geluid naar…", parent)
        cur = self.s.get("audio_device") or "auto"
        for n, desc in self.audio_devices():
            a = menu.addAction(desc, lambda n=n: self.set_audio_device(n))
            a.setCheckable(True)
            a.setChecked(n == cur)
        menu.addSeparator()
        sub = menu.addMenu(f"Soort aansluiting van '{self.audio_dev_name(cur)[:40]}'")
        mode = self.audio_mode(cur)
        for k, label in self.AUDIO_MODES:
            a = sub.addAction(label, lambda k=k: self.set_audio_mode(k))
            a.setCheckable(True)
            a.setChecked(k == mode)
        menu.addAction("Wisselen tussen je laatste twee apparaten\tCtrl+A", self.next_audio_device)
        return menu

    def _check_passthrough(self):
        """Onbewerkt doorsturen (optisch/HDMI) ingesteld, maar het apparaat neemt het niet aan? Dan probeert mpv
        bij elke film eerst alle uitgangen af ('Failed to initialize audio driver openal') en dat kost starttijd.
        Eén keer vaststellen en dit apparaat op 'gewoon' zetten."""
        mode = self.audio_mode()
        if mode == "pcm" or self.dual_mode() or getattr(self, "_pt_checked", None) == self._stream_key():
            return
        codec = str(self.prop("audio-codec-name") or "")
        aop = self.prop("audio-out-params") or {}
        if not aop:
            return
        allowed = self.SPDIF_FOR[mode].split(",")
        multich = ((self.prop("audio-params") or {}).get("channel-count") or 0) >= 3
        expect = codec in allowed or (mode == "optisch" and multich)    # optisch: rest wordt naar AC3 gecodeerd
        if not expect:
            return
        self._pt_checked = self._stream_key()
        if str(aop.get("format") or "").startswith("spdif"):
            return                                           # het werkt gewoon
        dev = self.s.get("audio_device") or "auto"
        self.s.setdefault("audio_dev_mode", {})[dev] = "pcm"
        self.save_now()
        self._apply_af()
        self._log_note(f"onbewerkt doorsturen ({mode}) werkt niet op '{self.audio_dev_name(dev)}' "
                       f"({codec} kwam als {aop.get('format')} {aop.get('hr-channels')} binnen): op 'gewoon' gezet")
        self.osd(f"'{self.audio_dev_name(dev)}' neemt Dolby/DTS niet onbewerkt aan.\n"
                 "Daar staat het geluid nu op 'gewoon' (rechtsklik → Audio → Geluid naar…).", 7000)

    def hdr_info(self):
        """Korte uitleg wat er met HDR gebeurt, voor het infopaneel en de diagnose."""
        vp = self.prop("video-params") or {}
        g = vp.get("gamma") or ""
        if g not in ("pq", "hlg"):
            return ""
        kind = "HDR10" if g == "pq" else "HLG"
        peak = vp.get("max-cll") or vp.get("max-luma") or ((vp.get("sig-peak") or 0) * 203)
        if peak and peak >= 10000:      # geen echte mastering-info in de stream
            peak = 0
        tp = self.prop("video-target-params") or {}
        out = "HDR naar scherm" if (tp.get("gamma") or "") in ("pq", "hlg") else "omgezet naar SDR"
        return f"{kind}{f' {int(peak)} nits' if peak and peak > 203 else ''} → {out}"

    # ---- 'dual mono': twee talen in één stereospoor (taal 1 links, taal 2 rechts) -> hoor je door elkaar
    DUAL_LABELS = {"": "Beide kanalen (normaal)", "L": "Alleen taal 1 (linkerkanaal)",
                   "R": "Alleen taal 2 (rechterkanaal)"}

    def _stream_key(self):
        if self.vod is not None:
            return self.vod.get("url")
        if self.current is not None and 0 <= self.current < len(self.channels):
            return self.channels[self.current].url
        return None

    def dual_mode(self):
        key = self._stream_key()
        return (self.s.get("dual_mono") or {}).get(key, "") if key else ""

    def set_dual(self, mode):
        key = self._stream_key()
        if not key:
            return
        m = self.s.setdefault("dual_mono", {})
        m.pop(key, None)
        if mode:
            m[key] = mode
            while len(m) > 300:                 # niet eindeloos laten groeien
                m.pop(next(iter(m)))
        self._apply_af()
        self.osd(f"Geluid: {self.DUAL_LABELS[mode]}" + ("  (onthouden voor deze zender/film)" if mode else ""), 2500)

    def _spdif_for_stream(self):
        """Passthrough stuurt het geluid onbewerkt naar de versterker; dan werkt links/rechts kiezen niet.
        Bij een links/rechts-keuze dus voor deze stream zelf decoderen."""
        want = "" if self.dual_mode() else self.SPDIF_FOR.get(self.audio_mode(), "")
        try:
            if (self._opt("audio-spdif") or "") != want:
                self.player["audio-spdif"] = want
        except Exception:
            pass

    def _apply_af(self):
        self._spdif_for_stream()
        try:
            self.player["af"] = self.audio_filters()
        except Exception as e:
            self.osd(f"Geluidsfilter niet gelukt: {e}", 3000)

    def _af_for_stream(self):
        """Geluidsfilters (o.a. links/rechts-keuze) voor de stream die nu gaat starten - zonder melding."""
        self._spdif_for_stream()
        try:
            self.player["af"] = self.audio_filters()
        except Exception:
            pass

    def audio_filters(self):
        f = []
        mode = self.dual_mode()
        if mode == "L":
            f.append("lavfi=[pan=stereo|c0=c0|c1=c0]")
        elif mode == "R":
            f.append("lavfi=[pan=stereo|c0=c1|c1=c1]")
        if self.s.get("audio_night"):     # nachtmodus: harde pieken dempen
            f.append("lavfi=[acompressor=threshold=-24dB:ratio=6:attack=15:release=250:makeup=4]")
        if self.s.get("audio_norm"):      # gelijk volume tussen zenders/reclames
            f.append("lavfi=[dynaudnorm=f=300:g=15:p=0.9]")
        if not mode and self.audio_mode() == "optisch":
            # Optisch: meerkanaals geluid zelf naar Dolby Digital 5.1 coderen (stereo blijft gewoon stereo)
            f.append("lavcac3enc=tospdif=yes:bitrate=640:minch=3")
        return ",".join(f)

    def toggle_audio(self, key, label):
        self.s[key] = not self.s.get(key)
        try:
            self.player["af"] = self.audio_filters()
        except Exception as e:
            self.osd(f"Geluidsfilter niet gelukt: {e}", 3000)
            return
        self.osd(f"{label}: {'aan' if self.s[key] else 'uit'}", 2000)

    def audio_delay(self, d):
        try:
            v = 0.0 if d is None else round(float(self.player["audio-delay"]) + d, 2)
            self.player["audio-delay"] = v
            self.osd(f"Geluid {'vroeger' if v < 0 else 'later'}: {abs(v) * 1000:.0f} ms" if v else "Geluid: geen vertraging", 2000)
        except Exception:
            pass

    def apply_extra_options(self):
        """Eigen mpv-opties uit Instellingen. Geeft een lijst met fouten terug."""
        errors = []
        for line in (self.s.get("mpv_extra") or "").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            k, sep, v = line.lstrip("-").partition("=")
            k, v = k.strip(), v.strip()
            if not sep:
                v = "yes"
            try:
                self.player[k] = v
            except Exception as e:
                errors.append(f"{line}  →  {e.args[0] if e.args else e}")
        return errors

    def osd(self, text, ms=2000):
        if getattr(self, "_osd_mute", False):       # bijv. serie-opnames: één samenvatting i.p.v. tien meldingen
            return
        if self.player:
            try:
                self.player.command("show-text", text, str(ms))
            except Exception:
                pass

    # ------------------------------------------------------------ playlist / EPG
    def open_url(self):
        url, ok = QInputDialog.getText(self, "Playlist openen", "M3U-URL:", text=self.s["playlist"])
        if ok and url.strip():
            self.s["playlist"] = url.strip()
            self.s["source"] = "m3u"
            self.load_playlist()

    def open_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Playlist openen", "", "Playlist (*.m3u *.m3u8);;Alle bestanden (*)")
        if p:
            self.s["playlist"] = p
            self.s["source"] = "m3u"
            self.load_playlist()

    def reload_all(self):
        self._force_epg = True                       # 'Verversen' = alles vers, ook de gids
        for pg in (self.films, self.series):
            pg.loaded_at = 0                         # films/series bij openen opnieuw ophalen
        self.load_playlist()

    # Automatisch bijwerken terwijl ZoomTV openstaat (bij het starten gebeurt het sowieso):
    # TV-gids elke 4 uur, zenderlijst (+ films/series-lijsten) elke 12 uur. Op de achtergrond; wat je
    # kijkt loopt gewoon door.
    AUTO_EPG_H, AUTO_CHANS_H = 4, 12

    def auto_update(self):
        if not self.has_source() or not getattr(self, "_startup_done", False):
            return
        now = time.time()
        if now - getattr(self, "_series_at", 0) > 3600:     # serie-opnames: elk uur nieuwe afleveringen zoeken
            self._series_at = now
            self.apply_series_rules()
        if now - getattr(self, "_chans_at", now) > self.AUTO_CHANS_H * 3600:
            self._chans_at = now                      # niet elke 10 min opnieuw proberen als het mislukt
            self._force_epg = now - getattr(self, "_epg_at", 0) > self.AUTO_EPG_H * 3600
            self._epg_at = now
            for pg in (self.films, self.series):     # films/series-lijsten de volgende keer ook vers
                pg.loaded_at = 0
            self._log_note("automatisch bijwerken: zenderlijst en TV-gids")
            self.load_playlist()
        elif now - getattr(self, "_epg_at", now) > self.AUTO_EPG_H * 3600:
            self._epg_at = now
            self._log_note("automatisch bijwerken: TV-gids")
            self._load_epg_for(getattr(self, "_pl_header", {}))

    def has_source(self):
        if self.s["source"] == "xtream":
            return bool(self.s["xt_server"] and self.s["xt_user"])
        return bool(self.s["playlist"])

    def make_xtream(self):
        ua = self.s["user_agent"] or None
        if self.s["source"] == "xtream":
            return core.Xtream(self.s["xt_server"], self.s["xt_user"], self.s["xt_pass"], ua, self.s["xt_format"])
        cred = core.parse_xtream_url(self.s["playlist"])
        if cred:  # Xtream get.php-link geplakt: gebruik de API (betere groepen en EPG)
            return core.Xtream(*cred, ua, self.s["xt_format"])
        return None

    # ------------------------------------------------------------ snelle start: cache op schijf
    def _cache_path(self, kind):
        key = "|".join(str(self.s.get(k, "")) for k in ("source", "xt_server", "xt_user", "playlist", "epg"))
        if self.s.get("epg_extra"):
            key += "|" + self.s["epg_extra"]
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        return os.path.join(SETTINGS_DIR, "cache", f"{h}_{kind}.pkl")

    # Opslaan/inlezen in kleine stukjes: één grote 'pickle' van de hele gids houdt Python ~0,2-0,5 s bezet,
    # en in die tijd kan de bediening niets (haperen). Met stukjes + korte pauzes blijft alles vloeiend.
    @staticmethod
    def _chunks(kind, obj, n):
        if kind == "epg":
            yield ("meta", {"names": obj.names, "loose": obj.loose})
            items = list(obj.progs.items())
            for k in range(0, len(items), n):
                yield ("progs", items[k:k + n])
        else:
            chans, header = obj
            for k in range(0, len(chans), n * 10):
                yield ("chans", chans[k:k + n * 10])
            yield ("header", header)

    def _cache_save(self, kind, obj):
        import pickle

        def work():
            try:
                path = self._cache_path(kind)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".tmp"
                with open(tmp, "wb") as f:
                    # elk stukje een eigen, losse pickle: altijd betrouwbaar terug te lezen
                    # (fmt 2 gebruikte één Pickler met clear_memo; dat bleek niet in te lezen)
                    hp = pickle.HIGHEST_PROTOCOL
                    pickle.dump({"t": time.time(), "v": APP_VERSION, "fmt": 3, "kind": kind}, f, protocol=hp)
                    for part in self._chunks(kind, obj, 100):
                        pickle.dump(part, f, protocol=hp)
                        time.sleep(0.001)
                    pickle.dump(("end", None), f, protocol=hp)
                os.replace(tmp, path)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cache_load(self, kind, max_age):
        import pickle
        try:
            with open(self._cache_path(kind), "rb") as f:
                head = pickle.load(f)
                if head.get("fmt") != 3 or time.time() - head.get("t", 0) > max_age:
                    return None, 0                 # te oud, of oud (onleesbaar) formaat: opnieuw ophalen
                parts = {"progs": {}, "chans": [], "header": {}, "meta": {}}
                while True:
                    tag, val = pickle.load(f)
                    if tag == "end":
                        break
                    if tag == "progs":
                        parts["progs"].update(val)
                    elif tag == "chans":
                        parts["chans"].extend(val)
                    else:
                        parts[tag] = val
                    time.sleep(0)
            if kind == "epg":
                e = core.Epg()
                e.progs = parts["progs"]
                e.names = parts["meta"].get("names", {})
                e.loose = parts["meta"].get("loose", {})
                return e, head["t"]
            return (parts["chans"], parts["header"]), head["t"]
        except Exception:
            return None, 0

    def cache_info(self):
        def mtime(kind):        # alleen de bestandsdatum: de hele gids inlezen kost op de bediening tijd
            try:
                return os.path.getmtime(self._cache_path(kind))
            except OSError:
                return 0
        t1, t2 = mtime("chans"), mtime("epg")
        if not t1:
            return "Nog geen opgeslagen zenderlijst (wordt bij de volgende keer laden aangemaakt)"
        age = lambda t: f"{int((time.time() - t) / 60)} min" if time.time() - t < 7200 else f"{int((time.time() - t) / 3600)} uur"
        return (f"Zenderlijst van {age(t1)} geleden" + (f", gids van {age(t2)} geleden" if t2 else "")
                + " — ZoomTV toont die meteen en ververst op de achtergrond")

    def load_playlist(self):
        if not self.has_source():
            return
        src, ua = self.s["playlist"], self.s["user_agent"] or None
        self.xtream = self.make_xtream()
        self.short_epg = {}
        xt = self.xtream
        self.statusBar().showMessage("Inloggen bij Xtream-server…" if xt else "Playlist laden…")
        gen = self._load_gen = getattr(self, "_load_gen", 0) + 1

        def emit(*a):
            try:
                self.bridge.playlist_loaded.emit(*a)
            except RuntimeError:           # ZoomTV is intussen afgesloten (bijv. opnieuw starten)
                pass

        def work():
            # 1) meteen de opgeslagen lijst (enkele tienden van een seconde)
            if not self.channels:
                cached, _t = self._cache_load("chans", 7 * 86400)
                if cached and gen == self._load_gen:
                    chans, header = cached
                    # ook de opgeslagen gids hier al inlezen (niet in de bediening: dat gaf een hapering)
                    epg, epg_t = (None, 0) if self.epg is not None else self._cache_load("epg", 36 * 3600)
                    emit(chans, dict(header, _from_cache=True, _epg=epg, _epg_t=epg_t), "")
            # 2) daarna vers van de server
            try:
                chans, header = xt.load() if xt else core.load_playlist(src, ua)
                if gen == self._load_gen:
                    emit(chans, header, "")
            except Exception as e:
                if gen == self._load_gen:
                    emit([], {}, str(e))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _chan_sig(chans):
        return hashlib.sha1("\n".join(f"{c.url}|{c.name}|{c.group}|{c.logo}" for c in chans).encode("utf-8")).hexdigest()

    def on_playlist(self, chans, header, err):
        from_cache = bool(header.pop("_from_cache", False)) if header else False
        cached_epg = header.pop("_epg", None) if header else None
        cached_epg_t = header.pop("_epg_t", 0) if header else 0
        if err:
            self.statusBar().showMessage("")
            if self.channels and getattr(self, "_shown_from_cache", False):
                # we hebben de opgeslagen lijst al: niet storen met een venster, alleen melden
                self.statusBar().showMessage(f"Verversen van de zenderlijst mislukt ({err}); opgeslagen lijst in gebruik",
                                             15000)
                return
            QMessageBox.warning(self, APP_NAME, f"Playlist kon niet geladen worden:\n{err}")
            return
        core.tidy_names(chans, bool(self.s.get("clean_names", True)))
        sig = self._chan_sig(chans)
        if not from_cache:
            self._chans_at = time.time()
            self._pl_header = dict(header or {})
            self._cache_save("chans", (chans, {k: v for k, v in (header or {}).items() if isinstance(v, (str, int, float))}))
            if self.channels and sig == getattr(self, "_chan_sig_cur", None):
                # niets veranderd t.o.v. de opgeslagen lijst: alleen de accountstatus bijwerken
                self.account.setText(header.get("x-account", ""))
                self.acc_top.setText(header.get("x-account", ""))
                self.acc_btn.setToolTip(header.get("x-account", "") or "Ander account kiezen")
                self.statusBar().showMessage(f"{len(chans)} zenders (bijgewerkt)", 4000)
                self._shown_from_cache = False
                self._maybe_load_epg(header)
                return
        else:
            self._shown_from_cache = True
        # huidige en vorige zender op URL bewaren: de nummering kan veranderd zijn
        cur_url = self.channels[self.current].url if self.current is not None and self.current < len(self.channels) else None
        prev_url = self.channels[self.previous].url if self.previous is not None and self.previous < len(self.channels) else None
        self._chan_sig_cur = sig
        self.channels = chans
        if cur_url or prev_url:
            pos = {c.url: i for i, c in enumerate(chans)}
            self.current = pos.get(cur_url) if cur_url else None
            self.previous = pos.get(prev_url) if prev_url else None
        self.statusBar().showMessage(f"{len(chans)} zenders" + (" (opgeslagen lijst, wordt ververst…)" if from_cache
                                                                 else " geladen"), 5000)
        self.account.setText(header.get("x-account", ""))
        self.acc_top.setText(header.get("x-account", ""))
        self.acc_btn.setToolTip(header.get("x-account", "") or "Ander account kiezen")
        acc = self._cache_path("vod")               # ander account of andere bron: films/series opnieuw
        for pg in (self.films, self.series):
            if getattr(pg, "acc_key", None) != acc:
                pg.reset()
                pg.acc_key = acc
            if pg.isVisible():
                pg.ensure_loaded()
        if not getattr(self, "_vod_preload", False) and self.xtream:
            self._vod_preload = True                 # films/series-lijsten uit de opslag alvast klaarzetten
            QTimer.singleShot(4000, lambda: [pg.ensure_loaded(quiet=True) for pg in (self.films, self.series)])
        self.home.refresh()
        self.refresh_groups()
        if from_cache:
            if self.epg is None and cached_epg is not None:
                cached_epg.manual = self.s.get("epg_map") or {}
                self.epg = cached_epg
                self._epg_at = cached_epg_t or time.time()
                QTimer.singleShot(5000, self.apply_series_rules)
                if getattr(self, "strip", None) is not None:
                    QTimer.singleShot(0, self.strip.refresh)
        else:
            self._maybe_load_epg(header)
        tv_first = bool(self.s.get("start_tv_first"))
        if self.current is None and self.s["last_url"] and (self.s.get("resume_last") or tv_first) \
                and not self._startup_done:
            for i, c in enumerate(chans):
                if c.url == self.s["last_url"]:
                    self.play(i)
                    if tv_first:              # 'tv eerst': meteen kijken in volledig beeld
                        QTimer.singleShot(700, lambda: self.player_mode or self.toggle_fullscreen())
                    break
        self._startup_done = True

    def _maybe_load_epg(self, header):
        """Bij het starten: de opgeslagen gids is jonger dan 4 uur -> niet opnieuw downloaden
        (scheelt bij grote gidsen veel tijd en data). 'Verversen' haalt hem altijd vers op."""
        fresh = self.epg is not None and time.time() - getattr(self, "_epg_at", 0) < self.AUTO_EPG_H * 3600
        if fresh and not getattr(self, "_force_epg", False):
            self._log_note("TV-gids uit de opslag gebruikt (jonger dan %d uur)" % self.AUTO_EPG_H)
            return
        self._force_epg = False
        self._load_epg_for(header)

    def _load_epg_for(self, header):
        epg_src = self.s["epg"] or (header or {}).get("url-tvg") or (header or {}).get("x-tvg-url") or ""
        epg_src = epg_src.split(",")[0].strip()
        if epg_src:
            self.load_epg(epg_src)

    def load_epg(self, src):
        ua = self.s["user_agent"] or None
        # Volgnummer: een oudere download (vorig account, of twee keer F5) mag een nieuwere gids
        # niet overschrijven en ook niet in de opslag van het nieuwe account belanden.
        gen = self._epg_gen = getattr(self, "_epg_gen", 0) + 1
        load_gen = getattr(self, "_load_gen", 0)

        extra = (self.s.get("epg_extra") or "").strip()

        def work():
            try:
                epg, err = core.Epg.load(src, ua), ""
            except Exception as e:
                epg, err = None, str(e)
            if epg is not None and extra:
                try:                      # tweede gidsbron: vult alleen zenders aan die nog niets hebben
                    epg.extra_added = epg.merge_extra(core.Epg.load(extra, ua))
                except Exception as e:
                    epg.extra_error = str(e)
            if gen == self._epg_gen and load_gen == getattr(self, "_load_gen", 0):
                self.bridge.epg_loaded.emit(epg, err)
        threading.Thread(target=work, daemon=True).start()

    def on_epg(self, epg, err):
        if err:
            self.statusBar().showMessage(f"TV-gids niet geladen: {err}", 8000)
            self._log_note(f"TV-gids laden mislukt: {err}")
            return
        if getattr(epg, "partial_error", ""):
            self._log_note(f"TV-gids had een fout, deels ingelezen: {epg.partial_error}")
        if not epg.progs:
            self._log_note("TV-gids is leeg: de provider levert geen programma's (binnen 7 dagen)")
        epg.manual = self.s.get("epg_map") or {}
        if getattr(epg, "extra_error", ""):
            self._log_note(f"extra TV-gids niet geladen: {epg.extra_error}")
        self.epg = epg
        self._epg_at = time.time()
        self._cache_save("epg", epg)
        self.statusBar().showMessage(f"TV-gids geladen ({len(epg)} programma's)", 5000)
        QTimer.singleShot(1500, self.apply_series_rules)
        self.list.viewport().update()
        if getattr(self, "strip", None) is not None:
            self.strip.refresh()
        if getattr(self, "guide", None) is not None and self.guide.isVisible():
            self.guide.rebuild()
        self.update_info()

    LIST_KEY = "\x01"          # groepen die met dit teken beginnen zijn eigen zenderlijsten

    def group_label(self, g):
        """Groepnaam zoals hij getoond wordt (netjes als 'Nette zendernamen' aan staat)."""
        if g and g.startswith(self.LIST_KEY):
            return "◆ " + g[1:]
        return tidy_group(g) if self.s.get("clean_names", True) else g

    # ------------------------------------------------------------ eigen zenderlijsten
    def user_lists(self):
        return self.s.setdefault("lists", [])

    def find_list(self, name):
        return next((l for l in self.user_lists() if l.get("name") == name), None)

    def new_list(self, first_url=None):
        name, ok = QInputDialog.getText(self, "Nieuwe zenderlijst", "Naam van de lijst (bijv. Sport, Nieuws, Kinderen):")
        name = (name or "").strip()
        if not ok or not name:
            return None
        if self.find_list(name):
            QMessageBox.information(self, "Zenderlijsten", f"Er is al een lijst '{name}'.")
            return None
        lst = {"name": name, "urls": [first_url] if first_url else []}
        self.user_lists().append(lst)
        save_settings(self.s)
        self.refresh_groups()
        if first_url:
            self.osd(f"Toegevoegd aan lijst '{name}'")
        return lst

    def toggle_in_list(self, name, url):
        lst = self.find_list(name)
        if lst is None:
            return
        if url in lst["urls"]:
            lst["urls"].remove(url)
            self.osd(f"Verwijderd uit lijst '{name}'")
        else:
            lst["urls"].append(url)
            self.osd(f"Toegevoegd aan lijst '{name}'")
        save_settings(self.s)
        self.refresh_groups()
        self.refresh_list()

    def move_in_list(self, name, url, delta):
        lst = self.find_list(name)
        if lst is None or url not in lst["urls"]:
            return
        k = lst["urls"].index(url)
        lst["urls"].pop(k)
        lst["urls"].insert(max(0, min(len(lst["urls"]), k + delta)), url)
        save_settings(self.s)
        self.refresh_list()

    def rename_list(self, name):
        lst = self.find_list(name)
        if lst is None:
            return
        new, ok = QInputDialog.getText(self, "Lijst hernoemen", "Nieuwe naam:", text=name)
        new = (new or "").strip()
        if ok and new and new != name and not self.find_list(new):
            lst["name"] = new
            save_settings(self.s)
            self.refresh_groups()

    def delete_list(self, name):
        lst = self.find_list(name)
        if lst is None:
            return
        if QMessageBox.question(self, "Lijst verwijderen",
                                f"Lijst '{name}' verwijderen? De zenders zelf blijven gewoon bestaan.") \
                == QMessageBox.Yes:
            self.user_lists().remove(lst)
            save_settings(self.s)
            self.refresh_groups()

    def list_submenu(self, menu, url):
        """'Zenderlijsten ▸' met een vinkje per lijst waar de zender in staat, en 'Nieuwe lijst…'."""
        sm = menu.addMenu(T.micon("list"), "Zenderlijsten")
        for l in self.user_lists():
            a = sm.addAction(l["name"], lambda n=l["name"]: self.toggle_in_list(n, url))
            a.setCheckable(True)
            a.setChecked(url in l["urls"])
        if self.user_lists():
            sm.addSeparator()
        sm.addAction("Nieuwe lijst…", lambda: self.new_list(url))
        return sm

    def refresh_groups(self):
        cur = self.group.currentText()
        hidden = set(self.s.get("hidden_groups", []))
        counts = {}
        for c in self.channels:            # telt én onthoudt de volgorde van de groepen (dict houdt volgorde)
            counts[c.group] = counts.get(c.group, 0) + 1
        groups = [g for g in counts if g and g not in hidden]
        self.group.blockSignals(True)
        counts["Alle zenders"] = sum(n for g, n in counts.items() if g not in hidden)
        favs = set(self.s["favorites"])
        counts["★ Favorieten"] = sum(1 for c in self.channels if c.url in favs)
        groups = sort_groups(groups, self.s.get("group_sort", "az"), self.s.get("group_first", ""))
        urls = {c.url for c in self.channels}
        lists = []
        for l in self.user_lists():
            key = self.LIST_KEY + l["name"]
            lists.append(key)
            counts[key] = sum(1 for u in l["urls"] if u in urls)
        self.group.set_groups(["Alle zenders", "★ Favorieten"] + lists + groups, counts, label=self.group_label)
        if self.overlay.isVisible():
            self.overlay.sync_groups()
        self._update_group_head()
        i = self.group.findText(cur)
        self.group.setCurrentIndex(i if i >= 0 else 0)
        self.group.blockSignals(False)
        self.refresh_list()

    def channels_in_group(self, g):
        """Zenderindexen van groep g (0 = alle zichtbare, 1 = favorieten in eigen volgorde)."""
        hidden = set(self.s.get("hidden_groups", []))
        if g == 1:
            pos = {c.url: i for i, c in enumerate(self.channels)}
            return [pos[u] for u in self.s["favorites"] if u in pos]
        if g == 0:
            return [i for i, c in enumerate(self.channels) if c.group not in hidden]
        gname = self.group.itemText(g)
        if gname.startswith(self.LIST_KEY):          # eigen zenderlijst, in eigen volgorde
            lst = self.find_list(gname[1:]) or {"urls": []}
            pos = {c.url: i for i, c in enumerate(self.channels)}
            return [pos[u] for u in lst["urls"] if u in pos]
        return [i for i, c in enumerate(self.channels) if c.group == gname]

    def visible_indices(self):
        q = self.search.text().strip().lower()
        out = self.channels_in_group(max(0, self.group.currentIndex()))
        if q:
            out = [i for i in out if q in self.channels[i].name.lower()]
        return out

    def refresh_list(self):
        self._update_group_head()
        self.fav_set = set(self.s["favorites"])
        self.list.setUpdatesEnabled(False)
        try:
            self._refresh_list()
        finally:
            self.list.setUpdatesEnabled(True)

    def _refresh_list(self):
        self.list.set_rows(self.visible_indices())
        if getattr(self, "strip", None) is not None:
            self.strip.refresh()
        r = self.list.row_of(self.current) if self.current is not None else -1
        if r >= 0:
            self.list.setCurrentRow(r)
        self.logos.clear_queue()
        self.logo_timer.start()

    def visible_rows(self, extra=15):
        vp = self.list.viewport().rect()
        top = self.list.indexAt(vp.topLeft()).row()
        bottom = self.list.indexAt(vp.bottomLeft()).row()
        if top < 0:
            return range(0)
        if bottom < 0:
            bottom = self.list.count() - 1
        return range(max(0, top - extra), min(self.list.count(), bottom + extra + 1))

    def load_visible_logos(self):
        """Logo's alleen ophalen voor de zenders die (bijna) in beeld zijn."""
        if not self.s["show_logos"]:
            return
        for r in self.visible_rows():
            i = self.list.channel_at(r)
            if i is not None and i < len(self.channels):
                logo = self.channels[i].logo
                if logo and logo not in self.logos.icons:
                    self.logos.icon(logo)          # zet hem in de wachtrij
        if self.current is not None:
            self.logos.icon(self.channels[self.current].logo)

    def on_logo(self, url):
        self.list.viewport().update()           # het model geeft het nieuwe logo vanzelf door
        if self.current is not None and self.channels[self.current].logo == url:
            self.update_info()

    def toggle_logos(self, on):
        self.s["show_logos"] = on
        self.list.setIconSize(LOGO_SIZE if on else QSize(0, 0))
        self.refresh_list()
        self.update_info()

    def list_menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        i = it.data(Qt.UserRole)
        m = QMenu(self)
        c = self.channels[i]
        fav = c.url in self.s["favorites"]
        ic = T.micon
        T.menu_header(m, f"{c.number}  {c.name}", "title")
        cur, _ = self.now_next(c)
        if cur:
            T.menu_header(m, cur[2] or "", "sub")
        m.addAction(ic("play"), "Kijken", lambda: self.play(i))
        m.addAction(ic("starfill" if fav else "star"),
                    "Verwijderen uit favorieten" if fav else "Toevoegen aan favorieten", lambda: self.toggle_fav(i))
        if fav and self.group.currentIndex() == 1:
            T.menu_header(m, "Volgorde favorieten")
            m.addAction("Bovenaan zetten", lambda: self.move_fav(c.url, -10 ** 6))
            m.addAction("Omhoog", lambda: self.move_fav(c.url, -1))
            m.addAction("Omlaag", lambda: self.move_fav(c.url, 1))
            m.addAction("Onderaan zetten", lambda: self.move_fav(c.url, 10 ** 6))
        self.list_submenu(m, c.url)
        if self.want_play and self.current is not None and self.current != i and self.vod is None:
            m.addAction(ic("zoom"), "Beeld-in-beeld (klein, zonder geluid)", lambda: self.open_pip(i))
        gsel = self.group.currentText()
        if gsel.startswith(self.LIST_KEY) and c.url in (self.find_list(gsel[1:]) or {}).get("urls", []):
            ln = gsel[1:]
            T.menu_header(m, f"Volgorde in '{ln}'")
            m.addAction("Bovenaan zetten", lambda: self.move_in_list(ln, c.url, -10 ** 6))
            m.addAction("Omhoog", lambda: self.move_in_list(ln, c.url, -1))
            m.addAction("Omlaag", lambda: self.move_in_list(ln, c.url, 1))
            m.addAction("Onderaan zetten", lambda: self.move_in_list(ln, c.url, 10 ** 6))
            m.addAction(f"Verwijderen uit '{ln}'", lambda: self.toggle_in_list(ln, c.url))
        if self.can_catchup(c, cur):
            m.addAction(ic("restart"), "Huidig programma vanaf het begin", lambda: self.catchup_play(i, cur))
        m.addAction(ic("search"), "Zoeken…", lambda: self.open_search())
        if self.epg is not None:
            m.addAction(ic("guide"), "Gids koppelen…", lambda: self.link_epg(i))
        if c.group:
            T.menu_header(m, "Groep")
            m.addAction(f"Groep '{self.group_label(c.group)}' verbergen", lambda: self.hide_group(c.group))
        m.addAction(ic("folder"), "Groepen tonen / verbergen…", self.manage_groups)
        m.exec(self.list.mapToGlobal(pos))

    def link_epg(self, i):
        """Zender zelf aan een gidszender koppelen (als de automatische koppeling niets of iets verkeerds vindt)."""
        if self.epg is None or not (0 <= i < len(self.channels)):
            return
        c = self.channels[i]
        choices = self.epg.channel_choices()
        d = QDialog(self)
        d.setWindowTitle(f"Gids koppelen — {c.name}")
        T.fit_to_screen(d, 520, 640)
        v = QVBoxLayout(d)
        lab = QLabel(f"Kies welke zender uit de TV-gids bij <b>{c.name}</b> hoort.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        q = QLineEdit()
        q.setPlaceholderText("Zoek in de gids…")
        v.addWidget(q)
        lw = QListWidget()
        v.addWidget(lw, 1)
        cur_cid = (self.s.get("epg_map") or {}).get(c.url)

        def fill(text=""):
            t = text.strip().lower()
            lw.clear()
            for name, cid in choices:
                if t and t not in name.lower() and t not in cid.lower():
                    continue
                it = QListWidgetItem(name if name == cid else f"{name}    ({cid})")
                it.setData(Qt.UserRole, cid)
                lw.addItem(it)
                if cid == cur_cid:
                    lw.setCurrentItem(it)
                if lw.count() >= 3000:
                    break
        q.textChanged.connect(fill)
        fill()
        if not cur_cid:
            q.setText(core.tidy_name(c.name)[0])
        bb = QDialogButtonBox()
        ok = bb.addButton("Koppelen", QDialogButtonBox.AcceptRole)
        rm = bb.addButton("Koppeling weghalen", QDialogButtonBox.DestructiveRole) if cur_cid else None
        bb.addButton("Annuleren", QDialogButtonBox.RejectRole)
        v.addWidget(bb)
        result = {}
        ok.clicked.connect(lambda: (result.update(cid=lw.currentItem().data(Qt.UserRole)) if lw.currentItem() else None,
                                    d.accept()))
        if rm is not None:
            rm.clicked.connect(lambda: (result.update(cid=None), d.accept()))
        bb.rejected.connect(d.reject)
        lw.itemDoubleClicked.connect(lambda it: (result.update(cid=it.data(Qt.UserRole)), d.accept()))
        if d.exec() != QDialog.Accepted or "cid" not in result:
            return
        mp = self.s.setdefault("epg_map", {})
        if result["cid"]:
            mp[c.url] = result["cid"]
        else:
            mp.pop(c.url, None)
        self.epg.manual = mp
        save_settings(self.s)
        self.list.viewport().update()
        self.update_info()
        self.osd("Gids gekoppeld" if result["cid"] else "Koppeling weggehaald")

    def move_fav(self, url, delta):
        favs = self.s["favorites"]
        if url not in favs:
            return
        k = favs.index(url)
        favs.pop(k)
        favs.insert(max(0, min(len(favs), k + delta)), url)
        self.refresh_list()

    def hide_group(self, gname):
        hg = self.s.setdefault("hidden_groups", [])
        if gname not in hg:
            hg.append(gname)
        self.refresh_groups()
        self.osd(f"Groep '{self.group_label(gname)}' verborgen (terugzetten: Groepen beheren)", 3000)

    def manage_groups(self):
        d = GroupManager(self)
        if d.exec() == QDialog.Accepted:
            self.s["hidden_groups"] = d.hidden()
            save_settings(self.s)
            self.refresh_groups()

    def group_menu(self, pos):
        it = self.group.itemAt(pos)
        m = QMenu(self)
        if it and self.group.row(it) > 1:
            gname = it.data(Qt.UserRole)
            if gname.startswith(self.LIST_KEY):
                m.addAction("Lijst hernoemen…", lambda: self.rename_list(gname[1:]))
                m.addAction("Lijst verwijderen…", lambda: self.delete_list(gname[1:]))
            else:
                m.addAction(f"Groep '{self.group_label(gname)}' verbergen", lambda: self.hide_group(gname))
        m.addAction("Nieuwe zenderlijst…", lambda: self.new_list())
        m.addAction("Groepen beheren…", self.manage_groups)
        m.exec(self.group.mapToGlobal(pos))

    def toggle_fav(self, i=None):
        i = self.current if i is None else i
        if i is None:
            return
        url = self.channels[i].url
        if url in self.s["favorites"]:
            self.s["favorites"].remove(url)
            self.osd("Verwijderd uit favorieten")
        else:
            self.s["favorites"].append(url)
            self.osd("★ Toegevoegd aan favorieten")
        self.refresh_list()

    # ------------------------------------------------------------ afspelen
    def on_item(self, it):
        """Klik = in de preview afspelen; nog een klik op dezelfde zender = volledig beeld."""
        i = it.data(Qt.UserRole)
        if i != self.current or self.vod is not None or not self.want_play:
            self.play(i)
        elif not self.player_mode:
            self.enter_player()

    def on_item_activated(self, it):
        i = it.data(Qt.UserRole)
        if i != self.current or self.vod is not None or not self.want_play:
            self.play(i)
        if not self.player_mode:
            self.enter_player()

    def play(self, i, retry=False, internal=False):
        if not self.player or not (0 <= i < len(self.channels)):
            return
        self.shifted = False
        self._slept = False
        self.video.idle = False
        c = self.channels[i]
        if not retry and not internal and not self.confirm_switch(c):
            return
        if retry and self.live_rec:
            self._next_record_part()
        if not retry:
            if self.current is not None and self.current != i:
                self.previous = self.current
            self.retries = 0
        self.current = i
        self.trick_stop()
        self.vod, self.vod_queue = None, []
        if not retry:
            hist = [u for u in self.s.get("history", []) if u != c.url]
            self.s["history"] = [c.url] + hist[:29]
        try:
            self.player["start"] = "none"
            self.player["user-agent"] = c.user_agent or self.s["user_agent"] or core.DEFAULT_UA
            self.player["referrer"] = c.referrer or ""
            self._af_for_stream()
            self.player["pause"] = False
            self.player.play(c.url)
        except Exception as e:
            self.statusBar().showMessage(f"Fout bij afspelen: {e}", 8000)
            return
        self.want_play, self.last_start = True, time.time()
        self.s["last_url"] = c.url
        if retry:
            self.loading.retry(self.retries)
        else:
            self.loading.start(f"{c.number}  {c.name}", (lambda u=c.logo: self.logos.pixmap(u)) if c.logo else None,
                               "zender", c.group or "")
        self.setWindowTitle(f"{c.number}  {c.name} — {APP_NAME}")
        if not retry:
            if getattr(self, "_zoom_url", None) != c.url:    # zelfde zender opnieuw (na HDR-wissel): zoom blijft staan
                self._zoom_url = c.url
                self.set_zoom(int(self.s["zoom_per_channel"].get(c.url, self.s["zoom_default"])), quiet=True,
                              own=c.url in self.s["zoom_per_channel"])
            self.update_info()
            if getattr(self, "strip", None) is not None:
                self.strip.refresh(follow=True)
            if self.ctl.isVisible() and not self.ctl._hiding:
                self.ctl.refresh()
            else:
                self.banner.show_channel()
            r = self.list.row_of(i)
            if r >= 0:
                self.list.blockSignals(True)
                self.list.setCurrentRow(r)
                self.list.blockSignals(False)

    def zap(self, delta):
        idx = self.visible_indices() or list(range(len(self.channels)))
        if not idx:
            return
        if self.current in idx:
            pos = (idx.index(self.current) + delta) % len(idx)
        else:
            pos = 0 if delta > 0 else len(idx) - 1
        self.play(idx[pos])

    def commit_digits(self):
        if not self.digits:
            return
        n = int(self.digits)
        self.digits = ""
        for i, c in enumerate(self.channels):
            if c.number == n:
                self.play(i)
                return
        self.osd(f"Zender {n} bestaat niet")

    def now_next(self, c, fetch=True):
        cur = nxt = None
        if self.epg:
            cur, nxt = self.epg.now_next(c)
        if cur or nxt or not self.xtream or c.stream_id is None:
            return cur, nxt
        if not fetch:  # zenderlijst: alleen wat al in het geheugen staat (geen duizenden verzoeken)
            hit = self.short_epg.get(c.stream_id)
            return core.now_next_from(hit[1]) if hit else (None, None)
        # Reserve: korte EPG van de Xtream-server voor deze zender
        hit = self.short_epg.get(c.stream_id)
        if hit and time.time() - hit[0] < 600:
            return core.now_next_from(hit[1])
        if not hit or time.time() - hit[0] >= 600:
            self.short_epg[c.stream_id] = (time.time(), hit[1] if hit else [])
            xt, sid = self.xtream, c.stream_id

            def work():
                try:
                    progs = xt.short_epg(sid)
                except Exception:
                    progs = []
                self.short_epg[sid] = (time.time(), progs)
                self.bridge.short_epg_loaded.emit()
            threading.Thread(target=work, daemon=True).start()
        return core.now_next_from(hit[1]) if hit else (None, None)

    @staticmethod
    def _fmt(p):
        return f"{p[0].astimezone():%H:%M}–{p[1].astimezone():%H:%M}  {p[2]}"

    def osd_title(self):
        c = self.channels[self.current]
        cur, nxt = self.now_next(c)
        lines = [f"{c.number}  {c.name}"]
        if cur:
            lines.append("Nu: " + self._fmt(cur))
        if nxt:
            lines.append("Straks: " + self._fmt(nxt))
        return "\n".join(lines)

    def update_info(self):
        if self.vod is not None:
            return self._update_vod_info()
        if self.current is None:
            return
        c = self.channels[self.current]
        pm = self.logos.pixmap(c.logo) if self.s["show_logos"] and c.logo else None
        if pm is None and self.s["show_logos"] and c.logo:
            self.logos.icon(c.logo)
        self.info_logo.setVisible(pm is not None)
        if pm is not None:
            self.info_logo.setPixmap(pm)
        self.info_chan.setText(f"{c.number}  {c.name}")
        cur, nxt = self.now_next(c)
        if cur:
            self.info.setText(cur[2] or "—")
            s0, e0 = cur[0].timestamp(), cur[1].timestamp()
            left_min = max(0, int(round((e0 - time.time()) / 60.0)))
            self.info_time.setText(f"{cur[0].astimezone():%H:%M} – {cur[1].astimezone():%H:%M}"
                                   + (f"   ·   nog {left_min} min" if left_min else ""))
            self.info_prog.setValue(int(1000 * max(0.0, min(1.0, (time.time() - s0) / max(1.0, e0 - s0)))))
            self.info_prog.show()
            self.info_desc.setText(cur[3][:600] if cur[3] else "")
        else:
            self.info.setText("Geen programma-informatie")
            self.info_time.setText("")
            self.info_prog.hide()
            self.info_desc.setText("")
        self.info_next.clear()
        upcoming = []
        if self.epg:
            now = time.time()
            upcoming = [p for p in self.epg._programmes(c) if p[0].timestamp() >= now][:8]
        if not upcoming and nxt:
            upcoming = [nxt]
        for p in upcoming:
            mins = int(round((p[1].timestamp() - p[0].timestamp()) / 60.0)) if p[1] else 0
            dur = (f"{mins // 60} u {mins % 60:02d} min" if mins >= 60 else f"{mins} min") if mins > 0 else ""
            self.info_next.addItem(f"{p[0].astimezone():%H:%M}     {p[2]}" + (f"     ·  {dur}" if dur else ""))
        self._next_title.setVisible(bool(upcoming))
        self.info_next.setVisible(bool(upcoming))

    def _update_vod_info(self):
        v = self.vod
        self.info_logo.hide()
        self.info_chan.setText({"movie": "Film", "series": "Serie", "catchup": "Terugkijken"}.get(v["meta"].get("kind"), "Opname"))
        self.info.setText(v["title"])
        pos, dur = self.prop("time-pos") or 0, self.prop("duration") or 0
        self.info_time.setText(f"{fmt_time(pos)} / {fmt_time(dur)}" if dur else "")
        self.info_prog.setVisible(bool(dur))
        if dur:
            self.info_prog.setValue(int(1000 * pos / dur))
        self.info_desc.setText("← → = 10 s terug/vooruit · Spatie = pauze" +
                               (" · N = volgende aflevering" if self.vod_queue else ""))
        self.info_next.clear()
        for _u, t, _m in self.vod_queue[:6]:
            self.info_next.addItem(t)
        self._next_title.setVisible(bool(self.vod_queue))
        self.info_next.setVisible(bool(self.vod_queue))

    # ------------------------------------------------------------ films en series afspelen
    def play_vod(self, url, title, meta, queue=None, from_start=False, start_at=None):
        if not self.player or not self.confirm_switch(None, "een film of serie starten"):
            return
        saved = self.s.setdefault("vod_pos", {}).get(url, {})
        pos = 0 if from_start else saved.get("pos", 0)
        if start_at is not None:
            pos = max(0, int(start_at))
        if saved.get("dur") and pos > saved["dur"] - 90 and start_at is None:
            pos = 0
        self.want_play = False
        self.trick_stop()
        self.video.idle = False
        self.vod = {"url": url, "title": title, "meta": dict(meta or {}), "started": time.time(), "saved": 0,
                    "resume": int(pos) if pos > 30 else 0, "tries": 0, "moved": time.time(), "seen": None}
        self.vod_queue = list(queue or [])
        # Hervatten: NIET via mpv's 'start=' (die eerste sprong tijdens het openen bleef bij sommige providers
        # eindeloos hangen - pauze/play deed dan niets). Eerst gewoon starten, en zodra het beeld loopt
        # doorspringen naar het hervatpunt. Dat is ook wat handmatig slepen met de tijdlijn deed.
        if pos > 30:
            self.vod["seek_to"] = int(pos)
        try:
            self.player["start"] = "none"
            self._af_for_stream()
            self.player["pause"] = False
            self.player.play(url)
        except Exception as e:
            self.statusBar().showMessage(f"Fout bij afspelen: {e}", 8000)
            return
        if getattr(self, "_zoom_url", None) != url:          # zelfde film opnieuw (na HDR-wissel): zoom blijft staan
            self._zoom_url = url
            self.set_zoom(int(self.s["zoom_default"]), quiet=True, own=False)
        self.setWindowTitle(f"{title} — {APP_NAME}")
        poster = (meta or {}).get("poster")

        def poster_pm(u=poster):
            ic = self.posters.icon(u) if u else None
            return ic.pixmap(self.posters.size) if ic else None
        self.loading.start(title, poster_pm if poster else None, "film",
                           f"Verder vanaf {fmt_time(pos)}  (Home = vanaf begin)" if pos > 30 else "")
        QTimer.singleShot(1200, lambda: self.banner.show_vod())
        if not self.player_mode:
            self._prev_page_vod = self.page_key()
            self.enter_player()
            self._prev_page = self._prev_page_vod
        self.update_info()

    def _save_vod_pos(self, v, pos, dur):
        """Hervatpunt van een film/aflevering onthouden (max. 200 titels)."""
        if v["meta"].get("kind") not in ("movie", "series") or not pos or not dur or pos <= 30 or dur - pos < 90:
            return
        store = self.s.setdefault("vod_pos", {})
        store[v["url"]] = dict({k: x for k, x in v["meta"].items() if k != "plot"},
                               pos=pos, dur=dur, title=v["title"], ts=time.time())
        v["saved"] = time.time()
        if len(store) > 200:
            for k in sorted(store, key=lambda k: store[k].get("ts", 0))[:len(store) - 200]:
                store.pop(k, None)

    def remove_resume(self, urls):
        """Titels uit 'Verder kijken' halen (hun kijkpositie vergeten)."""
        store = self.s.setdefault("vod_pos", {})
        n = sum(1 for u in urls if store.pop(u, None) is not None)
        if not n:
            return
        self.save_now()
        self.home.refresh()
        for page in (self.films, self.series):
            if page.items:
                page.reload_resume()
        self.osd(f"{n} titel{'s' if n != 1 else ''} uit Verder kijken gehaald", 2500)

    def _vod_tick(self):
        """Hervatpunt bijhouden; bij het einde de volgende aflevering starten."""
        v = self.vod
        if v is None:
            return
        pos, dur = self.prop("time-pos"), self.prop("duration")
        idle = self.prop("idle-active")
        if self._vod_watchdog(v, pos, idle):
            return
        store = self.s.setdefault("vod_pos", {})
        if pos and dur:
            v["last_pos"], v["last_dur"] = pos, dur
            if dur - pos < 90:
                store.pop(v["url"], None)
                if v["url"] not in self.s.setdefault("vod_watched", []):
                    self.s["vod_watched"].append(v["url"])
            elif pos > 30 and time.time() - v["saved"] > 10:
                self._save_vod_pos(v, pos, dur)
        if idle and time.time() - v["started"] > 5:
            eov = bool(self.sleep and self.sleep.get("mode") == "eov")
            if v.get("last_dur") and v["last_dur"] - v.get("last_pos", 0) < 90 and self.vod_queue:
                if eov:                         # slaaptimer 'na deze aflevering': niet aan de volgende beginnen
                    return self.sleep_fire()
                self.next_episode()
            elif v.get("last_pos"):
                self.vod = None
                if self.player_mode:
                    self.exit_player()
                if eov:
                    self.sleep_fire()
            if self.page_key() == "home":
                self.home.refresh()
        if self.info_bar.isVisible():
            self._update_vod_info()

    def _perf_adapt(self):
        """4K (vaak HDR, hoge bitrate): de zwaarste beeldstappen tijdelijk lichter, zodat het soepel start en
        loopt. Op een 360 Hz-scherm moet mpv met 'beweging vloeiend maken' elk beeld tot 360× per seconde
        opnieuw opbouwen - bij 4K HDR werd dat te veel (mpv.log: 'Audio/Video desynchronisation')."""
        if not self.player or self.video.idle:
            return
        vp = self.prop("video-params") or {}
        h = vp.get("h") or 0
        if not h:
            return
        light = bool(h >= 1800 and self.s.get("auto_4k", True))    # alleen 4K-beeld, zoals voor 7.8.9
        if light == getattr(self, "_perf_light", None):
            return
        self._perf_light = light
        s = self.s
        q = QUALITY.get(s.get("quality", "hoog"), QUALITY["hoog"])[1]
        hz = self.prop("display-fps") or 0
        if light:
            opts = {"cscale": "spline36" if q.get("cscale") != "bilinear" else "bilinear",
                    "deband": "no",
                    "interpolation": "no" if (hz > 150 or not s["interpolation"]) else "yes"}
        else:
            opts = {"cscale": q.get("cscale", "spline36"), "deband": q.get("deband", "yes"),
                    "interpolation": "yes" if s["interpolation"] else "no"}
        for k, v in opts.items():
            try:
                self.player.command_async("set", k, v)
            except Exception:
                pass
        if light and (s["interpolation"] or q.get("deband") == "yes"):
            self._log_note(f"4K-beeld: lichtere instellingen "
                           f"(scherm {hz:.0f} Hz, vloeiend {opts['interpolation']})")

    def _vod_kick(self, why="VSR"):
        v = self.vod
        if v is None or not self.player:
            return
        pos = self.prop("time-pos")
        if pos is None:
            return
        try:
            self.player.command_async("seek", f"{max(0.0, float(pos)):.2f}", "absolute+exact")
            v["moved"] = time.time()
        except Exception:
            pass

    def _vod_nudge(self, v, pos, now):
        """Film staat geladen maar de tijd loopt niet (bijv. nadat RTX VSR of de shaders er tijdens het starten
        bij kwamen): mpv een 'duwtje' geven met een seek naar de huidige plek - precies wat de gebruiker
        anders zelf met de tijdlijn deed. Geeft True terug als er net geduwd is."""
        # Alleen ingrijpen bij een film die al liep, of bij een sprong die wij zelf gaven. Tijdens het openen
        # en het eerste bufferen niet: een sprong zet dat bufferen weer op nul (dat maakte het starten trager).
        if not v.get("running") and not v.get("seek_target"):
            # Nog nooit gelopen. Alleen ingrijpen als er wél al genoeg binnen is (buffer gevuld) maar de tijd
            # niet loopt: dan hangt hij echt. Tijdens het gewone laden (buffer nog leeg) blijven we ervan af.
            first = v.get("first_pos_at")
            if (first and now - first > 1.5 and v.get("start_nudges", 0) < 2 and not self.prop("seeking")
                    and not self.prop("paused-for-cache") and (self.prop("demuxer-cache-duration") or 0) >= 2
                    and now - v.get("nudged_at", 0) > 3):
                v["start_nudges"] = v.get("start_nudges", 0) + 1
                v["nudged_at"] = now
                self._vod_kick()
                self._log_note(f"film startte niet (buffer vol, tijd stil, VSR {self.vsr_state() or 'uit'}): "
                               f"duwtje gegeven: {v.get('title')}")
                return True
            return False
        if self.prop("seeking"):
            # Een sprong die blijft hangen (pauze/play doet dan niets): na 5 s dezelfde sprong opnieuw geven
            since = v.setdefault("seek_since", now)
            if now - since > 5 and v.get("nudges", 0) < 4 and now - v.get("nudged_at", 0) > 5:
                target = v.get("seek_target") or pos or v.get("resume") or 0
                try:
                    self.player.command_async("seek", f"{max(0.0, float(target)):.2f}", "absolute")
                except Exception:
                    return False
                v["nudges"] = v.get("nudges", 0) + 1
                v["nudged_at"] = v["seek_since"] = now
                self._log_note(f"sprong bleef hangen, opnieuw gesprongen naar {float(target):.0f} s: {v.get('title')}")
                return True
            v["moved"] = now
            return False
        v.pop("seek_since", None)
        if not v.get("running"):
            return False
        buffering = bool(self.prop("paused-for-cache"))
        wait = 8.0 if buffering else 2.5
        if now - v["moved"] < wait or v.get("nudges", 0) >= 3 or now - v.get("nudged_at", 0) < 4:
            return False
        if self.prop("duration") is None and pos is None:
            return False                              # nog niet eens geopend: daar is de gewone herstart voor
        target = pos if pos is not None else (v.get("resume") or 0)
        try:
            self.player.command_async("seek", f"{max(0.0, float(target)):.2f}", "absolute+exact")
        except Exception:
            return False
        v["nudges"] = v.get("nudges", 0) + 1
        v["nudged_at"] = now
        self._log_note(f"film kwam niet op gang, duwtje gegeven (seek naar {target:.0f} s, "
                       f"{'buffer' if buffering else 'stil'}, VSR {self.vsr_state() or 'uit'}): {v.get('title')}")
        return True

    def _probe_vod(self, v):
        ua = self.s["user_agent"] or core.DEFAULT_UA

        def work():
            code, why = core.probe_url(v["url"], ua)
            if code in (401, 403, 404, 410, 451):
                self.bridge.call.emit(lambda: self._vod_unavailable(v, code, why))
        threading.Thread(target=work, daemon=True).start()

    def _vod_unavailable(self, v, code, why):
        if self.vod is not v:
            return
        try:
            with open(ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} [melding] provider levert deze titel niet "
                        f"(fout {code}): {v['title']}\n")
        except OSError:
            pass
        try:
            self.player.command("stop")
        except Exception:
            pass
        self.vod = None
        self.video.idle = True
        self.video.update()
        if self.player_mode:
            self.exit_player()
        QMessageBox.information(self, "Film / aflevering niet beschikbaar",
                                f"{v['title']}\n\n{why}\n\nDit ligt bij je provider, niet aan ZoomTV. "
                                "Probeer het later nog eens, of kies een andere titel.")

    def _vod_watchdog(self, v, pos, idle):
        """Film/aflevering die niet op gang komt (vooral bij hervatten): opnieuw proberen in plaats van stilstaan.
        Geeft True terug als er ingegrepen is."""
        now = time.time()
        if pos is not None and pos != v.get("seen"):
            if v.get("seen") is not None and pos > v["seen"]:
                v["running"] = True                    # de tijd loopt echt (niet alleen 'geopend')
            v["seen"], v["moved"] = pos, now
            v.setdefault("first_pos_at", now)
            if v.get("seek_to") and (pos > 0.3 or now - v["first_pos_at"] > 1.5):   # eerst starten, dan doorspringen
                try:
                    target = v.pop("seek_to")
                    v["seek_target"] = target
                    self.player.command_async("seek", str(target), "absolute")
                except Exception:
                    pass
            return False
        if self._opt("pause") or getattr(self, "trick_speed", 0):
            v["moved"] = now
            return False
        if not idle and self._vod_nudge(v, pos, now):
            return False
        never_started = not v.get("last_pos")
        failed = (idle and never_started and now - v["started"] > 4) or \
                 (not idle and now - v["moved"] > (20 if never_started else 25))
        if not failed:
            return False
        v["tries"] += 1
        url, resume = v["url"], v.get("resume", 0) or int(v.get("last_pos") or 0)
        if v["tries"] == 1 and not v.get("probed"):
            # eerst vragen wat de server zegt: bestaat de film niet (404) of geen toegang, dan heeft opnieuw
            # proberen geen zin en zeggen we dat meteen
            v["probed"] = True
            self._probe_vod(v)
        try:
            with open(ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} [melding] film/aflevering komt niet op gang "
                        f"(poging {v['tries']}, hervatten op {resume} s, gestopt={bool(idle)}): {v['title']}\n")
        except OSError:
            pass
        # Dolby/DTS 'onbewerkt doorgeven' kan dit geluidsapparaat niet (bijv. een virtueel apparaat zoals
        # SteelSeries Sonar): mpv valt dan terug op gewoon geluid en blijft soms hangen. Dan dit apparaat op
        # 'Standaard' zetten (mpv decodeert zelf) en opnieuw proberen.
        if self.audio_mode() != "pcm" and (not self.prop("current-ao") or not self.prop("audio-params")):
            dev = self.s.get("audio_device") or "auto"
            self._log_note(f"geluid doorgeven lukte niet op {self.audio_dev_name(dev)} "
                           f"(stand {self.audio_mode()}): omgezet naar Standaard")
            self.set_audio_mode("pcm", dev)
            self.osd(f"{self.audio_dev_name(dev)} kan Dolby/DTS niet onbewerkt doorgeven.\n"
                     "Geluid omgezet naar 'Standaard' (ZoomTV decodeert zelf) - opnieuw starten…", 5000)
            v["tries"] = 0
        try:
            self.player.command("stop")
        except Exception:
            pass
        if v["tries"] <= 1:
            # verse verbinding: even wachten zodat de server de vorige verbinding heeft losgelaten (max. 1 verbinding)
            self.osd("Komt niet op gang… opnieuw proberen", 3000)
            start, v["seek_to"] = "none", (resume or None)
        elif v["tries"] == 2 and resume:
            self.osd(f"Opnieuw: eerst starten, dan doorspoelen naar {fmt_time(resume)}…", 4000)
            start, v["seek_to"] = "none", resume
        else:
            self.osd("Deze film/aflevering wil niet starten.\nProbeer later opnieuw, of kies 'Diagnose kopiëren' (menu Help).",
                     8000)
            self.vod = None
            self.video.idle = True
            self.video.update()
            if self.player_mode:
                self.exit_player()
            return True

        def again():
            if self.vod is not v:
                return
            try:
                self.player["start"] = start
                self._af_for_stream()
                self.player["pause"] = False
                self.player.play(url)
            except Exception:
                pass
            v["started"] = v["moved"] = time.time()
            v["seen"] = None
        v["started"] = v["moved"] = now + 3      # niet meteen weer ingrijpen
        QTimer.singleShot(2500, again)
        return True

    def next_episode(self):
        if not self.vod_queue:
            return
        url, title, meta = self.vod_queue[0]
        rest = self.vod_queue[1:]
        if self.vod:
            self.s.setdefault("vod_pos", {}).pop(self.vod["url"], None)
        self.play_vod(url, title, meta, queue=rest)

    def _loading_check(self, idle):
        """Laadkaart weghalen zodra er echt iets speelt (of als er niets meer hoeft te spelen)."""
        ld = self.loading
        if not ld.active:
            return
        if self.vod is not None:
            if self.vod.get("running"):
                ld.done()
            return
        if not self.want_play:
            ld.done()
            return
        if idle:
            return
        started = (self.prop("time-pos") is not None and not self.prop("paused-for-cache")
                   and (self.prop("video-params") or self.prop("audio-params")) and self.prop("core-idle") is False)
        if started:
            self.retries = 0
            ld.done()

    def poll(self):
        p = self.player
        if not p:
            return
        idle = self.prop("idle-active")
        if bool(idle) != self.video.idle:           # niets meer aan het spelen: zwart tekenen
            self.video.idle = bool(idle)
            self.video.update()
        if self.vod is not None:
            self._vod_tick()
        self.status_osd.refresh()
        self.update_hdr()
        self._flip_tick()
        if time.time() - getattr(self, "_rr_changed_at", 0) > 3:      # na een Hz-wissel eerst even rust
            self.update_vsr()
        self._apply_shaders()                       # AI-opschaling hangt af van het beeldtype (SDR/HDR)
        self._auto_refresh()
        self._perf_adapt()
        self._check_passthrough()
        self._freeze_watchdog()
        if self._buffer_watchdog():
            return
        if self.banner.isVisible():
            self.banner.update()
        if self.mini.isVisible():
            self.mini.update()
        self._loading_check(idle)
        # opnieuw verbinden: eerst snel, daarna rustiger (niet elke 4 s de provider bestoken)
        wait = 4 if self.retries < 3 else min(20, 4 + 4 * (self.retries - 2))
        if idle and self.want_play and self.current is not None and self.vod is None and time.time() - self.last_start > wait:
            self.retries += 1
            self.statusBar().showMessage(f"Verbinding verbroken — opnieuw verbinden (poging {self.retries})…", 4000)
            self.play(self.current, retry=True)
            return

        self.update_superzoom()

        g = self.prop
        bits = []
        vp = g("video-params")
        if vp:
            bits.append(f"{vp.get('w')}×{vp.get('h')}")
        fps = g("container-fps") or g("estimated-vf-fps")
        if fps:
            bits.append(f"{fps:.3g} fps")
        vc = g("video-codec-name") or g("video-format")
        hw = g("hwdec-current")
        if vc:
            bits.append(f"{vc}" + (f" ({hw})" if hw and hw != "no" else " (software)"))
        ac = g("audio-codec-name")
        ap = g("audio-params")
        if ac:
            ch = ap.get("hr-channels") or ap.get("channel-count") if ap else ""
            bits.append(f"{ac} {ch}".strip())
        hdr = self.hdr_info()
        if hdr:
            bits.append(hdr)
        br = g("video-bitrate")
        if br:
            bits.append(f"{br / 1e6:.1f} Mbit/s")
        cache = g("demuxer-cache-duration")
        if cache is not None:
            bits.append(f"buffer {cache:.1f} s")
        if g("paused-for-cache"):
            bits.append("BUFFEREN…")
        self.tech.setText("   ·   ".join(bits))

    # ------------------------------------------------------------ superzoom
    def next_zoom(self):
        self.set_zoom((self.zoom_mode + 1) % len(ZOOM_MODES), remember=True)

    def _screen_wide(self):
        """True als ZoomTV op een breed scherm staat (21:9, zoals de 34"); False op 16:9 of smaller."""
        try:
            g = self.screen().geometry()
            return g.width() / g.height() >= 2.0
        except Exception:
            return True

    def set_zoom(self, mode, remember=False, quiet=False, auto=False, own=True):
        p = self.player
        if not p:
            return
        req = mode
        # own=False: zender/film zonder eigen zoomstand (standaardstand). Op het 16:9-scherm dan niet vergeten dat het
        # brede scherm op Superzoom stond; anders kwam het na zappen op de ASUS op de 34" niet meer terug.
        if not auto and (self._screen_wide() or (quiet and mode != 1 and own)):
            self._sz_wide_back = False       # zelf gekozen op het brede scherm / zender met eigen, andere stand
        if mode == 1 and not self._screen_wide():
            # Superzoom is voor het brede scherm. Op een 16:9-scherm: Normaal, en terug op het brede
            # scherm vanzelf weer Superzoom.
            self._sz_wide_back = True
            mode = 0
            if not quiet:
                self.osd("Zoom: Normaal (Superzoom alleen op het brede scherm)")
                quiet = True
        self.zoom_mode = mode
        self.crop_gen += 1
        self.clear_superzoom()
        self._set_aspect_override(None)
        for k, v in (("panscan", 0.0), ("keepaspect", True), ("video-zoom", 0.0),
                     ("video-pan-x", 0.0), ("video-pan-y", 0.0), ("video-crop", "")):
            try:
                p[k] = v
            except Exception:
                pass
        try:
            if mode == 1:
                self._sz_a = None
                self.update_superzoom()
            elif mode == 2:
                p["panscan"] = 1.0
            elif mode == 3:
                p["panscan"] = 0.5
            elif mode == 4:
                self._sz_a = None
                self.update_superzoom()
            elif mode == 5:
                gen = self.crop_gen
                QTimer.singleShot(2500 if quiet else 100, lambda: self.start_autocrop(gen))
        except Exception:
            pass
        if remember and self.current is not None:
            self.s["zoom_per_channel"][self.channels[self.current].url] = req   # gekozen stand, niet de 16:9-vervanging
        if not quiet:
            self.osd(f"Zoom: {ZOOM_MODES[mode]}")

    def _zoom_for_screen(self):
        """Na een schermwissel: de zoomstand bij het scherm laten passen."""
        wide = self._screen_wide()
        if not wide and self.zoom_mode == 1:
            self.set_zoom(1, quiet=True, auto=True)          # wordt op dit scherm Normaal
            self.osd("Zoom: Normaal (16:9-scherm)", 1500)
            self._log_note("16:9-scherm: Superzoom -> Normaal")
        elif wide and self.zoom_mode == 0 and getattr(self, "_sz_wide_back", False):
            self._sz_wide_back = False
            self.set_zoom(1, quiet=True, auto=True)
            self.osd("Zoom: Superzoom (breed scherm)", 1500)
            self._log_note("breed scherm: weer Superzoom")
        else:
            self.update_superzoom()

    def clear_superzoom(self):
        if getattr(self, "_sz_a", None) is not None and self.player:
            self._sz_path = None
            self._apply_shaders()
            self._set_aspect_override(None)
        self._sz_a = None

    def _apply_shaders(self):
        """Alle shaders samen: eerst AI-opschaling (LUMA), daarna Superzoom (op het geschaalde beeld)."""
        p = self.player
        if not p:
            return
        paths = []
        ai = self.s.get("ai_shader") or ""
        gamma = (self.prop("video-params") or {}).get("gamma") or ""
        # AI-opschaling alleen bij bekend, gewoon (SDR-)beeld waar VSR het niet al doet. Niet bij HDR: bij HLG zit
        # de helderheid van het scherm ín de shader, dus elke HDR-wissel liet Direct3D alle 6 stappen opnieuw
        # vertalen (6 x 4 s, beeld staat stil - gemeten 22 dec 2026). En niet alvast vóórdat VSR erbij komt.
        if ai and gamma and gamma not in ("pq", "hlg") and not self.vsr_state() and not self._vsr_want():
            ap = os.path.join(RES_DIR, "shaders", ai)
            if os.path.exists(ap):
                paths.append(ap)
        if getattr(self, "_sz_path", None):
            paths.append(self._sz_path)
        joined = os.pathsep.join(paths)
        if joined == getattr(self, "_shaders_now", None):
            return
        self._shaders_now = joined
        self._shaders_changed_at = time.time()
        try:
            p.command_async("set", "glsl-shaders", joined)
        except Exception as e:
            self.osd(f"Shader-fout: {e}", 4000)

    def _set_aspect_override(self, aspect):
        """Laat mpv het beeld in deze verhouding tonen.
        Sinds 7.8.9 via video-scale-x/-y: dat is alleen een tekenstap. 'video-aspect-override' liet mpv bij elke
        verandering (zijbalk/gids open of dicht, venster groter/kleiner) de hele videoketen opnieuw opbouwen,
        incl. RTX VSR - daarbij viel een beeld weg en op het tweede scherm liepen beeld en geluid uit de pas."""
        p = self.player
        if not p:
            return
        sx = sy = 1.0
        if aspect:
            vp = self.prop("video-dec-params") or self.prop("video-params") or {}
            try:
                va = float(vp.get("aspect") or (vp["w"] / vp["h"]))
            except Exception:
                va = 0.0
            if va > 0:
                if aspect >= va:
                    sx = aspect / va        # beeld past in de hoogte: breder trekken tot de vensterbreedte
                else:
                    sy = va / aspect        # beeld past in de breedte: hoger trekken tot de vensterhoogte
        want = (id(p), round(sx, 5), round(sy, 5))      # id: na een nieuwe speler opnieuw zetten
        if want == getattr(self, "_vscale", None):
            return
        try:
            p.command_async("set", "video-scale-x", f"{sx:.5f}")
            p.command_async("set", "video-scale-y", f"{sy:.5f}")
            self._vscale = want
            if getattr(self, "_aspect_ov", False):     # oude manier eventueel nog actief: opruimen
                p.command_async("set", "video-aspect-override", "no")
                self._aspect_ov = False
            return
        except Exception:
            pass
        # oudere mpv zonder video-scale-x/-y: zoals voorheen
        for v in ([f"{aspect:.5f}"] if aspect else ["no", "-1"]):
            try:
                self.player["video-aspect-override"] = v
                self._aspect_ov = bool(aspect)
                return
            except Exception:
                pass

    def update_superzoom(self):
        """Past de shader aan op schermverhouding, video-verhouding en sterkte."""
        p = self.player
        if not p or self.zoom_mode not in (1, 4):
            return
        # Oorspronkelijke verhouding van de decoder: "video-params" bevat al onze eigen override
        vp = self.prop("video-dec-params") or self.prop("video-params")
        if not vp or self.video.height() <= 0:
            return
        sa = self.video.width() / self.video.height()
        if self.zoom_mode == 4:  # Uitrekken: hele venster vullen, zonder shader
            key = ("stretch", round(sa, 4), round(float(vp.get("aspect") or 0), 4))
            if self._sz_a != key:
                self._set_aspect_override(sa)
                self._sz_a = key
            return
        crop = max(0, min(20, int(self.s["superzoom_crop"]))) / 100.0
        va = (vp.get("aspect") or (vp["w"] / vp["h"])) / (1.0 - crop)  # na bijsnijden is het beeld breder
        a = max(1.0, superzoom_slope(sa, va, self.s["superzoom_strength"] / 100.0))
        key = (round(a, 3), crop, round(sa, 4), round(va, 4))
        if a <= 1.01 and crop == 0:  # video is al net zo breed als het scherm: gewoon normaal tonen
            if self._sz_a not in (None, 0.0):
                self.clear_superzoom()
            self._sz_a = 0.0
            return
        if self._sz_a is not None and self._sz_a == key:
            return
        # Eigen bestandsnaam per instelling: mpv cachet shaders op bestandsnaam en
        # zou een aangepast bestand met dezelfde naam niet opnieuw inlezen.
        sdir = os.path.join(SETTINGS_DIR, "shaders")
        os.makedirs(sdir, exist_ok=True)
        fname = f"superzoom_{int(round(a * 1000))}_{int(round(crop * 100))}.glsl"
        path = os.path.join(sdir, fname)
        if not os.path.exists(path):
            with open(path, "w", encoding="ascii") as f:
                f.write(SUPERZOOM_SHADER % {"a": a, "c": crop})
        try:
            self._set_aspect_override(sa)   # beeld vult het venster; de shader doet de niet-lineaire verdeling
            self._sz_path = path
            self._apply_shaders()
            self._sz_a = key
        except Exception as e:
            self.osd(f"Superzoom-shader fout: {e}")

    def superzoom_crop(self, d):
        if self.zoom_mode != 1:
            self.set_zoom(1, remember=True)
        v = max(0, min(20, int(self.s["superzoom_crop"]) + d))
        self.s["superzoom_crop"] = v
        self._sz_a = None
        self.update_superzoom()
        self.osd(f"Superzoom: boven/onder bijsnijden {v}%", 1200)

    def superzoom_strength(self, d):
        if self.zoom_mode != 1:
            self.set_zoom(1, remember=True)
        v = max(0, min(100, int(self.s["superzoom_strength"]) + d))
        self.s["superzoom_strength"] = v
        self._sz_a = None
        self.update_superzoom()
        self.osd(f"Superzoom-sterkte {v}%", 1200)

    def start_autocrop(self, gen):
        p = self.player
        if gen != self.crop_gen or not p:
            return
        try:
            self._hwdec_before = p["hwdec"]
            if (self.s.get("hwdec_mode") or "auto-safe") != "no":
                p["hwdec"] = "auto-copy-safe"  # cropdetect heeft de frames in het geheugen nodig
            p.command("vf", "add", "@zcd:lavfi=[cropdetect=limit=24:round=2:reset=0]")
        except Exception as e:
            self.osd(f"Auto-bijsnijden niet mogelijk: {e}")
            return
        QTimer.singleShot(2000, lambda: self.finish_autocrop(gen))

    def finish_autocrop(self, gen):
        p = self.player
        md = None
        try:
            md = self.prop("vf-metadata/zcd")
        except Exception:
            pass
        try:
            p.command("vf", "remove", "@zcd")
        except Exception:
            pass
        try:
            p["hwdec"] = self._hwdec_before
        except Exception:
            pass
        if gen != self.crop_gen:
            return
        try:
            w, h = int(md["lavfi.cropdetect.w"]), int(md["lavfi.cropdetect.h"])
            x, y = int(md["lavfi.cropdetect.x"]), int(md["lavfi.cropdetect.y"])
            vp = self.prop("video-params")
            if w > 0 and h > 0 and (w < vp["w"] - 8 or h < vp["h"] - 8):
                p["video-crop"] = f"{w}x{h}+{x}+{y}"
                self.osd(f"Zwarte balken weggesneden ({w}×{h})")
            else:
                self.osd("Geen zwarte balken gevonden")
        except Exception:
            self.osd("Geen zwarte balken gevonden")

    def manual_zoom(self, d):
        try:
            self.player["video-zoom"] = round(self.player["video-zoom"] + d, 3)
            self.osd(f"Zoom {2 ** self.player['video-zoom'] * 100:.0f}%")
        except Exception:
            pass

    def pan(self, dx, dy):
        try:
            if dx:
                self.player["video-pan-x"] = round(self.player["video-pan-x"] + dx, 3)
            if dy:
                self.player["video-pan-y"] = round(self.player["video-pan-y"] + dy, 3)
        except Exception:
            pass

    def reset_manual(self):
        for k in ("video-zoom", "video-pan-x", "video-pan-y"):
            try:
                self.player[k] = 0.0
            except Exception:
                pass
        self.osd("Zoom gereset")

    # ------------------------------------------------------------ overige acties
    def toggle_fullscreen(self):
        """F / dubbelklik: kijkmodus (alleen beeld, scherm vullend) aan/uit."""
        if self.player_mode:
            self.exit_player()
        else:
            self.enter_player()

    def enter_player(self):
        if self.player_mode:
            return
        self.player_mode = True
        self._prev_page = self.page_key()
        self._win_was_fs = self.isFullScreen()
        self._was_max = self.isMaximized()
        if not self._win_was_fs:
            self._geo_before_fs = self.saveGeometry()
        self._split_sizes = self.split.sizes()
        self.stack.setCurrentWidget(self.split)
        self.topbar.hide()
        self.sidebar.hide()
        # zenderlijst naar de zwevende overlay aan de linkerrand (groepen daar als keuzelijst erboven)
        self.groups_col.hide()
        self.overlay.body.layout().insertWidget(1, self.side, 1)
        self.group_head.hide()                 # de overlay heeft al een groepkeuze bovenaan (niet dubbel tonen)
        self.side.show()
        self.strip.hide()
        self.info_bar.hide()
        # Met de HDR-flip-modus zet Windows een beeld dat het héle scherm bedekt rechtstreeks op het scherm
        # ('independent flip'), buiten de vensterbeheerder om - en dan verdwijnen onze eigen schermpjes
        # (tijdbalk, zenderbalk). Eén zwarte pixelrij onderaan voorkomt dat: het beeld bedekt dan niet precies
        # het hele scherm, en Windows tekent onze balken er weer gewoon overheen.
        bottom = 1 if getattr(self, "_flip_on", False) else 0
        self._right_layout.setContentsMargins(0, 0, 0, bottom)
        if bottom:      # die pixelrij zwart, niet in de kleur van de app
            self.right_col.setObjectName("RightCol")
            self.right_col.setAttribute(Qt.WA_StyledBackground, True)
            self.right_col.setStyleSheet("#RightCol { background: #000000; }")
        self.split.setHandleWidth(0)
        self.vsplit.setHandleWidth(0)
        self.statusBar().hide()
        if not self._win_was_fs:
            self.showFullScreen()
        self.video.setFocus()
        self._last_move = time.time()          # cursor nog 3 s zichtbaar na het wisselen
        self._move_anchor = None
        self.edge_timer.start()
        self.hide_osds()
        QTimer.singleShot(250, self._place_catcher)
        QTimer.singleShot(400, lambda: self.vod is None and self.current is not None
                          and not (self.ctl.isVisible() and not self.ctl._hiding) and self.banner.show_channel(3500))

    def exit_player(self):
        if not self.player_mode:
            return
        if self.osd_edit and self.layout_editor:
            self.layout_editor.finish()
        self.player_mode = False
        self.set_cursor_hidden(False)
        self.catcher.hide()
        self.hide_osds()
        self.overlay.hide()
        self.split.insertWidget(self.live_order().index("channels"), self.side)
        self.list.setUniformItemSizes(False)     # regels weer op de normale hoogte (niet die van de mini-gids)
        self.list.setUniformItemSizes(True)
        self.list.doItemsLayout()
        self.group_head.setVisible(not self.s.get("groups_column", False))
        self.side.show()
        self.groups_col.setVisible(bool(self.s.get("groups_column", False)))
        if self.live_extra is not None:
            self.live_extra.show()
        self._right_layout.setContentsMargins(4, 10, 10, 10)
        self.right_col.setStyleSheet("")
        self.split.setHandleWidth(8)
        self.vsplit.setHandleWidth(8)
        if getattr(self, "_split_sizes", None):
            self.split.setSizes(self._split_sizes)
        self.topbar.show()
        self.sidebar.show()
        self.statusBar().show()
        if not getattr(self, "_win_was_fs", False):
            self.showNormal()
            if getattr(self, "_was_max", False):
                self.showMaximized()
        self.go(getattr(self, "_prev_page", "live") if self.vod is None else getattr(self, "_prev_page", "live"))
        self.update_info()

    def toggle_window_fs(self):
        """F11: het hele programma (elke pagina) volledig scherm."""
        if self.player_mode:
            return self.exit_player()
        if self.isFullScreen():
            self.showNormal()
            if getattr(self, "_was_max_w", False):
                self.showMaximized()
        else:
            self._was_max_w = self.isMaximized()
            self._geo_before_fs = self.saveGeometry()
            self.showFullScreen()

    def apply_quality_profile(self, key):
        """Kwaliteitsprofiel meteen toepassen (rechtsklik → Beeld → Kwaliteitsprofiel)."""
        label, v = QUALITY_PROFILES[key]
        self.s.update(v)
        self.s["hwdec"] = v.get("hwdec_mode", "auto-safe") != "no"
        try:
            save_settings(self.s)
        except OSError:
            pass
        self.apply_settings()
        self.osd(f"Kwaliteit: {label}", 2500)

    # ------------------------------------------------------------ verversingssnelheid monitor
    def screen_device(self):
        try:
            return dmodes.device_for(self.screen())
        except Exception:
            return None

    def apply_refresh_setting(self, quiet=False):
        """Instelling 'refresh_mode': '' = niet aanpassen, 'auto' = per zender, of een vast getal (Hz)."""
        mode = str(self.s.get("refresh_mode") or "")
        dev = self.screen_device()
        if not dmodes.AVAILABLE or not dev:
            return
        if mode.isdigit():
            self._set_hz(int(mode), quiet=quiet, why="vast ingesteld")
        elif mode == "" and getattr(self, "_rr_set", None):
            self._restore_hz()
            if not quiet:
                self.osd("Verversingssnelheid: terug naar de Windows-instelling", 2500)
        self._rr_fps = None

    def _set_hz(self, hz, quiet=False, why=""):
        dev = self.screen_device()
        cur = dmodes.current(dev)
        if cur and cur[2] == hz:
            return True
        if getattr(self, "_rr_busy", False):
            return False
        self._rr_busy = True
        self._rr_changed_at = time.time()

        def work():
            ok = False
            try:
                ok = dmodes.set_rate(dev, hz)
            finally:
                self.bridge.hz_done.emit(bool(ok), dev, int(hz), "" if quiet else (why or "-"))
        threading.Thread(target=work, daemon=True, name="hz-wissel").start()
        return True

    def _on_hz_done(self, ok, dev, hz, why):
        self._rr_busy = False
        self._rr_changed_at = time.time()
        if ok:
            self._rr_set = dev
            QTimer.singleShot(1500, self._kick_video)
            QTimer.singleShot(1200, self.update_present)
            if why:
                self.osd(f"Scherm: {hz} Hz" + (f"  ({why})" if why != "-" else ""), 3000)
        elif why:
            self.osd(f"Scherm kon niet naar {hz} Hz", 3000)

    def _restore_hz(self, wait=False):
        dev = getattr(self, "_rr_set", None)
        if not dev:
            return
        self._rr_set = None
        t = threading.Thread(target=dmodes.restore, args=(dev,), daemon=True, name="hz-terug")
        t.start()
        if wait:
            t.join(3.0)

    def _kick_video(self):
        """Na een schermwissel: beeldketen even opnieuw opbouwen zodat D3D11 niet op de oude stand blijft hangen."""
        p = self.player
        if not p or self.video.idle:
            return
        try:
            vid = self.prop("vid")
            if vid not in (None, False, "no"):
                p.command_async("set", "vid", "no")
                QTimer.singleShot(200, lambda: self._set_vid(vid))
        except Exception:
            pass

    def _set_vid(self, vid):
        try:
            self.player.command_async("set", "vid", str(vid))
        except Exception:
            pass

    def _freeze_watchdog(self):
        """Live tv: beeld staat stil terwijl het niet gepauzeerd is of buffert -> oorzaak uitschakelen en herstellen.
        Volgorde: RTX VSR uit, dan de Hz-wissel terugdraaien, dan de zender opnieuw starten."""
        if self.vod is not None or self.current is None or self.video.idle or self._flip_busy:
            self._fz = None
            return
        if self._opt("pause") or getattr(self, "trick_speed", 0) or self.prop("paused-for-cache") or self.prop("seeking"):
            self._fz = None
            return
        busy_since = max(getattr(self, "_vsr_changed_at", 0), getattr(self, "_shaders_changed_at", 0),
                         getattr(self, "_rr_changed_at", 0), getattr(self, "last_start", 0))
        if time.time() - busy_since < 12:            # net iets omgebouwd: even geduld
            self._fz = None
            return
        frame = None          # mpv meldt het beeldnummer niet betrouwbaar door; de tijd is de maatstaf
        pos = self.prop("time-pos")
        now = time.time()
        if frame is None and pos is None:          # nog aan het opstarten: daar zorgt de gewone herstart voor
            self._fz = None
            return
        st = getattr(self, "_fz", None)
        # Alleen 'vast' als zowel het beeldnummer als de tijd stilstaan. (mpv geeft het beeldnummer niet altijd
        # door als het verandert - alleen daarop letten gaf in 6.3 onterechte herstarts elke ~16 s.)
        if st is None or frame != st["frame"] or pos != st["pos"]:
            self._fz = {"frame": frame, "pos": pos, "t": now, "step": st["step"] if st else 0}
            return
        if now - st["t"] < 4:
            return
        st["t"] = now
        step = st["step"]
        st["step"] = step + 1
        log = lambda what: self._log_note(f"beeld bleef hangen (stap {step + 1}): {what}")
        if self.vsr_state():
            self._vsr_failed = True
            self.update_vsr(force=True)
            self.osd("Beeld bleef hangen: RTX Video Super Resolution uitgezet (Instellingen → Beeld)", 6000)
            log("RTX VSR uitgezet")
        elif getattr(self, "_rr_set", None):
            self._restore_hz()
            self.s["refresh_mode"] = ""
            self.save_now()
            self.osd("Beeld bleef hangen: verversingssnelheid teruggezet naar de Windows-stand", 6000)
            log("Hz-wissel teruggedraaid")
            QTimer.singleShot(1500, self._kick_video)
        else:
            self.osd("Beeld bleef hangen: zender opnieuw gestart", 3000)
            log("zender opnieuw gestart")
            self.play(self.current, retry=True)
            self._fz = None

    def _buffer_watchdog(self):
        """Live tv: blijft de speler lang 'bufferen' met een lege buffer, start de zender dan opnieuw.
        Na een hapering bij de provider herstelt ffmpeg de verbinding zelf (reconnect=1), maar mpv bleef daarna
        soms eindeloos wachten terwijl er wél data binnenkwam (diagnose 24-12-2026: buffer 0 s, bufferen True,
        binnenkomst 9,6 Mbit/s). De gewone herstart helpt dan niet: die werkt alleen als de stream echt stopt.
        Geduld loopt op (10, 20, 30 s) zodat een provider met echte problemen niet bestookt wordt."""
        now = time.time()
        if (self.vod is not None or self.current is None or self.video.idle or self._flip_busy or not self.want_play
                or self._opt("pause") or getattr(self, "trick_speed", 0) or self.prop("seeking")):
            self._buf_since = None
            return False
        if not self.prop("paused-for-cache"):
            self._buf_since = None
            if now - getattr(self, "_buf_restart_at", 0) > 120:
                self._buf_restarts = 0                 # weer twee minuten goed gelopen: geduld weer kort
            return False
        if getattr(self, "_buf_since", None) is None:
            self._buf_since = now
            return False
        n = getattr(self, "_buf_restarts", 0)
        limit = 10 + 10 * min(n, 2)
        if now - self._buf_since < limit or now - self.last_start < 15:
            return False
        speed = round((self.prop("cache-speed") or 0) * 8 / 1e6, 1)
        self._buf_restarts, self._buf_restart_at, self._buf_since = n + 1, now, None
        self._log_note(f"buffer bleef {limit} s leeg (binnenkomst {speed} Mbit/s): zender opnieuw gestart "
                       f"(keer {n + 1})")
        self.osd("Zender bleef bufferen: opnieuw gestart", 3000)
        self.play(self.current, retry=True)
        return True

    def _log_note(self, text):
        try:
            with open(ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} [melding] {text}\n")
        except OSError:
            pass

    def _auto_refresh(self):
        """Automatisch: bij volledig beeld de hoogste Hz kiezen die een veelvoud is van de fps van de zender."""
        if str(self.s.get("refresh_mode") or "") != "auto" or not dmodes.AVAILABLE or not self.player_mode:
            return
        fps = self.prop("container-fps") or self.prop("estimated-vf-fps")
        if not fps or fps < 10:
            return
        key = round(float(fps), 2)
        if key == getattr(self, "_rr_fps", None):
            return
        self._rr_fps = key
        dev = self.screen_device()
        best = dmodes.best_for(float(fps), dmodes.rates(dev))
        if best:
            self._set_hz(best, why=f"{round(best / fps)}× {fps:g} fps")

    def refresh_menu(self, parent):
        m = parent.addMenu("Verversingssnelheid monitor")
        dev = self.screen_device()
        if not dmodes.AVAILABLE or not dev:
            m.addAction("Alleen op Windows").setEnabled(False)
            return m
        cur = (dmodes.current(dev) or (0, 0, 0))[2]
        mode = str(self.s.get("refresh_mode") or "")
        grp = QActionGroup(m)

        def choose(v):
            self.s["refresh_mode"] = v
            self.save_now()
            self.apply_refresh_setting()
            self._auto_refresh()
        for v, lab in [("", "Niet aanpassen (Windows-instelling)"),
                       ("auto", "Automatisch: passend bij de zender")] + [(str(h), dmodes.label(h)) for h in dmodes.rates(dev)]:
            a = m.addAction(lab + ("   ← nu" if v.isdigit() and int(v) == cur else ""), lambda v=v: choose(v))
            a.setCheckable(True)
            a.setChecked(v == mode)
            grp.addAction(a)
        return m

    def set_osd_opacity(self, v):
        """Eén schuif voor alle menu's: zenderlijst, balk, navigatie, zenderbalk, mini-gids, volume, status, menu's."""
        v = max(0.35, min(1.0, float(v)))
        self.s["osd_opacity"] = v
        for w in (self.ctl, self.topnav, self.banner, self.vol_osd, self.mini, self.overlay):
            if w.isVisible() and not getattr(w, "_hiding", False):
                w.anim.stop()
                w.setWindowOpacity(self.overlay.target_opacity() if w is self.overlay else
                                   (w.full_opacity() if hasattr(w, "full_opacity") else v))
        if self.status_osd.isVisible():
            self.status_osd.refresh()
        pm = QApplication.activePopupWidget()
        if isinstance(pm, QMenu):
            pm.setWindowOpacity(v)
        ov = self.overlay.opacity
        if ov.value() != int(round(v * 100)):
            ov.blockSignals(True)
            ov.setValue(int(round(v * 100)))
            ov.blockSignals(False)

    def opacity_action(self, menu):
        """Schuif 'Doorzichtigheid' als regel in een menu."""
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 6, 14, 6)
        lab = QLabel("Doorzichtig")
        sl = QSlider(Qt.Horizontal)
        sl.setRange(35, 100)
        sl.setMinimumWidth(160)
        sl.setValue(int(round(float(self.s.get("osd_opacity", 1.0)) * 100)))
        sl.valueChanged.connect(lambda val: self.set_osd_opacity(val / 100.0))
        sl.sliderReleased.connect(self.save_now)
        h.addWidget(lab)
        h.addWidget(sl, 1)
        act = QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        return sl

    def _sync_overlay_group(self, i):
        c = self.overlay.combo
        if c.count() == self.group.count() and c.currentIndex() != i:
            c.blockSignals(True)
            c.setCurrentIndex(i)
            c.blockSignals(False)
        self.overlay.head.update()

    def _preview_bar(self):
        """Venster (niet volledig beeld): bedieningsbalk over het kleine beeld zolang de muis erboven is."""
        ctl = self.ctl
        ok = (self.s.get("preview_controls", True) and not self.video.idle and self.video.isVisible()
              and self.isVisible() and not self.isMinimized() and self.isActiveWindow()
              and (self.current is not None or self.vod is not None) and self.video.width() > 280)
        busy = QApplication.activePopupWidget() is not None or ctl.hover or ctl.dragging
        r = QRect(self.video.mapToGlobal(QPoint(0, 0)), self.video.size())
        inside = r.contains(QCursor.pos())
        up = ctl.isVisible() and not ctl._hiding
        if ok and (inside or busy):
            self._pv_leave = 0
            if not up:
                ctl.show_bar()
            elif ctl.geometry().bottom() > r.bottom() + 2 or ctl.geometry().left() < r.left() - 2 \
                    or ctl.geometry().right() > r.right() + 2 or ctl.y() < r.top():
                ctl.place()                      # venster verschoven of kolom versleept
        elif up and not busy:
            self._pv_leave = getattr(self, "_pv_leave", 0) + 1
            if self._pv_leave >= 4 or not ok:
                ctl.hide_bar()

    def check_edge(self):
        """Kijkmodus, elke 120 ms: muisbeweging -> cursor + bedieningsbalk tonen; 3 s stil -> alles weg.
        Linkerrand = zenderlijst, bovenrand = navigatie."""
        if not self.player_mode:
            return self._preview_bar()
        if self.osd_edit:                      # indeling aanpassen: muis is voor het slepen
            self.set_cursor_hidden(False)
            return
        pos = QCursor.pos()
        g = self.screen().geometry()
        now = time.time()
        moved = self._last_pos is not None and pos != self._last_pos
        self._last_pos_before = self._last_pos
        self._last_pos = pos
        if moved:
            self._last_move = now
        on_screen = g.contains(pos)
        busy = (QApplication.activePopupWidget() is not None or self.ctl.hover or self.ctl.dragging
                or self.group.view().isVisible() or self.overlay.combo.view().isVisible()
                or self.overlay.opacity.isSliderDown())
        # muis boven een menu, venster of knop (alles behalve het beeld zelf): cursor altijd zichtbaar
        if not busy:
            under = QApplication.widgetAt(pos)
            win = under.window() if under is not None else None
            busy = (QApplication.activeModalWidget() is not None
                    or (win is not None and win not in (self, self.catcher)))
        if busy and self._cursor_hidden:
            self.set_cursor_hidden(False)
            self._last_move = now
        # Een venster als Instellingen staat open (volledig beeld): geen navigatie, zenderlijst of balk eroverheen
        # laten openschuiven, en wat al openstond weg - anders blijft dat boven het venster hangen en
        # kun je het niet meer sluiten.
        if self.player_mode and (QApplication.activeModalWidget() is not None or getattr(self, "_in_settings", False)):
            if self.topnav.isVisible() and not self.topnav._hiding:
                self.topnav.fade_out()
            if self.overlay.isVisible() and not self.overlay._hiding:
                self.overlay.slide_out()
            if self.ctl.isVisible() and not self.ctl._hiding:
                self.ctl.hide_bar()
            if self.mini.isVisible() and not self.mini._hiding:
                self.mini.fade_out()
            return
        # Ligt de muislaag op deze plek boven de balk/navigatie/gids? (Windows meldt wat er écht bovenop ligt.)
        if moved and on_screen and not QApplication.mouseButtons() and not self._in_settings_or_menu() and (
                (self.ctl.isVisible() and not self.ctl._hiding) or self.topnav.isVisible()
                or self.mini.isVisible() or self.overlay.isVisible()):
            top = QApplication.widgetAt(pos)
            if top is not None and top.window() is self.catcher:
                hit = self.catcher.osd_at(pos)
                if hit is not None:
                    hit.raise_()
                    self.click_note("muislaag lag boven een venster: venster weer bovenop gelegd")
        edge = self.edge_px()

        # --- zenderlijst links
        ov = self.overlay
        if on_screen:
            # openen: muis (bewogen) binnen de linkerstrook, standaard 3 cm; helemaal tegen de rand altijd
            zone = max(edge, int(self.px_per_cm() * float(self.s.get("list_zone_cm", 3) or 3)))
            if not ov.isVisible() or ov._hiding:
                # bij een film/serie heeft de zenderlijst met gids geen zin: niet vanzelf openen (toets L kan nog)
                want = self.vod is None and (pos.x() < g.left() + edge or (moved and pos.x() < g.left() + zone)) or \
                    (self.vod is None and getattr(self, "_left_since", None) is not None and pos.x() < g.left() + zone)
                if not want:
                    self._left_since = None
                elif not self._screen_beside(g, "left", pos):
                    ov.slide_in()                    # niets links van dit scherm: meteen
                else:
                    # links ligt nog een monitor: de muis gaat misschien alleen maar dáárheen.
                    # Pas openen als hij even (± 0,35 s) in de strook blijft.
                    if getattr(self, "_left_since", None) is None:
                        self._left_since = now
                    elif now - self._left_since >= 0.35:
                        self._left_since = None
                        ov.slide_in()
            elif busy:
                ov.leave_ticks = 0
            elif pos.x() > g.left() + ov.width() + 10:
                # muis van de lijst af: na ± een derde seconde weg
                ov.leave_ticks += 1
                if ov.leave_ticks >= 3:
                    ov.slide_out()
            else:
                ov.leave_ticks = 0
        else:
            self._left_since = None
            # muis naar een ander scherm: open zenderlijst meteen dicht (niet tijdens slepen)
            if ov.isVisible() and not ov._hiding and not QApplication.mouseButtons() and not busy:
                ov.slide_out()
        in_left = ov.isVisible() and not ov._hiding

        # --- navigatie bovenin
        tn = self.topnav
        if on_screen and not in_left:
            if pos.y() < g.top() + edge and (not tn.isVisible() or tn._hiding):
                tn.pop(0)
            elif tn.isVisible() and not tn._hiding and pos.y() > g.top() + tn.height() + 30 and not busy:
                tn.fade_out()
        in_top = tn.isVisible() and not tn._hiding
        if self.status_osd.isVisible() and in_top != getattr(self, "_status_moved", False):
            self._status_moved = in_top
            self.status_osd.place()

        # --- bedieningsbalk + cursor: pas tonen na een duidelijke beweging (standaard 3 cm)
        bar_up = self.ctl.isVisible() and not self.ctl._hiding
        active = bar_up or not self._cursor_hidden
        if moved and on_screen and not active:
            if self._move_anchor is None:
                self._move_anchor = self._last_pos_before or pos
            d = pos - self._move_anchor
            if (d.x() ** 2 + d.y() ** 2) ** 0.5 >= self.px_per_cm() * float(self.s.get("mouse_cm", 3) or 3):
                self._move_anchor = None
                active = True
            else:
                self._last_move = now - 10       # kleine beweging: blijft 'stil'
        # 'alleen onderaan': de balk komt pas als de muis in de onderste strook komt (standaard 3 cm)
        bottom_only = bool(self.s.get("bar_bottom", True))
        zone_top = g.bottom() - self.px_per_cm() * float(self.s.get("bar_zone_cm", 3) or 3)
        near_bottom = pos.y() >= zone_top
        if bottom_only and moved and on_screen and near_bottom and not in_left and not in_top:
            active = True                        # onderaan hoeft niet eerst 3 cm bewogen te worden
        if moved and on_screen and active:
            self.set_cursor_hidden(False)
            want_bar = near_bottom if bottom_only else True
            if want_bar and not in_left and not in_top and not self._bar_suppressed:
                if not self.ctl.isVisible() or self.ctl._hiding:
                    self.banner.hide()
                    self.ctl.show_bar()
        # muis weg van de balk (alleen-onderaan-stand): balk na ± een halve seconde weg
        if bottom_only and bar_up and not busy and not self.mini.isVisible():
            over_bar = pos.y() >= min(zone_top, self.ctl.geometry().top() - 30)
            if over_bar:
                self._bar_away = 0
            else:
                self._bar_away = getattr(self, "_bar_away", 0) + 1
                if self._bar_away >= 4:          # 4 x 120 ms
                    self._bar_away = 0
                    self.ctl.hide_bar()
        if moved:
            self._bar_suppressed = False if (self._suppress_pos is None or
                                             (pos - self._suppress_pos).manhattanLength() > 40) else self._bar_suppressed
        # OLED-bescherming: balk en muisaanwijzer sneller weg (2 s i.p.v. 3 s)
        idle = now - self._last_move > (2.0 if self.s.get("oled_protect", True) else 3.0)
        if idle and not busy and not in_left and not in_top and not self.mini.isVisible():
            if self.ctl.isVisible() and not self.ctl._hiding:
                self.ctl.hide_bar()
            if not self._cursor_hidden:
                self._move_anchor = pos          # vanaf hier meten we de volgende beweging
            self.set_cursor_hidden(True)

    _bar_suppressed = False
    _suppress_pos = None
    _move_anchor = None
    _last_pos_before = None

    @staticmethod
    def _screen_beside(g, side, pos):
        """Ligt er aan deze kant van scherm g (op de hoogte van de muis) nog een ander scherm?"""
        for sc in QApplication.screens():
            o = sc.geometry()
            if o == g:
                continue
            if side == "left" and abs(o.right() + 1 - g.left()) <= 2 and o.top() <= pos.y() <= o.bottom():
                return True
            if side == "bottom" and abs(o.top() - (g.bottom() + 1)) <= 2 and o.left() <= pos.x() <= o.right():
                return True
        return False

    def px_per_cm(self):
        scr = self.screen()
        try:
            mm = scr.physicalSize().width()
            if mm > 50:
                return scr.geometry().width() / mm * 10.0
        except Exception:
            pass
        return 38.0

    def _in_settings_or_menu(self):
        return (getattr(self, "_in_settings", False) or QApplication.activePopupWidget() is not None
                or QApplication.activeModalWidget() is not None)

    def raise_osds(self):
        """Alles wat in beeld staat boven de (onzichtbare) muislaag houden."""
        if not self.player_mode or self._in_settings_or_menu():
            return               # nooit over een open menu of venster (Instellingen) heen leggen
        for w in (self.loading, self.status_osd, self.banner, self.vol_osd, self.topnav, self.mini, self.ctl,
                  self.overlay, self.info_osd):
            try:
                if w.isVisible() and not getattr(w, "_hiding", False):
                    w.raise_()
            except RuntimeError:
                pass

    def _place_catcher(self):
        if self.player_mode:
            self.catcher.show_layer()
            # alles wat al in beeld staat erboven houden
            for w in (self.status_osd, self.banner, self.ctl, self.mini, self.vol_osd, self.topnav, self.loading):
                if w.isVisible():
                    w.place_shifted()      # venstergrootte is net veranderd: opnieuw positioneren
                    w.raise_()
            if self.overlay.isVisible():
                self.overlay.place()
                self.overlay.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self, "player_mode", False):
            QTimer.singleShot(100, self._place_catcher)
            QTimer.singleShot(400, self._place_catcher)   # na het afronden van volledig scherm nog eens

    _menu_closed_at = 0.0

    def _click_on_osd(self):
        """Ligt er op de muisplek een eigen venster boven het beeld (bedieningsbalk, navigatie, gids, menu),
        of is er net een menu dichtgeklikt? Dan is een klik die bij het beeld binnenkomt niet voor het beeld."""
        if QApplication.activePopupWidget() is not None:
            return True
        if time.time() - self._menu_closed_at < 0.4:
            return True
        try:
            hit = self.catcher.osd_at(QCursor.pos())
        except Exception:
            hit = None
        if hit is not None:
            self.click_note(f"klik op '{hit.objectName() or type(hit).__name__}' kwam ook bij het beeld binnen: genegeerd")
            return True
        return False

    def click_note(self, what):
        """Telt bijzondere klikken voor de diagnose (regel 'Klikken'). In het foutenlogboek hooguit 1× per
        sessie: het zijn geen fouten maar automatische correcties, en anders raakt het logboek vol."""
        st = self.__dict__.setdefault("_click_stats", {})
        st[what] = st.get(what, 0) + 1
        last = self.__dict__.setdefault("_click_logged", {})
        if what not in last:
            last[what] = time.time()
            try:
                with open(ERROR_LOG, "a", encoding="utf-8") as f:
                    f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} [melding] {what}\n")
            except OSError:
                pass

    def on_single_click(self):
        """Enkele klik op het beeld (venster of volledig beeld): pauze / verder. Dubbelklik = volledig beeld."""
        if self.current is None and self.vod is None:
            return
        if QApplication.activePopupWidget() is not None:      # intussen ging er een menu open
            return
        self.toggle_pause()
        self.status_osd.refresh()
        try:
            paused = bool(self._opt("pause"))
        except Exception:
            paused = False
        self.osd("⏸  Pauze" if paused else "▶  Verder", 900)
        if self.ctl.isVisible():
            self.ctl.refresh()

    def set_cursor_hidden(self, hidden):
        if hidden == self._cursor_hidden:
            return
        self._cursor_hidden = hidden
        if hidden:
            QApplication.setOverrideCursor(Qt.BlankCursor)
        else:
            while QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        try:
            self.player["cursor-autohide"] = "always" if hidden else "no"
        except Exception:
            pass

    def edge_px(self):
        """Breedte van de hover-zone aan de linkerrand: ongeveer 1 cm op dit scherm."""
        scr = self.screen()
        try:
            mm = scr.physicalSize().width()
            px = scr.geometry().width() / mm * 10.0 if mm > 50 else 40
        except Exception:
            px = 40
        return int(max(15, min(120, px)))

    def toggle_overlay(self):
        if not self.player_mode:
            self.side.setVisible(not self.side.isVisible())
            return
        if self.overlay.isVisible() and not self.overlay._hiding:
            self.overlay.slide_out()
        else:
            self.overlay.slide_in()
            self.overlay.leave_ticks = -25   # via toets geopend: even laten staan
            self.list.setFocus()

    def toggle_mute(self):
        try:
            self.player["mute"] = not self._opt("mute")
            if self.ctl.isVisible() and not self.ctl._hiding:
                self.ctl.refresh()
            else:
                self.vol_osd.show_volume()
            self.status_osd.refresh()
        except Exception:
            pass

    def volume(self, d):
        try:
            v = max(0, min(150, round(self.player["volume"] + d)))
            self.player["volume"] = v
            self.s["volume"] = v
            if self._opt("mute") and d > 0:
                self.player["mute"] = False
            if self.ctl.isVisible() and not self.ctl._hiding:
                self.ctl.refresh()
            else:
                self.vol_osd.show_volume()
            self.status_osd.refresh()
        except Exception:
            pass

    def cycle(self, prop, label):
        if prop == "aid":
            return self.next_audio()
        try:
            self.player.command("cycle", prop)
            tl = self.prop("track-list") or []
            sel = next((t for t in tl if t.get("type") == ("audio" if prop == "aid" else "sub") and t.get("selected")), None)
            desc = (sel.get("lang") or sel.get("title") or f"#{sel.get('id')}") if sel else "uit"
            self.osd(f"{label}: {desc}")
        except Exception:
            pass

    DEINT_MODES = [("auto", "Automatisch (alleen als het beeld geïnterlaced is)"), ("yes", "Aan"), ("no", "Uit")]

    def set_deint(self, mode, quiet=False):
        """Deinterlacing expliciet kiezen: auto / aan / uit (en onthouden)."""
        actual = mode
        try:
            self.player["deinterlace"] = mode
        except Exception:
            if mode == "auto":          # oudere mpv kent 'auto' niet: dan aan
                actual = "yes"
                try:
                    self.player["deinterlace"] = "yes"
                except Exception:
                    pass
        self._deint = actual
        self.s["deint"] = mode
        if not quiet:
            self.osd("Deinterlacing: " + {"auto": "automatisch", "yes": "aan", "no": "uit"}[actual], 1500)

    def cycle_deint(self):
        order = ["auto", "yes", "no"]
        cur = getattr(self, "_deint", self.s.get("deint", "auto"))
        self.set_deint(order[(order.index(cur) + 1) % 3] if cur in order else "auto")

    def deint_menu(self, parent):
        dm = parent.addMenu("Deinterlacing")
        grp = QActionGroup(dm)
        cur = getattr(self, "_deint", self.s.get("deint", "auto"))
        for key, label in self.DEINT_MODES:
            a = dm.addAction(label, lambda k=key: self.set_deint(k))
            a.setCheckable(True)
            a.setChecked(cur == key)
            grp.addAction(a)
        return dm

    def seek(self, secs):
        self.trick_stop()
        if secs < 0:
            self.shifted = True
        try:
            self.player.command("seek", str(secs), "relative")
            if self.vod is not None:
                QTimer.singleShot(150, lambda: self.banner.show_vod(2500))
            else:
                self.osd(f"{'+' if secs > 0 else ''}{secs} s (buffer)", 1000)
        except Exception:
            pass

    def handle_key(self, k):
        if k == "__VSR_FAIL__":
            self._apply_shaders()
            return self.osd("RTX Video Super Resolution werkt hier niet (mpv/driver); uitgezet", 4000)
        if k in ("MBTN_LEFT", "MBTN_LEFT_DBL") and self._click_on_osd():
            return               # klik op de balk/gids/een menu kwam (ook) bij het beeld binnen: geen pauze
        if self.sleep and self.sleep.get("warned"):          # slaaptimer bijna om: elke toets = 15 min erbij
            return self.sleep_extend(15)
        if self._slept and k == "ENTER" and self.current is not None and not self.want_play and self.vod is None:
            self._slept = False                               # na de slaaptimer: Enter = weer verder kijken
            return self.play(self.current, internal=True)
        if self.mini.isVisible() and not self.mini._hiding and k in ("UP", "DOWN", "LEFT", "RIGHT", "PGUP", "PGDWN", "ENTER", "ESC"):
            return self.mini.key(k)
        if k.isdigit():
            self.digits = (self.digits + k)[-4:]
            self.osd(f"Zender: {self.digits}_", 1500)
            self.digit_timer.start()
            return
        if k == "ENTER" and self.digits:
            self.digit_timer.stop()
            self.commit_digits()
            return
        if k == "ENTER" and self.loading.state == "error" and self.current is not None and self.vod is None:
            return self.play(self.current, internal=True)       # zender die niet wilde: opnieuw proberen
        if k in ("ENTER", "e") and self.vod is None and self.video.isVisible():
            return self.mini.toggle()
        actions = {
            "f": self.toggle_fullscreen, "MBTN_LEFT_DBL": lambda: (self.click_timer.stop(), self.toggle_fullscreen()),
            "F11": self.toggle_window_fs,
            "ESC": self.on_escape, "n": self.next_episode,
            "HOME": lambda: self.vod is not None and self.player.command("seek", "0", "absolute"),
            "UP": lambda: self.seek(60) if self.vod is not None else self.zap(-1), "PGUP": lambda: self.zap(-1),
            "DOWN": lambda: self.seek(-60) if self.vod is not None else self.zap(1), "PGDWN": lambda: self.zap(1),
            "LEFT": lambda: self.seek(-10), "RIGHT": lambda: self.seek(10),
            "Shift+LEFT": lambda: self.trick(-1), "Shift+RIGHT": lambda: self.trick(1), "END": self.go_live,
            "ENTER": lambda: self.vod is not None and self.banner.show_vod(),
            "i": lambda: self.banner.show_vod() if self.vod is not None else self.banner.show_channel(),
            "z": self.next_zoom, "+": lambda: self.manual_zoom(ZOOM_STEP), "-": lambda: self.manual_zoom(-ZOOM_STEP),
            "r": self.reset_manual, "m": self.toggle_mute,
            "SPACE": self.toggle_pause,
            "WHEEL_UP": lambda: self.volume(5), "WHEEL_DOWN": lambda: self.volume(-5),
            "a": self.next_audio, "s": lambda: self.cycle("sid", "Ondertitels"),
            "d": self.cycle_deint, "g": self.open_guide, "l": self.toggle_overlay,
            "o": self.record_now, "p": self.open_recordings, "t": self.info_osd.toggle, "h": self.cycle_hdr_profile,
            "MBTN_RIGHT": lambda: self.show_context_menu(),
            "MBTN_LEFT": self.click_timer.start, "MBTN_MID": self.toggle_mute,
            "[": lambda: self.superzoom_strength(-10), "]": lambda: self.superzoom_strength(10),
            "SZ-": lambda: self.superzoom_strength(-10), "SZ+": lambda: self.superzoom_strength(10),
            "CROP+": lambda: self.superzoom_crop(1), "CROP-": lambda: self.superzoom_crop(-1),
            "Alt+UP": lambda: self.superzoom_crop(1), "Alt+DOWN": lambda: self.superzoom_crop(-1),
            "BS": lambda: self.previous is not None and self.play(self.previous),
            "Ctrl+d": self.toggle_fav, "Ctrl+a": self.next_audio_device,
            "Ctrl+UP": lambda: self.pan(0, 0.02), "Ctrl+DOWN": lambda: self.pan(0, -0.02),
            "Ctrl+LEFT": lambda: self.pan(0.02, 0), "Ctrl+RIGHT": lambda: self.pan(-0.02, 0),
        }
        fn = actions.get(k)
        if fn:
            fn()

    def open_guide(self):
        if not self.channels:
            QMessageBox.information(self, APP_NAME, "Laad eerst een playlist of Xtream-account.")
            return
        if getattr(self, "guide", None) is None:
            self.guide = GuideDialog(self)
        if self.guide.isVisible() and self.guide.isActiveWindow():
            self.guide.hide()
            return
        # Zelfde monitor als de fullscreen-video? Dan eerst fullscreen uit (overlap werkt slecht op Windows).
        if self.player_mode and self.guide.target_screen() == self.screen():
            self.exit_player()
        self.guide.open_guide()

    # ------------------------------------------------------------ rechtermuisknop-menu
    def build_context_menu(self):
        """Het hoofdmenu (☰ en rechtermuisknop): vier hoofdmenu's met daaronder de submenu's:
        Kijken, Beeld en geluid, Mijn tv, ZoomTV."""
        m = QMenu(self)
        head, ic = T.menu_header, T.micon

        def sub(parent, icon, title):
            return parent.addMenu(ic(icon), title)

        c = self.channels[self.current] if self.current is not None and self.current < len(self.channels) else None
        playing = self.vod is not None or (c is not None and self.want_play)
        live = self.vod is None
        # kop: één regel met zender en programma
        if self.vod is not None:
            head(m, self.vod.get("title") or "Film / serie", "title")
        elif c:
            cur = self.now_next(c, fetch=False)[0]
            head(m, f"{c.number}  {c.name}" + (f"   ·   {cur[2]}" if cur and cur[2] else ""), "title")

        left = self.sleep_left()
        # mini-gids: bij live tv in beeld direct bovenaan (één klik), naast de vier hoofdmenu's
        if live and self.channels and self.video.isVisible():
            m.addAction(ic("list"), "Mini-gids\tEnter", self.mini.toggle)
        # ==== Kijken
        km = sub(m, "play", "Kijken" + ("   ·   slaaptimer aan" if left is not None else ""))
        if playing:
            km.addAction(ic("play" if self._opt("pause") else "pause"), "Pauze / verder\tSpatie", self.toggle_pause)
            km.addAction(ic("fs" if self.player_mode else "zoom"),
                         "Volledig beeld verlaten\tEsc" if self.player_mode else "Volledig beeld\tF",
                         self.toggle_fullscreen)
        if live:
            km.addAction(ic("guide"), "TV-gids\tG", self.open_guide)
            km.addAction(ic("list"), "Zenderlijst\tL", self.toggle_overlay)
        km.addAction(ic("search"), "Zoeken…\tCtrl+F", lambda: self.open_search())
        km.addAction(ic("folder"), "Videobestand van de pc afspelen…", self.open_media_file)
        km.addSeparator()
        if self.previous is not None and self.previous < len(self.channels):
            km.addAction(ic("back"), f"Vorige zender: {self.channels[self.previous].name}\tBackspace",
                         lambda: self.play(self.previous))
        if self.vod_queue:
            km.addAction(ic("nextep"), "Volgende aflevering\tN", self.next_episode)
        if c and live and self.can_catchup(c, self.now_next(c, fetch=False)[0]):
            km.addAction(ic("restart"), "Programma vanaf het begin", self.restart_current)
        if playing:
            km.addAction(ic("info"), "Stream-info\tT", self.info_osd.toggle)
        if getattr(self, "pip", None) is not None and self.pip.isVisible():
            km.addAction(ic("zoom"), "Beeld-in-beeld wisselen", self.pip.swap)
            km.addAction(ic("close"), "Beeld-in-beeld sluiten", self.close_pip)
        sl = self.sleep_menu(km)
        sl.setTitle("Slaaptimer" + ("" if left is None else "  ·  " + ("na deze film" if left == "eov"
                                                                     else f"nog {self._dur_label(left)}")))
        sl.setIcon(ic("moon"))
        km.addSeparator()
        km.addMenu(sl)

        # ==== Beeld en geluid
        bg = sub(m, "zoom", "Beeld en geluid")

        # ---- Beeld: zoom, Superzoom en beeldkwaliteit samen
        z = sub(bg, "zoom", "Beeld en zoom")
        grp = QActionGroup(z)
        for i, name in enumerate(ZOOM_MODES):
            a = z.addAction(name, lambda i=i: self.set_zoom(i, remember=True))
            a.setCheckable(True)
            a.setChecked(i == self.zoom_mode)
            grp.addAction(a)
        z.addSeparator()
        szm = z.addMenu(f"Superzoom  ({self.s['superzoom_strength']}% · bijsnijden {self.s['superzoom_crop']}%)")
        szm.addAction("Sterker\tCtrl+Num 6 / ]", lambda: self.superzoom_strength(10))
        szm.addAction("Zwakker\tCtrl+Num 4 / [", lambda: self.superzoom_strength(-10))
        szm.addAction("Meer bijsnijden\tCtrl+Num 8 / Alt+↑", lambda: self.superzoom_crop(1))
        szm.addAction("Minder bijsnijden\tCtrl+Num 2 / Alt+↓", lambda: self.superzoom_crop(-1))
        # handmatig zoomen direct in dit menu (zoals vroeger), niet een laag dieper
        z.addSeparator()
        z.addAction("Inzoomen\t+", lambda: self.manual_zoom(ZOOM_STEP))
        z.addAction("Uitzoomen\t−", lambda: self.manual_zoom(-ZOOM_STEP))
        z.addAction(ic("restart"), "Zoom resetten\tR", self.reset_manual)
        dq = QMenu("Beeldkwaliteit", bg)
        dq.setIcon(ic("sparkle"))
        self.deint_menu(dq)
        self.refresh_menu(dq)
        qm = dq.addMenu("Kwaliteitsprofiel")
        for key, (label, _v) in QUALITY_PROFILES.items():
            qm.addAction(label, lambda k=key: self.apply_quality_profile(k))

        # ---- Geluid en ondertitels
        am = self.audio_menu(bg)
        am.setTitle("Geluid")
        am.setIcon(ic("audio"))
        am.addSeparator()
        mute = am.addAction("Dempen\tM", self.toggle_mute)
        mute.setCheckable(True)
        mute.setChecked(bool(self._opt("mute")))
        bg.addMenu(am)
        smn = self.subs_menu(bg)
        smn.setTitle("Ondertitels")
        smn.setIcon(ic("subs"))
        bg.addMenu(smn)
        bg.addSeparator()
        bg.addMenu(dq)
        bg.addMenu(self.hdr_menu(bg))

        # ==== Mijn tv
        mt = sub(m, "star", "Mijn tv")
        rm = sub(mt, "rec", "Opnemen")
        if self.live_rec:
            rm.addAction(ic("stop"), "Opname stoppen\tO", self.record_now)
        elif c is not None and live:
            rm.addAction(ic("rec"), "Opnemen wat je kijkt\tO", self.record_now)
            rm.addAction(ic("rec"), "Huidig programma opnemen (tot het einde)", self.record_current_programme)
        rm.addAction(ic("guide"), "Opnames plannen (7 dagen vooruit)…", self.open_planner)
        rm.addAction(ic("clock"), "Opname met eigen tijden…", self.schedule_dialog)
        rm.addSeparator()
        rm.addAction(ic("recs"), "Opnames en planning…\tP", self.open_recordings)

        fm = mt
        mt.addSeparator()
        if c:
            fav = c.url in self.s["favorites"]
            fm.addAction(ic("starfill" if fav else "star"),
                         "Verwijderen uit favorieten\tCtrl+D" if fav else "Toevoegen aan favorieten\tCtrl+D",
                         self.toggle_fav)
            self.list_submenu(fm, c.url)
        favs = set(self.s["favorites"])
        fq = fm.addMenu(ic("starfill"), "Snel naar een favoriet")
        n = 0
        for i, ch in enumerate(self.channels):
            if ch.url in favs:
                fq.addAction(f"{ch.number}  {ch.name}", lambda i=i: self.play(i))
                n += 1
                if n >= 25:
                    fq.addAction("… meer in de groep ★ Favorieten").setEnabled(False)
                    break
        if not n:
            fq.addAction("Nog geen favorieten — Ctrl+D bij een zender").setEnabled(False)
        nrem = len(self._upcoming_reminders())
        self.reminders_menu(sub(fm, "bell", "Herinneringen" + (f"  ·  {nrem}" if nrem else "")))
        fm.addAction(ic("folder"), "Groepen tonen / verbergen…", self.manage_groups)

        # ==== ZoomTV: instellingen, uiterlijk, account, hulp, afsluiten
        zm = sub(m, "set", "ZoomTV")
        zm.addAction(ic("set"), "Instellingen…\tCtrl+,", self.open_settings)
        lm = zm.addMenu(ic("palette"), "Uiterlijk")
        tm = lm.addMenu("Kleurthema")
        cur_theme = self.s.get("theme") or "indigo"
        for key, t in T.THEMES.items():
            a = tm.addAction(T.theme_swatch(key), t["label"], lambda key=key: self.set_theme(key))
            a.setCheckable(True)
            a.setChecked(key == cur_theme)
        om = lm.addMenu("Doorzichtigheid van alle menu's")
        self.opacity_action(om)
        lg = lm.addAction("Zenderlogo's tonen", lambda: self.toggle_logos(not self.s["show_logos"]))
        lg.setCheckable(True)
        lg.setChecked(self.s["show_logos"])
        lm.addSeparator()
        lm.addAction("Indeling Live TV aanpassen…", self.edit_live_layout)
        lm.addAction("Indeling volledig beeld aanpassen (slepen)…", self.edit_layout)
        lm.addAction("Knoppen in de balk…", self.edit_bar_buttons)
        acm = zm.addMenu(ic("user"), "Account en playlist")
        acm.addAction(ic("user"), "Xtream Codes-account…\tCtrl+K", self.open_settings)
        acm.addAction("Playlist openen (URL)…\tCtrl+O", self.open_url)
        acm.addAction("Playlist openen (bestand)…\tCtrl+Shift+O", self.open_file)
        acm.addAction(ic("refresh"), "Zenders en TV-gids nu verversen\tF5", self.reload_all)
        acm.addSeparator()
        acm.addAction("Back-up maken…", self.do_backup)
        acm.addAction("Back-up terugzetten…", self.do_restore)
        hm = zm.addMenu(ic("help"), "Hulp")
        hm.addAction(ic("keyboard"), "Sneltoetsen\tF1", self.show_keys)
        hm.addAction(ic("check"), "Controleer mijn systeem…", self.open_selftest)
        hm.addAction(ic("info"), "Diagnose kopiëren", self.copy_diagnosis)
        hm.addAction("Foutenlogboek openen", self.open_error_log)
        hm.addAction(ic("refresh"), "Controleren op nieuwe versie…",
                     lambda: self.updater.check(manual=True) if getattr(self, "updater", None) else None)
        hm.addSeparator()
        hm.addAction(f"Over ZoomTV {APP_VERSION}", self.show_about)
        zm.addSeparator()
        zm.addAction(ic("quit"), "ZoomTV afsluiten", self.quit_app)
        return m

    def show_main_menu(self):
        """☰-knop: hetzelfde menu als de rechtermuisknop, rechts uitgelijnd onder de knop."""
        menu = self.build_context_menu()
        b = self.menu_btn
        menu.ensurePolished()
        w = menu.sizeHint().width()
        menu.exec(b.mapToGlobal(QPoint(b.width() - w, b.height() + 4)))

    def show_about(self):
        QMessageBox.about(self, f"Over {APP_NAME}",
                          f"<h2 style='margin:0'>ZoomTV</h2>"
                          f"<p style='margin-top:2px'>Versie {APP_VERSION}</p>"
                          f"<p>IPTV-kijker met Superzoom, TV-gids, opnemen, films en series.</p>"
                          f"<p style='color:gray'>Gebouwd met mpv, PySide6 (Qt) en Python {sys.version.split()[0]}.<br>"
                          f"AI-opschaling: ArtCNN (MIT-licentie).</p>")

    def _upcoming_reminders(self):
        now = time.time()
        return sorted((r for r in self.s.get("reminders", []) if r.get("start", 0) > now - 600),
                      key=lambda r: r.get("start", 0))

    def reminders_menu(self, menu):
        rems = self._upcoming_reminders()
        if not rems:
            menu.addAction("Geen herinneringen — zet er een in de TV-gids of via Zoeken").setEnabled(False)
            return menu
        T.menu_header(menu, "Klik om weg te halen")
        for r in rems[:30]:
            d = dt.datetime.fromtimestamp(r["start"])
            menu.addAction(T.micon("bell"), f"{['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo'][d.weekday()]} {d:%H:%M}"
                                            f"   {r.get('title', '')}   ·  {r.get('channel_name', '')}",
                           lambda r=r: self._remove_reminder(r))
        return menu

    def _remove_reminder(self, r):
        rems = self.s.get("reminders", [])
        if r in rems:
            rems.remove(r)
            save_settings(self.s)
            self.osd(f"Herinnering weggehaald: {r.get('title', '')}", 2000)

    def set_theme(self, key):
        if key == (self.s.get("theme") or "indigo"):
            return
        self.s["theme"] = key
        self.save_now()
        self._ask_theme_restart()

    def _ask_theme_restart(self):
        r = QMessageBox.question(self, "Opnieuw starten",
                                 "De nieuwe weergave (kleurthema of indeling) wordt actief na een herstart.\n\n"
                                 "ZoomTV nu opnieuw starten?", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if r == QMessageBox.Yes:
            import backup
            save_settings(self.s)
            backup.restart(self)

    def show_context_menu(self, pos=None):
        menu = self.build_context_menu()
        menu.exec(pos or QCursor.pos())

    def _opt(self, name):
        try:
            v = self.player[name]
            return v[0] if isinstance(v, list) and len(v) == 1 else v
        except Exception:
            return None

    def _set_track(self, prop, tid):
        try:
            self.player[prop] = tid
        except Exception:
            pass
        if prop == "aid":
            self._after_audio_switch()

    def _audio_tracks(self):
        return [t for t in (self.prop("track-list") or []) if t.get("type") == "audio"]

    @staticmethod
    def _track_label(t):
        return " · ".join(str(x) for x in (t.get("lang"), t.get("title"), t.get("codec"),
                                           f"{t.get('demux-channel-count')} kan." if t.get("demux-channel-count") else None) if x) \
            or f"Spoor {t.get('id')}"

    def next_audio(self):
        """A: naar het volgende audiospoor, zonder ooit op 'geen geluid' uit te komen."""
        tracks = self._audio_tracks()
        if not tracks:
            self.osd("Geen audiosporen", 2000)
            return
        if len(tracks) == 1:
            if not tracks[0].get("selected"):
                self._set_track("aid", tracks[0].get("id"))
            # Eén spoor: A wisselt tussen beide kanalen / alleen links / alleen rechts
            # (voor uitzendingen met twee talen in één stereospoor)
            order = ["", "L", "R"]
            self.set_dual(order[(order.index(self.dual_mode()) + 1) % 3])
            return
        ids = [t.get("id") for t in tracks]
        cur = next((t.get("id") for t in tracks if t.get("selected")), None)
        nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[0]
        self._set_track("aid", nxt)

    def _after_audio_switch(self):
        t = next((t for t in self._audio_tracks() if t.get("selected")), None)
        if not t:
            return
        self.osd(f"Audio: {self._track_label(t)}", 2500)
        if t.get("lang"):
            self.s["alang"] = t.get("lang")      # volgende keer (andere zender) dezelfde taal
            try:
                self.player["alang"] = t.get("lang")
            except Exception:
                pass
        tid = t.get("id")
        QTimer.singleShot(2500, lambda: self._check_audio(tid))

    def _check_audio(self, tid):
        """Komt er na het wisselen echt geluid uit? Zo niet: zeggen waarom en terugvallen."""
        try:
            if self.prop("aid") != tid or self.prop("paused-for-cache") or self.prop("pause"):
                return
            if self.prop("audio-out-params"):
                return
        except Exception:
            return
        t = next((x for x in self._audio_tracks() if x.get("id") == tid), {})
        codec = str(t.get("codec") or "")
        if self.audio_mode() != "pcm" and codec in ("ac3", "eac3", "dts", "truehd"):
            self.osd(f"Geen geluid op dit spoor ({codec}). Je apparaat neemt het niet onbewerkt aan:\n"
                     "rechtsklik → Geluid → Geluid naar… → Soort aansluiting → Standaard.", 6000)
        else:
            self.osd(f"Geen geluid op dit spoor ({codec or '?'}). Nieuwe poging…", 4000)
            try:
                self.player["aid"] = "no"
                QTimer.singleShot(300, lambda: self._retry_audio(tid))
            except Exception:
                pass

    def _retry_audio(self, tid):
        try:
            self.player["aid"] = tid
        except Exception:
            pass

    # ------------------------------------------------------------ opnemen en plannen
    def rec_dir(self):
        return self.s.get("rec_dir") or os.path.join(os.path.expanduser("~"), "Videos", "ZoomTV")

    def save_now(self):
        if getattr(self, "_restored", False):
            return
        try:
            save_settings(self.s)
        except OSError:
            pass

    def save_recs(self):
        try:
            save_settings(self.s)
        except OSError:
            pass
        self.update_rec_label()

    def channel_by_url(self, url):
        return next((i for i, c in enumerate(self.channels) if c.url == url), None)

    def max_connections(self):
        try:
            return int(self.xtream.info["user_info"]["max_connections"]) if self.xtream else 99
        except (KeyError, TypeError, ValueError, AttributeError):
            return 99

    def _rec(self, rid):
        return next((r for r in self.recs if r["id"] == rid), None)

    def rec_progress(self, rec):
        if rec["status"] != "bezig":
            return ""
        t = self.rec_threads.get(rec["id"])
        size = t.bytes if t else sum(os.path.getsize(p) for p in rec.get("parts", [rec.get("file")])
                                     if p and os.path.exists(p))
        left = max(0, int((rec["stop"] - time.time()) / 60))
        extra = " · via speler" if rec.get("engine") == "speler" else " · achtergrond"
        if t and t.error and not t.bytes:
            extra += f" · probeert te verbinden: {t.error}"
        return f"{rec_mod.fmt_size(size)} · nog {left} min{extra}"

    def update_rec_label(self):
        live = [r for r in self.recs if r["status"] == "bezig"]
        self.rec_label.setText(f"● REC {len(live)}" if live else "")
        self.rec_top.setText(f"● REC {len(live)}" if live else "")
        self.rec_top.setToolTip("\n".join(f"{r['channel_name']} – {r.get('title', '')}" for r in live))
        self.rec_label.setToolTip("\n".join(f"{r['channel_name']} – {r.get('title', '')}" for r in live))

    def _rec_path(self, rec, c):
        d = self.rec_dir()
        os.makedirs(d, exist_ok=True)
        stamp = dt.datetime.fromtimestamp(max(rec["start"], time.time())).strftime("%Y-%m-%d %H%M")
        name = f"{rec_mod.safe_name(c.name, 40)} - {rec_mod.safe_name(rec.get('title') or 'Opname')} - {stamp}.ts"
        return rec_mod.unique_path(os.path.join(d, name))

    def start_recording(self, rec):
        i = self.channel_by_url(rec["channel_url"])
        if i is None:
            accs = self.s.get("accounts") or []
            cur = accs[self.s.get("account", 0)].get("name", "") if accs else ""
            other = rec.get("account") and rec.get("account") != cur
            rec.update(status="mislukt", error=f"zender hoort bij account '{rec['account']}'" if other
                       else "zender niet (meer) in de lijst")
            return self.save_recs()
        c = self.channels[i]
        playing = self.want_play and self.current is not None
        same = playing and self.channels[self.current].url == c.url
        via_player = same or (playing and self.max_connections() <= 1)
        if via_player and self.live_rec and self.live_rec != rec["id"]:
            rec.update(status="mislukt", error="de speler neemt al iets anders op (max. 1 verbinding)")
            return self.save_recs()
        if not via_player and self.max_connections() <= 1 and any(t.is_alive() for t in self.rec_threads.values()):
            rec.update(status="mislukt", error="je account staat maar 1 verbinding tegelijk toe")
            return self.save_recs()
        try:
            path = self._rec_path(rec, c)
        except OSError as e:
            rec.update(status="mislukt", error=f"opnamemap: {e}")
            return self.save_recs()
        rec.update(status="bezig", file=path, parts=[path], error="")
        self.notify("Opname gestart", f"{rec.get('title') or 'Opname'} · {rec['channel_name']}")
        if via_player:
            rec["engine"] = "speler"
            if not same:
                self.play(i, internal=True)
                self.osd(f"● Opname gestart — overgeschakeld naar {c.name}", 4000)
            self.live_rec = rec["id"]
            try:
                self.player["stream-record"] = path
            except Exception as e:
                rec.update(status="mislukt", error=str(e))
                self.live_rec = None
        else:
            rec["engine"] = "los"
            ua = c.user_agent or self.s["user_agent"] or core.DEFAULT_UA
            t = rec_mod.HttpRecorder(c.url, path, rec["stop"], ua, c.referrer)
            self.rec_threads[rec["id"]] = t
            t.start()
        if rec["status"] == "bezig":
            self.osd(f"● Opname: {c.name} – {rec.get('title') or ''}", 3000)
        self.save_recs()

    def _next_record_part(self):
        """Na herverbinden zou mpv het opnamebestand overschrijven: ga verder in een nieuw deel."""
        rec = self._rec(self.live_rec)
        if not rec:
            self.live_rec = None
            return
        base, ext = os.path.splitext(rec["file"])
        part = rec_mod.unique_path(f"{base} (deel {len(rec.get('parts', [])) + 1}){ext}")
        rec.setdefault("parts", [rec["file"]]).append(part)
        try:
            self.player["stream-record"] = part
        except Exception:
            pass

    def stop_recording(self, rec, status="klaar"):
        if rec.get("engine") == "speler" and self.live_rec == rec["id"]:
            try:
                self.player["stream-record"] = ""
            except Exception:
                pass
            self.live_rec = None
        t = self.rec_threads.pop(rec["id"], None)
        if t:
            t.stop()
            if not t.bytes:
                status, rec["error"] = "mislukt", (t.error or "geen data ontvangen")
        rec["status"] = status
        self.osd(f"■ Opname {status}: {rec['channel_name']}", 2500)
        self.notify(f"Opname {status}", f"{rec.get('title') or 'Opname'} · {rec['channel_name']}"
                    + (f"\n{rec.get('error')}" if status == "mislukt" and rec.get("error") else ""))
        self.save_recs()

    def cancel_recording(self, rec):
        if rec["status"] == "bezig":
            self.stop_recording(rec, "gestopt")
        elif rec["status"] == "gepland":
            # door een serie-opname gepland? Dan deze aflevering niet opnieuw laten inplannen
            for rid, st in rec.get("rule_eps", []):
                rule = next((r for r in self.s.get("series_rules", []) if r["id"] == rid), None)
                if rule is not None and st not in rule.setdefault("skip", []):
                    rule["skip"].append(st)
                    rule["skip"] = rule["skip"][-200:]
            self.recs.remove(rec)
            self.save_recs()

    # ------------------------------------------------------------------ serie-opnames
    # Een 'regel': elke aflevering van een programma op een zender opnemen (eventueel alleen rond hetzelfde
    # tijdstip, zodat herhalingen 's nachts niet meekomen). Nieuwe afleveringen worden ingepland zodra ze
    # in de gids staan (bij het laden van de gids en elk uur).
    SERIES_WINDOW_MIN = 60

    @staticmethod
    def _series_key(title):
        return core._norm(title)

    def _series_match(self, rule, prog):
        """Hoort dit programma bij de serie? Zelfde titel, of titel + ': aflevering' / ' - aflevering'."""
        t = prog[2] or ""
        if self._series_key(t) != rule["key"]:
            head = re.split(r"\s*[:|]\s+|\s+[-–]\s+", t, maxsplit=1)[0]
            if self._series_key(head) != rule["key"]:
                return False
        if rule.get("minute") is not None:          # alleen rond hetzelfde tijdstip
            lt = prog[0].astimezone()
            m = lt.hour * 60 + lt.minute
            d = abs(m - rule["minute"])
            if min(d, 1440 - d) > self.SERIES_WINDOW_MIN:
                return False
        return True

    def series_rule_for(self, url, title):
        key = self._series_key(title)
        return next((r for r in self.s.get("series_rules", []) if r["channel_url"] == url and r["key"] == key), None)

    def add_series_rule(self, i, prog, same_time):
        c = self.channels[i]
        title = prog[2] or ""
        if not title:
            self.osd("Dit programma heeft geen titel: een serie-opname kan niet", 3000)
            return None
        old = self.series_rule_for(c.url, title)
        if old:
            self.s["series_rules"].remove(old)
        lt = prog[0].astimezone()
        rule = {"id": uuid.uuid4().hex[:10], "channel_url": c.url, "channel_name": c.name, "title": title,
                "key": self._series_key(title), "minute": (lt.hour * 60 + lt.minute) if same_time else None,
                "created": time.time(), "skip": []}
        self.s.setdefault("series_rules", []).append(rule)
        n = self.apply_series_rules(quiet=True)
        save_settings(self.s)
        when = f"rond {lt:%H:%M}" if same_time else "op elk tijdstip"
        self.osd(f"● Serie-opname: {title} ({c.name}, {when}) — {n} aflevering(en) gepland", 4000)
        return rule

    def remove_series_rule(self, rule, cancel_planned=True):
        rules = self.s.get("series_rules", [])
        if rule in rules:
            rules.remove(rule)
        if cancel_planned:
            for rec in list(self.recs):
                if rec["status"] == "gepland" and any(rid == rule["id"] for rid, _st in rec.get("rule_eps", [])):
                    self.recs.remove(rec)
        save_settings(self.s)
        self.save_recs()

    def apply_series_rules(self, quiet=False):
        """Nieuwe afleveringen uit de gids inplannen. Geeft het aantal nieuw geplande terug."""
        rules = self.s.get("series_rules", [])
        if not rules or not self.channels or self.epg is None:
            return 0
        now = time.time()
        pos = {c.url: k for k, c in enumerate(self.channels)}
        n = 0
        self._osd_mute = True
        try:
            n = self._apply_rules(rules, pos, now)
        finally:
            self._osd_mute = False
        if n:
            self.save_recs()
            if not quiet:
                self.osd(f"● Serie-opnames: {n} nieuwe aflevering(en) gepland", 4000)
        return n

    def _apply_rules(self, rules, pos, now):
        n = 0
        for rule in rules:
            i = pos.get(rule["channel_url"])
            if i is None:
                continue
            c = self.channels[i]
            progs = self.epg._programmes(c) or (self.short_epg.get(c.stream_id, (0, []))[1]
                                                 if c.stream_id is not None else [])
            for pr in progs:
                st, sp = pr[0].timestamp(), pr[1].timestamp()
                if st <= now or int(st) in rule.get("skip", []) or not self._series_match(rule, pr):
                    continue
                rec = self.rec_for_programme(c.url, st, sp)
                if rec is None:
                    rec = self.plan_programme(i, pr)
                    if rec is None:
                        continue
                    n += 1
                eps = rec.setdefault("rule_eps", [])
                if [rule["id"], int(st)] not in eps:
                    eps.append([rule["id"], int(st)])
        return n

    def scheduler_tick(self):
        self.check_reminders()
        now = time.time()
        changed = False
        for rec in list(self.recs):
            if rec["status"] == "gepland":
                if now >= rec["stop"]:
                    rec["status"] = "gemist"
                    changed = True
                elif now >= rec["start"]:
                    self.start_recording(rec)
            elif rec["status"] == "bezig":
                t = self.rec_threads.get(rec["id"])
                if now >= rec["stop"] or (rec.get("engine") == "los" and t is not None and not t.is_alive()):
                    self.stop_recording(rec, "klaar")
                elif rec.get("engine") == "speler" and self.live_rec != rec["id"]:
                    rec["status"] = "gestopt"
                    changed = True
                elif t is not None and t.error:
                    rec["error"] = t.error if not t.bytes else ""
        if changed:
            self.save_recs()
        self.update_rec_label()

    def find_reminder(self, url, start):
        return next((r for r in self.s.get("reminders", []) if r["channel_url"] == url
                     and abs(r["start"] - start) < 60), None)

    def toggle_reminder(self, i, prog):
        c = self.channels[i]
        st = prog[0].timestamp()
        rem = self.find_reminder(c.url, st)
        rems = self.s.setdefault("reminders", [])
        if rem:
            rems.remove(rem)
            self.osd("🔕 Herinnering weggehaald", 2000)
        else:
            rems.append({"id": uuid.uuid4().hex[:10], "channel_url": c.url, "channel_name": c.name,
                         "title": prog[2] or "", "start": st})
            self.osd(f"🔔 Herinnering: {prog[2]} ({prog[0].astimezone():%a %H:%M})", 2500)
        save_settings(self.s)

    def check_reminders(self):
        now = time.time()
        rems = self.s.get("reminders", [])
        for r in list(rems):
            if r["start"] - 60 <= now:
                rems.remove(r)
                if now - r["start"] < 600:           # niet meer melden als het al lang bezig is
                    popup = ReminderPopup(self, r)
                    self._popups = [p for p in getattr(self, "_popups", []) if p.isVisible()] + [popup]
                    popup.show()
                    QApplication.alert(self, 0)
                    self.osd(f"🔔 {r['title']} begint om {dt.datetime.fromtimestamp(r['start']):%H:%M} op {r['channel_name']}", 6000)
                    self.notify("Herinnering", f"{r['title']} begint om {dt.datetime.fromtimestamp(r['start']):%H:%M} "
                                               f"op {r['channel_name']}")
                save_settings(self.s)

    # ------------------------------------------------------------ slaaptimer
    SLEEP_MINUTES = (15, 30, 45, 60, 90, 120)

    @staticmethod
    def _dur_label(sec):
        n = max(1, int(round(sec / 60)))
        if n < 60:
            return f"{n} min"
        h, mm = divmod(n, 60)
        return f"{h} uur" + (f" {mm} min" if mm else "")

    def sleep_left(self):
        """Seconden tot de slaaptimer afgaat; None = uit; 'eov' = aan het eind van de film/aflevering."""
        sl = self.sleep
        if not sl:
            return None
        if sl.get("mode") == "eov":
            return "eov"
        return max(0.0, sl["at"] - time.time())

    def sleep_set(self, seconds=None, eov=False):
        self._sleep_volume_back()
        if eov:
            self.sleep = {"mode": "eov"}
            self.osd("Slaaptimer: stopt aan het eind van deze film / aflevering", 3000)
        else:
            at = time.time() + max(60, seconds or 0)
            self.sleep = {"mode": "time", "at": at}
            self.osd(f"Slaaptimer: stopt over {self._dur_label(at - time.time())} "
                     f"(om {dt.datetime.fromtimestamp(at):%H:%M})", 3000)
        self.sleep_timer.start()
        self._sleep_ui()

    def sleep_cancel(self, quiet=False):
        if not self.sleep:
            return
        self._sleep_volume_back()
        self.sleep = None
        self.sleep_timer.stop()
        if not quiet:
            self.osd("Slaaptimer uit", 2000)
        self._sleep_ui()

    def sleep_extend(self, minutes=15):
        sl = self.sleep
        left = self.sleep_left()
        base = left if isinstance(left, float) and sl and not sl.get("warned") else 0
        self.sleep_set(base + minutes * 60)

    def _sleep_ui(self):
        try:
            if self.ctl.isVisible():
                self.ctl.refresh()
        except Exception:
            pass

    def _sleep_volume_back(self):
        """Na het zachter worden (laatste 20 s) het gewone volume terug."""
        if self.sleep and self.sleep.get("faded"):
            self.sleep["faded"] = False
            try:
                self.player["volume"] = int(self.s.get("volume", 100))
            except Exception:
                pass

    def _sleep_tick(self):
        sl = self.sleep
        if not sl:
            self.sleep_timer.stop()
            return
        if sl.get("mode") == "eov":
            if self.vod is None:          # film gestopt of terug naar live: dan vervalt deze timer
                self.sleep_cancel(quiet=True)
            return
        left = sl["at"] - time.time()
        if left <= 60 and not sl.get("warned"):
            sl["warned"] = True
            self.osd("Slaaptimer: over 1 minuut stopt het afspelen.\n"
                     "Druk op een toets om 15 minuten te verlengen.", 12000)
        if sl.get("warned") and left <= 20:
            try:                           # rustig zachter in de laatste 20 seconden
                self.player["volume"] = max(0, int(float(self.s.get("volume", 100)) * max(0.0, left) / 20))
                sl["faded"] = True
            except Exception:
                pass
        if left <= 0:
            self.sleep_fire()

    def sleep_fire(self):
        """Slaaptimer is afgelopen: afspelen stoppen (een opname via de speler loopt door) en scherm uit."""
        self._sleep_volume_back()
        self.sleep = None
        self.sleep_timer.stop()
        if self.live_rec:
            try:
                self.player["mute"] = True
            except Exception:
                pass
            self.osd("Slaaptimer: de opname loopt door, het geluid staat uit", 6000)
        else:
            self.stop_playback()
        if self.s.get("sleep_screen_off", True):
            QTimer.singleShot(2000, self._screen_off)
        self._sleep_ui()

    def stop_playback(self):
        """Afspelen stoppen. Een film/aflevering onthoudt waar je was; bij live is Enter = weer verder kijken."""
        if self.vod is not None:
            v = self.vod
            self._save_vod_pos(v, self.prop("time-pos"), self.prop("duration"))
            save_settings(self.s)
            self.stop_vod()
            return
        self.want_play = False
        self.trick_stop()
        try:
            self.player.command("stop")
        except Exception:
            pass
        self.video.idle = True
        self.video.update()
        self.loading.done()
        self._slept = self.current is not None
        self.update_info()

    def _screen_off(self):
        """Monitor in slaapstand (Windows). Muis of toetsenbord maakt hem weer wakker."""
        if sys.platform != "win32" or self.want_play or self.vod is not None:
            return
        try:
            import ctypes
            ctypes.windll.user32.PostMessageW(int(self.winId()), 0x0112, 0xF170, 2)   # WM_SYSCOMMAND, SC_MONITORPOWER
        except Exception:
            pass

    def sleep_menu(self, parent=None):
        m = QMenu("Slaaptimer", parent or self)
        left = self.sleep_left()
        if left == "eov":
            T.menu_header(m, "Stopt aan het eind van deze film / aflevering", "sub")
        elif left is not None:
            at = dt.datetime.fromtimestamp(self.sleep["at"])
            T.menu_header(m, f"Stopt over {self._dur_label(left)}  (om {at:%H:%M})", "sub")
        if left is not None:
            m.addAction("Slaaptimer uitzetten", self.sleep_cancel)
            if left != "eov":
                m.addAction("15 minuten erbij", lambda: self.sleep_extend(15))
        T.menu_header(m, "Stoppen over")
        for n in self.SLEEP_MINUTES:
            m.addAction(self._dur_label(n * 60).replace("1 uur 30 min", "1½ uur"),
                        lambda n=n: self.sleep_set(n * 60))
        if self.vod is not None:
            m.addAction("Aan het eind van deze film / aflevering", lambda: self.sleep_set(eov=True))
        elif self.current is not None and self.channels:
            cur = self.now_next(self.channels[self.current], fetch=False)[0]
            if cur and cur[1].timestamp() - time.time() > 120:
                m.addAction(f"Na dit programma  ({cur[1].astimezone():%H:%M})",
                            lambda e=cur[1].timestamp(): self.sleep_set(e - time.time() + 30))
        if sys.platform == "win32":
            m.addSeparator()
            a = m.addAction("Daarna ook het scherm uitzetten")
            a.setCheckable(True)
            a.setChecked(bool(self.s.get("sleep_screen_off", True)))
            a.toggled.connect(lambda on: self.s.__setitem__("sleep_screen_off", on))
        return m

    def find_overlap(self, url, start, stop):
        return next((r for r in self.recs if r["channel_url"] == url and r["status"] in ("gepland", "bezig")
                     and r["start"] < stop and r["stop"] > start), None)

    def rec_for_programme(self, url, start, stop):
        """De opname waar minstens de helft van dit programma in valt; niet een buurprogramma dat alleen
        door de extra minuten voor/na een beetje overlapt."""
        return next((r for r in self.recs if r["channel_url"] == url and r["status"] in ("gepland", "bezig")
                     and min(r["stop"], stop) - max(r["start"], start) >= 0.5 * max(60, stop - start)), None)

    def plan_programme(self, i, prog):
        """Opnemen vanuit de planner/gids: sluit het aan op een geplande opname op dezelfde zender
        (programma's direct na elkaar), dan wordt het één doorlopende opname."""
        c = self.channels[i]
        start = prog[0].timestamp() - 60 * int(self.s["pad_before"])
        stop = prog[1].timestamp() + 60 * int(self.s["pad_after"])
        if prog[0].timestamp() <= time.time():
            start = max(start, time.time())
        near = next((r for r in self.recs if r["channel_url"] == c.url and r["status"] in ("gepland", "bezig")
                     and r["start"] <= stop + 60 and r["stop"] >= start - 60), None)
        if near is not None:
            if near["status"] == "gepland":
                near["start"] = min(near["start"], start)
            near["stop"] = max(near["stop"], stop)
            t = self.rec_threads.get(near["id"])
            if t is not None:                        # lopende losse opname: ook de opnemer langer laten doorgaan
                t.stop_ts = near["stop"]
            if prog[2] and prog[2] not in near["title"]:
                near["title"] = (near["title"] + " + " + prog[2]) if near["title"] else prog[2]
            self.osd(f"● Opname verlengd: {c.name} – {near['title']}", 3000)
            self.save_recs()
            return near
        return self.record_programme(i, prog)

    def add_recording(self, i, start, stop, title):
        c = self.channels[i]
        if self.find_overlap(c.url, start, stop):
            self.osd("Hiervoor staat al een opname gepland", 2500)
            return None
        rec = rec_mod.new_rec(c, start, stop, title)
        accs = self.s.get("accounts") or []
        if accs:
            rec["account"] = accs[self.s.get("account", 0)].get("name", "")
        self.recs.append(rec)
        if start <= time.time():
            self.start_recording(rec)
        else:
            self.osd(f"● Gepland: {c.name} – {title}  ({dt.datetime.fromtimestamp(start):%a %H:%M})", 3000)
            self.save_recs()
        return rec

    def record_programme(self, i, prog):
        start = prog[0].timestamp() - 60 * int(self.s["pad_before"])
        stop = prog[1].timestamp() + 60 * int(self.s["pad_after"])
        return self.add_recording(i, max(start, time.time()) if prog[0].timestamp() <= time.time() else start,
                                  stop, prog[2])

    def record_now(self):
        if self.live_rec:
            rec = self._rec(self.live_rec)
            if rec:
                self.stop_recording(rec, "gestopt")
            else:
                self.live_rec = None
            return
        if self.current is None or not self.want_play:
            return
        c = self.channels[self.current]
        cur, _ = self.now_next(c)
        self.add_recording(self.current, time.time(), time.time() + 4 * 3600, cur[2] if cur else "Opname")

    def record_current_programme(self):
        if self.current is None:
            return
        cur, _ = self.now_next(self.channels[self.current])
        if not cur:
            self.osd("Geen programma-info: gebruik 'Opnemen wat je kijkt' (O)", 3000)
            return
        self.record_programme(self.current, cur)

    def schedule_dialog(self, i=None, start=None, stop=None, title=""):
        d = rec_mod.ScheduleDialog(self, i, start, stop, title)
        if d.exec() == QDialog.Accepted:
            ci, st, sp, t = d.values()
            self.add_recording(ci, st, sp, t)

    def open_recordings(self):
        self.go("recs")

    def open_planner(self):
        """Opnames plannen: per zender en per dag (tot 7 dagen vooruit) aanvinken."""
        import planner
        if getattr(self, "planner", None) is None:
            self.planner = planner.PlannerDialog(self)
        else:
            self.planner._fill_days()
            self.planner._fill_groups()
        self.planner.show()
        self.planner.raise_()
        self.planner.activateWindow()

    def confirm_switch(self, target, action="overschakelen"):
        """Waarschuw als wisselen een lopende opname zou stoppen of verstoren."""
        if self.live_rec:
            rec = self._rec(self.live_rec)
            if rec and (target is None or target.url != rec["channel_url"]):
                r = QMessageBox.question(self, "Opname loopt",
                                         f"Er loopt een opname van {rec['channel_name']}.\n"
                                         f"Bij {action} stopt die opname.\n\nToch doorgaan?")
                if r != QMessageBox.Yes:
                    return False
                self.stop_recording(rec, "gestopt")
        bg = [r for r in self.recs if r["status"] == "bezig" and r.get("engine") == "los"]
        if bg and self.max_connections() <= 1 and target is not None and target.url not in [r["channel_url"] for r in bg]:
            rec = bg[0]
            box = QMessageBox(self)
            box.setWindowTitle("Opname op de achtergrond")
            box.setText(f"Er wordt op de achtergrond {rec['channel_name']} opgenomen.\n"
                        "Je account staat maar 1 verbinding tegelijk toe, dus een andere zender kijken\n"
                        "verstoort waarschijnlijk de opname.")
            watch = box.addButton(f"Kijk naar {rec['channel_name']} (opname loopt door)", QMessageBox.AcceptRole)
            anyway = box.addButton("Toch andere zender", QMessageBox.DestructiveRole)
            box.addButton("Annuleren", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() == watch:
                self._move_bg_to_player(rec)
                return False
            return box.clickedButton() == anyway
        return True

    def _move_bg_to_player(self, rec):
        t = self.rec_threads.pop(rec["id"], None)
        if t:
            t.stop()
        i = self.channel_by_url(rec["channel_url"])
        if i is None:
            return
        rec["engine"] = "speler"
        base, ext = os.path.splitext(rec["file"])
        part = rec_mod.unique_path(f"{base} (deel {len(rec.get('parts', [])) + 1}){ext}")
        rec.setdefault("parts", [rec["file"]]).append(part)
        self.live_rec = rec["id"]
        self.play(i, internal=True)
        try:
            self.player["stream-record"] = part
        except Exception:
            pass
        self.save_recs()

    def play_file(self, path, title):
        self.play_vod(path, title, {"kind": "recording"})

    def hide_osds(self):
        if self.osd_edit:
            return
        for w in (self.banner, self.vol_osd, self.status_osd, self.mini, self.ctl, self.topnav, self.info_osd):
            w.hide_timer.stop()
            w.hide()
        self.ctl.tick.stop()

    def check_blank(self):
        """Gepauzeerd en niemand doet iets? Na 'blank_after_min' minuten het beeld zwart (OLED)."""
        try:
            mins = float(self.s.get("blank_after_min", 5) or 0)
        except Exception:
            mins = 0
        now = time.time()
        pos = QCursor.pos()
        if pos != self._blank_pos:
            self._blank_pos = pos
            self._user_act = now
        playing = (self.current is not None or self.vod is not None) and self.video.isVisible()
        try:
            paused = playing and bool(self._opt("pause"))
        except Exception:
            paused = False
        if not paused:
            self._paused_since = None
        elif self._paused_since is None:
            self._paused_since = now
        b = self.blank
        if b.isVisible():
            if not paused or now - self._user_act < 1.5 or mins <= 0:
                b.wake()
                self._user_act = now
            elif int(now) % 20 == 0:
                b.update()                       # tekstje verspringt
            return
        if (mins > 0 and paused and self.isVisible() and not self.isMinimized()
                and QApplication.activePopupWidget() is None and QApplication.activeModalWidget() is None
                and now - self._paused_since >= mins * 60 and now - self._user_act >= mins * 60):
            self.hide_osds()
            b.show_blank()

    def oled_offset(self):
        """OLED-bescherming: OSD's schuiven elke 2 minuten een paar pixels op."""
        from PySide6.QtCore import QPoint
        if not self.s.get("oled_protect", True):
            return QPoint(0, 0)
        steps = [(0, 0), (4, 2), (-3, 4), (-4, -2), (3, -4), (0, 3)]
        x, y = steps[int(time.time() // 120) % len(steps)]
        return QPoint(x, y)

    def open_search(self, text=""):
        if getattr(self, "search_dlg", None) is None:
            self.search_dlg = SearchDialog(self)
        self.search_dlg.open(text)

    def show_vod_item(self, kind, item, play=False):
        """Film of serie uit Zoeken tonen (pagina Films/Series, met de details open)."""
        page = self.films if kind == "movie" else self.series
        self.go("movies" if kind == "movie" else "series")
        page.reveal(item, play=play)

    def do_backup(self):
        import backup
        backup.make_backup(self)

    def do_restore(self):
        import backup
        backup.restore_backup(self)

    def open_selftest(self):
        from selftest import SelfTestDialog
        SelfTestDialog(self).exec()

    def copy_diagnosis(self):
        """Versies, instellingen (zonder wachtwoord) en de laatste fouten naar het klembord."""
        # Alleen de laatste 3 dagen: oude meldingen van eerdere versies maken de diagnose onoverzichtelijk.
        since = (dt.datetime.now() - dt.timedelta(days=3)).strftime("%Y-%m-%d")

        def tail(path, n):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
            except OSError:
                return "(geen)\n"
            out, keep = [], False
            for line in lines:
                m = re.match(r"(?:=+ ZoomTV \S+ \w+ op )?(\d{4}-\d{2}-\d{2}) ", line.lstrip("\n"))
                if m:
                    keep = m.group(1) >= since
                elif line.startswith("=====") and " op " in line:
                    d = re.search(r"(\d{4}-\d{2}-\d{2})", line)
                    keep = bool(d and d.group(1) >= since)
                if keep:
                    out.append(line)
            return "".join(out[-n:]) or "(niets in de afgelopen 3 dagen)\n"
        mpv_ver = "?"
        try:
            mpv_ver = self.prop("mpv-version") or "?"
        except Exception:
            pass
        info = [f"ZoomTV {APP_VERSION} · Python {sys.version.split()[0]} · {sys.platform} · {mpv_ver}",
                f"Bron: {self.s.get('source')} · zenders: {len(self.channels)} · EPG: {len(self.epg) if self.epg else 0}",
                f"Decoder: {self.s.get('hwdec_mode')} (actief: {self.prop('hwdec-current')}) · kwaliteit: {self.s.get('quality')} "
                f"· RTX VSR {'aan ×%g' % self.vsr_state() if self.vsr_state() else ('gevraagd' if self.s.get('rtx_vsr') else 'uit')}"
                f"{' (mislukt)' if getattr(self, '_vsr_failed', False) else ''} · vf {self.prop('vf')}",
                f"Zoom: {self.zoom_mode} · Superzoom {self.s.get('superzoom_strength')}%/{self.s.get('superzoom_crop')}%",
                f"HDR-piek scherm {self.s.get('hdr_peak') or 'auto'} · HDR: modus {self.s.get('hdr_mode')} · doorgeven {getattr(self, '_hdr_hint', None)} · "
                f"beeld {(self.prop('video-params') or {}).get('gamma')} → scherm {(self.prop('video-target-params') or {}).get('gamma')} · "
                f"toon {self.s.get('tone_mapping')} · SDR-piek {self.s.get('sdr_peak') or 'auto'} · {self.hdr_info()}",
                f"OSD: kijkmodus {self.player_mode} · balk zichtbaar {self.ctl.isVisible()} {self.ctl.geometry().getRect()} "
                f"· muislaag {self.catcher.isVisible()} · video {self.ctl.vrect().getRect()} · app {QApplication.applicationState().name} "
                f"· venster fs {self.isFullScreen()} · dekkend {self.s.get('osd_opaque')} · 1 cm = {self.px_per_cm():.0f} px "
                f"· vo {self.prop('current-vo')} · d3d11-flip {self._opt('d3d11-flip')}",
                f"Buffer: nu {self.prop('demuxer-cache-duration')} s · max {self._opt('cache-secs')} s / vooruit {self._opt('demuxer-readahead-secs')} s "
                f"· startbuffer {self.s.get('prebuffer', 2)} s · binnenkomst {round((self.prop('cache-speed') or 0) * 8 / 1e6, 1)} Mbit/s "
                f"· beeld {round((self.prop('video-bitrate') or 0) / 1e6, 1)} Mbit/s · bufferen {self.prop('paused-for-cache')} "
                f"· formaat {self.s.get('xt_format')} · stream {str(self.prop('path') or '').rsplit('.', 1)[-1][:6]} "
                f"· status {(self.prop('demuxer-cache-state') or {}).get('underrun')}/{(self.prop('demuxer-cache-state') or {}).get('eof')}",
                "Klikken: " + (" · ".join(f"{k}: {v}×" for k, v in getattr(self, "_click_stats", {}).items()) or "niets bijzonders"),
                f"Geluid: ao {self.prop('current-ao')} · codec {self.prop('audio-codec-name')} · uit {(self.prop('audio-out-params') or {}).get('hr-channels')} "
                f"{(self.prop('audio-out-params') or {}).get('samplerate')} Hz · formaat {(self.prop('audio-out-params') or {}).get('format')} "
                f"· apparaat {self.audio_dev_name()} ({self.audio_mode()}) · exclusief {self.s.get('audio_exclusive')} · kanalen {self.s.get('audio_out') or 'auto-safe'}",
                f"Prestaties: scherm {self.prop('display-fps')} Hz · vloeiend {self._opt('interpolation')} · video-sync {self._opt('video-sync')} "
                f"· tekentempo interval {getattr(self, '_sync_iv', 1)} · flip {getattr(self, '_flip_on', None)} · 4K-licht {getattr(self, '_perf_light', None)} · weggevallen beelden {self.prop('frame-drop-count')}/"
                f"{self.prop('decoder-frame-drop-count')} · te laat {self.prop('vo-delayed-frame-count')} "
                f"· gemeten {self.prop('estimated-display-fps')} Hz · jitter {self.prop('vsync-jitter')} "
                f"· mistimed {self.prop('mistimed-frame-count')} · sync actief {self.prop('display-sync-active')} "
                f"· A-V {self.prop('avsync')} · snelheid {self.prop('video-speed-correction')}/{self.prop('audio-speed-correction')} "
                f"· venster-scherm {self.screen().name() if self.screen() else '?'}/"
                f" · cscale {self._opt('cscale')} "
                f"· AI {self.s.get('ai_shader') or 'uit'}",
                f"Schermen: {', '.join(f'{sc.name()} {sc.geometry().width()}x{sc.geometry().height()}' for sc in QApplication.screens())}",
                "", "---- fouten.log (laatste regels) ----", tail(ERROR_LOG, 80),
                "---- crash.log ----", crash_tail(os.path.join(SETTINGS_DIR, "crash.log"), 60, since),
                "---- hang.log (waar ZoomTV vastliep) ----", tail(os.path.join(SETTINGS_DIR, "hang.log"), 60),
                "---- mpv.log (fouten/waarschuwingen) ----"]
        try:
            with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
                info.append("".join([l for l in f.readlines() if "][e][" in l or "][w][" in l][-40:]))
        except OSError:
            info.append("(geen)")
        QApplication.clipboard().setText(_scrub("\n".join(info)))
        QMessageBox.information(self, APP_NAME, "De diagnose staat op het klembord (zonder je wachtwoord).\n"
                                                "Plak hem met Ctrl+V in je hulpvraag.")

    def open_error_log(self):
        from PySide6.QtGui import QDesktopServices
        if not os.path.exists(ERROR_LOG):
            QMessageBox.information(self, APP_NAME, "Er zijn nog geen fouten vastgelegd. 👍")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(ERROR_LOG))

    def guide_to_other_screen(self):
        """TV-gids volledig scherm op de andere monitor; de video blijft hier volledig beeld."""
        screens = QApplication.screens()
        others = [sc for sc in screens if sc != self.screen()]
        if not others:
            self.osd("Geen tweede scherm gevonden", 2500)
            return
        self.s["guide_screen"] = others[0].name()
        self.s["guide_fullscreen"] = True
        self.open_guide()

    def set_superzoom_strength(self, v):
        if self.zoom_mode != 1:
            self.set_zoom(1, remember=True, quiet=True)
        self.s["superzoom_strength"] = int(v)
        self._sz_a = None
        self.update_superzoom()

    def set_superzoom_crop(self, v):
        if self.zoom_mode != 1:
            self.set_zoom(1, remember=True, quiet=True)
        self.s["superzoom_crop"] = int(v)
        self._sz_a = None
        self.update_superzoom()

    def audio_menu(self, parent):
        menu = QMenu(parent)
        menu.addMenu(self.audio_device_menu(menu))
        menu.addSeparator()
        tracks = self._audio_tracks()
        for t in tracks:
            a = menu.addAction(self._track_label(t), lambda tid=t.get("id"): self._set_track("aid", tid))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")))
        if not tracks:
            menu.addAction("Geen audiosporen").setEnabled(False)
        menu.addSeparator()
        adv = menu.addMenu("Meer geluidsopties")             # compact: minder vaak nodig
        sub = adv.addMenu("Twee talen door elkaar?")
        cur = self.dual_mode()
        for mode, label in self.DUAL_LABELS.items():
            a = sub.addAction(label, lambda mode=mode: self.set_dual(mode))
            a.setCheckable(True)
            a.setChecked(mode == cur)
        adv.addSeparator()
        for key, label in (("audio_norm", "Gelijk volume (normaliseren)"), ("audio_night", "Nachtmodus (harde geluiden zachter)")):
            a = adv.addAction(label, lambda key=key, label=label: self.toggle_audio(key, label))
            a.setCheckable(True)
            a.setChecked(bool(self.s.get(key)))
        adv.addSeparator()
        try:
            delay = float(self.player["audio-delay"])
        except Exception:
            delay = 0.0
        adv.addAction(f"Geluid 50 ms eerder  (nu {delay * 1000:+.0f} ms)", lambda: self.audio_delay(-0.05))
        adv.addAction("Geluid 50 ms later", lambda: self.audio_delay(0.05))
        adv.addAction("Geluid: vertraging resetten", lambda: self.audio_delay(None))
        return menu

    # grootte in pixels (mpv: bij een beeldhoogte van 720; schaalt mee met het scherm)
    SUB_SIZES = (("Klein", 30), ("Normaal", 38), ("Groot", 48), ("Extra groot", 60))
    SUB_POS = (("Onderin", 100), ("Iets hoger", 92), ("Hoog", 82))
    SUB_STYLES = ("Origineel (zoals de zender / film)", "Wit met zwarte rand", "Wit op donker vlak",
                  "Geel met zwarte rand", "Eigen instelling")
    # stijl -> kleur tekst, kleur rand, dikte rand, schaduw, donker vlak
    SUB_PRESETS = {1: ("#FFFFFF", "#000000", 3.2, 0, False),
                   2: ("#FFFFFF", "#000000", 0.0, 0, True),
                   3: ("#FFE14D", "#000000", 3.2, 0, False)}

    def sub_val(self, key):
        """Ondertitel-instelling met standaardwaarde (ook voor oude instellingen zonder deze sleutels)."""
        s = self.s
        if key == "sub_px":
            if s.get("sub_px"):
                return int(s["sub_px"])
            return self.SUB_SIZES[max(0, min(3, int(s.get("sub_size", 1))))][1]
        defaults = {"sub_font": "", "sub_bold": True, "sub_color": "#FFFFFF", "sub_border_color": "#000000",
                    "sub_border": 3.0, "sub_shadow": 0, "sub_box": False, "sub_box_alpha": 75}
        return s.get(key, defaults.get(key))

    def sub_options(self):
        """mpv-opties voor ondertitels uit de instellingen (lettertype, grootte, rand, stijl, positie, taal)."""
        s = self.s
        pos = self.SUB_POS[max(0, min(2, int(s.get("sub_pos", 0))))][1]
        style = max(0, min(4, int(s.get("sub_style", 0))))
        o = {"sub-scale": "1", "sub-font-size": str(self.sub_val("sub_px")), "sub-pos": str(pos),
             "sub-font": self.sub_val("sub_font") or "sans-serif",
             "slang": "nl,nld,dut" if s.get("sub_auto_nl", True) else "",
             "sub-auto": "fuzzy"}            # eigen bestanden: 'Film.nl.srt' naast 'Film.mkv' vanzelf erbij
        if style == 0:
            # origineel: opgemaakte (ASS-)ondertitels houden hun eigen stijl; gewone tekst krijgt een nette rand
            o.update({"sub-ass-override": "yes", "sub-bold": "no", "sub-color": "#FFFFFF",
                      "sub-border-color": "#000000", "sub-border-size": "3", "sub-shadow-offset": "1",
                      "sub-back-color": "#00000000", "sub-border-style": "outline-and-shadow"})
            return self._sub_aliases(o)
        if style in self.SUB_PRESETS:
            col, bcol, bsize, shadow, box = self.SUB_PRESETS[style]
        else:
            col, bcol = self.sub_val("sub_color"), self.sub_val("sub_border_color")
            bsize, shadow, box = float(self.sub_val("sub_border")), int(self.sub_val("sub_shadow")), bool(self.sub_val("sub_box"))
        o.update({"sub-ass-override": "force", "sub-bold": "yes" if self.sub_val("sub_bold") else "no",
                  "sub-color": col, "sub-shadow-offset": str(shadow), "sub-shadow-color": "#000000"})
        if box:
            alpha = "%02X" % int(255 * int(self.sub_val("sub_box_alpha")) / 100)
            o.update({"sub-border-style": "opaque-box", "sub-back-color": f"#{alpha}000000",
                      "sub-border-color": f"#{alpha}000000", "sub-border-size": "0"})
        else:
            o.update({"sub-border-style": "outline-and-shadow", "sub-back-color": "#00000000",
                      "sub-border-color": bcol, "sub-border-size": str(bsize)})
        return self._sub_aliases(o)

    @staticmethod
    def _sub_aliases(o):
        """mpv 0.38+ noemt de rand om de letters 'outline' (sub-outline-size/-color); oudere versies 'border'.
        Beide meegeven: wat deze mpv niet kent wordt overgeslagen."""
        if "sub-border-size" in o:
            o["sub-outline-size"] = o["sub-border-size"]
        if "sub-border-color" in o:
            o["sub-outline-color"] = o["sub-border-color"]
        return o

    # ------------------------------------------------------------ OpenSubtitles
    def settings_dir(self):
        return SETTINGS_DIR

    def opensubs_client(self):
        import opensubs
        if getattr(self, "_os_client", None) is None:
            self._os_client = opensubs.Client(APP_VERSION)
        self._os_client.configure(self.s.get("os_key", "").strip(), self.s.get("os_user", "").strip(),
                                  self.s.get("os_pass", ""))
        return self._os_client

    def opensubs_search(self):
        if not self.s.get("os_key"):
            QMessageBox.information(self, "Ondertitels zoeken",
                                    "Vul eerst je OpenSubtitles-gegevens in: Instellingen > Ondertitels.\n\n"
                                    "Nodig (gratis): een account op opensubtitles.com en een API-sleutel "
                                    "(op de site: je naam rechtsboven > API consumers).")
            return self.open_settings()
        import opensubs
        opensubs.SearchDialog(self).exec()

    def load_external_sub(self, path):
        """Een losse ondertitel (bijv. van OpenSubtitles) toevoegen aan wat er speelt, en meteen kiezen."""
        try:
            self.player.command("sub-add", path, "select", os.path.basename(path))
        except Exception as e:
            QMessageBox.warning(self, "Ondertitel", f"Laden is mislukt: {e}")
            return
        for k, v in self.sub_options().items():
            try:
                self.player[k] = v
            except Exception:
                pass

    def sub_dialog(self):
        import extras
        extras.SubtitleDialog(self).exec()

    def set_sub(self, key, val):
        """Ondertitel-instelling wijzigen, meteen toepassen en onthouden."""
        self.s[key] = val
        for k, v in self.sub_options().items():
            try:
                self.player[k] = v
            except Exception:
                pass
        if key == "sub_auto_nl" and val:
            # nu meteen: een Nederlands spoor kiezen als dat er is
            for t in (self.prop("track-list") or []):
                if t.get("type") == "sub" and str(t.get("lang", "")).lower() in ("nl", "nld", "dut"):
                    self._set_track("sid", t.get("id"))
                    break
        self.save_now()

    def sub_delay(self, d):
        try:
            cur = 0.0 if d is None else float(self.player["sub-delay"] or 0) + d
            self.player["sub-delay"] = round(cur, 2)
            self.osd(f"Ondertitels {abs(cur):.1f} s {'later' if cur > 0 else 'eerder'}".replace(".", ",") if cur else
                     "Ondertitels: timing gereset", 1500)
        except Exception:
            pass

    def sub_delay_slider(self, menu, delay):
        """Schuif in het menu: ondertitels -10 s (eerder) tot +10 s (later), in stapjes van 0,1 s."""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(14, 8, 14, 6)
        lab = QLabel()
        sl = QSlider(Qt.Horizontal)
        sl.setRange(-100, 100)                 # tienden van seconden
        sl.setPageStep(10)
        sl.setMinimumWidth(300)
        sl.setValue(int(round(delay * 10)))

        def show(val):
            sec = val / 10.0
            lab.setText("Timing: precies" if not val else
                        f"Ondertitels {abs(sec):.1f} s {'later' if sec > 0 else 'eerder'}".replace(".", ","))

        def changed(val):
            show(val)
            try:
                self.player["sub-delay"] = round(val / 10.0, 2)
            except Exception:
                pass
        show(sl.value())
        sl.valueChanged.connect(changed)
        hint = QLabel("← eerder        slepen, scrollen of pijltjes        later →")
        hint.setObjectName("Muted")
        v.addWidget(lab)
        v.addWidget(sl)
        v.addWidget(hint)
        act = QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        return sl

    def subs_menu(self, parent):
        menu = QMenu(parent)
        subs = [t for t in (self.prop("track-list") or []) if t.get("type") == "sub"]
        off = menu.addAction("Uit", lambda: self._set_track("sid", "no"))
        off.setCheckable(True)
        off.setChecked(not any(t.get("selected") for t in subs))
        for t in subs:
            lang = str(t.get("lang") or "")
            name = {"nl": "Nederlands", "nld": "Nederlands", "dut": "Nederlands", "en": "Engels", "eng": "Engels",
                    "de": "Duits", "ger": "Duits", "deu": "Duits", "fr": "Frans", "fre": "Frans", "fra": "Frans"
                    }.get(lang.lower(), lang)
            extra = [x for x in (t.get("title"), "alleen vertaalde stukjes" if t.get("forced") else None,
                                 "teletekst" if "teletext" in str(t.get("codec", "")) else None) if x]
            a = menu.addAction(" · ".join([x for x in [name] + extra if x]) or f"Spoor {t.get('id')}",
                               lambda tid=t.get("id"): self._set_track("sid", tid))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")))
        if not subs:
            na = menu.addAction("(deze uitzending heeft geen ondertitels)")
            na.setEnabled(False)

        s = self.s
        menu.addSeparator()
        if self.vod is not None:
            menu.addAction(T.micon("search"), "Ondertitels zoeken op OpenSubtitles…", self.opensubs_search)
        look = menu.addMenu(T.micon("palette"), "Weergave")        # compact: in een submenu

        def choice(title, items, key, cur):
            sm = look.addMenu(title)
            for n, label in enumerate(items):
                a = sm.addAction(label, lambda n=n: self.set_sub(key, n))
                a.setCheckable(True)
                a.setChecked(n == cur)
        px = self.sub_val("sub_px")
        szm = look.addMenu(f"Grootte: {px} px")
        for label, v in self.SUB_SIZES:
            a = szm.addAction(f"{label}  ({v} px)", lambda v=v: self.set_sub("sub_px", v))
            a.setCheckable(True)
            a.setChecked(v == px)
        choice(f"Stijl: {self.SUB_STYLES[int(s.get('sub_style', 0))].split(' (')[0]}", self.SUB_STYLES[:4],
               "sub_style", int(s.get("sub_style", 0)))
        choice(f"Positie: {self.SUB_POS[int(s.get('sub_pos', 0))][0]}", [x[0] for x in self.SUB_POS],
               "sub_pos", int(s.get("sub_pos", 0)))
        look.addAction("Lettertype, grootte en rand aanpassen…", self.sub_dialog)
        nl = look.addAction("Nederlandse ondertitels automatisch aan",
                            lambda: self.set_sub("sub_auto_nl", not s.get("sub_auto_nl", True)))
        nl.setCheckable(True)
        nl.setChecked(bool(s.get("sub_auto_nl", True)))
        try:
            delay = float(self.player["sub-delay"] or 0)
        except Exception:
            delay = 0.0
        tm = menu.addMenu(f"Timing  (nu {delay:+.1f} s)" if delay else "Timing")
        self.sub_delay_slider(tm, delay)
        tm.addSeparator()
        tm.addAction("1 s eerder", lambda: self.sub_delay(-1.0))
        tm.addAction("1 s later", lambda: self.sub_delay(1.0))
        tm.addAction("0,1 s eerder", lambda: self.sub_delay(-0.1))
        tm.addAction("0,1 s later", lambda: self.sub_delay(0.1))
        if delay:
            tm.addAction("Timing resetten", lambda: self.sub_delay(None))
        return menu

    # ------------------------------------------------------------ terugkijken
    def can_catchup(self, c, prog):
        """Kan dit programma (verleden of nu bezig) teruggekeken worden?"""
        if not self.xtream or not c.archive_days or c.stream_id is None or not prog:
            return False
        now = time.time()
        return prog[0].timestamp() < now and prog[0].timestamp() > now - c.archive_days * 86400

    def catchup_play(self, i, prog, offset=0):
        c = self.channels[i]
        if not self.can_catchup(c, prog):
            self.osd("Terugkijken is voor deze zender niet beschikbaar", 2500)
            return
        minutes = int((prog[1].timestamp() - prog[0].timestamp()) / 60) + 5
        url = self.xtream.timeshift_url(c.stream_id, prog[0], minutes)
        live = prog[1].timestamp() > time.time()
        title = f"{c.name} – {prog[2] or 'programma'}  ({prog[0].astimezone():%a %H:%M})"
        self.play_vod(url, title, {"kind": "catchup", "channel_url": c.url, "live": live,
                                   "plot": (prog[3] if len(prog) > 3 else "") or ""},
                      start_at=offset if offset > 30 else None, from_start=offset <= 30)
        if offset > 30:
            self.osd(f"⟲ Terugkijken vanaf {(prog[0] + dt.timedelta(seconds=offset)).astimezone():%H:%M}", 2500)
        else:
            self.osd("⟲ Vanaf het begin" if live else "⟲ Terugkijken", 2500)

    def restart_current(self):
        """Huidig programma vanaf het begin (als de provider dat ondersteunt)."""
        if self.current is None:
            return
        cur, _ = self.now_next(self.channels[self.current])
        self.catchup_play(self.current, cur)

    # ------------------------------------------------------------ spoelen (trick-play)
    TRICK_SPEEDS = [2, 4, 8, 16, 32]

    def trick(self, direction):
        """⏩ (direction=1) of ⏪ (direction=-1); elke klik sneller: 2× 4× 8× 16× 32×."""
        if direction < 0:
            self.shifted = True
        cur = getattr(self, "trick_speed", 0)
        if direction > 0:
            nxt = 2 if cur <= 0 else next((x for x in self.TRICK_SPEEDS if x > cur), self.TRICK_SPEEDS[-1])
        else:
            nxt = -2 if cur >= 0 else -next((x for x in self.TRICK_SPEEDS if x > -cur), self.TRICK_SPEEDS[-1])
        self._apply_trick(nxt)

    def trick_stop(self):
        if getattr(self, "trick_speed", 0):
            self._apply_trick(0)

    def _apply_trick(self, sp):
        p = self.player
        if not p:
            return
        was = getattr(self, "trick_speed", 0)
        self.trick_speed = sp
        if not hasattr(self, "trick_timer"):
            self.trick_timer = QTimer(self)
            self.trick_timer.setInterval(250)
            self.trick_timer.timeout.connect(self._trick_tick)
        try:
            if sp == 0:
                self.trick_timer.stop()
                tpos = self._trick_pos
                self._trick_pos = None
                p["speed"] = 1.0
                if was:
                    # Na het spoelen opnieuw (precies) naar de huidige plek springen: dan zetten mpv beeld en
                    # geluid weer gelijk. Zonder dit liepen ze na snel vooruit/terug uit elkaar (het geluid
                    # bleef achter op de sprongetjes en de snelheidswissel).
                    pos = tpos if (tpos is not None and was not in (1, 2)) else (self.prop("time-pos") or tpos)
                    if pos is not None:
                        try:
                            p.command_async("seek", f"{max(0.0, float(pos)):.3f}", "absolute+exact")
                        except Exception:
                            pass
                p["pause"] = False
                if was:
                    p["mute"] = getattr(self, "_mute_before_trick", False)
            else:
                if not was:
                    self._mute_before_trick = bool(self._opt("mute"))
                p["mute"] = True                  # geen piepend geluid tijdens het spoelen
                if 0 < sp <= 2:                   # 2× vooruit: gewoon sneller afspelen (met beeld)
                    self.trick_timer.stop()
                    p["pause"] = False
                    p["speed"] = float(sp)
                else:                             # 4× en sneller, of achteruit: in sprongjes (zoals een tv-box)
                    p["speed"] = 1.0
                    p["pause"] = True
                    if not self.trick_timer.isActive():
                        self._trick_pos = self.prop("time-pos") or 0.0
                    self.trick_timer.start()
        except Exception:
            pass
        self.status_osd.refresh()
        if self.ctl.isVisible():
            self.ctl.refresh()

    def _trick_tick(self):
        sp = getattr(self, "trick_speed", 0)
        if not sp or self.player is None:
            return self.trick_timer.stop()
        step = sp * 0.25
        # eigen doelpositie bijhouden: zo blijft de snelheid kloppen, ook als een sprong
        # op een keyframe 'vastklikt' (anders telt die afwijking bij elke sprong op)
        pos = getattr(self, "_trick_pos", None)
        if pos is None:
            pos = self.prop("time-pos") or 0
        lo, hi = self.seek_range()
        if (sp < 0 and pos + step <= lo + 0.5) or (sp > 0 and hi is not None and pos + step >= hi - 1.0):
            # begin van de buffer/film of live-rand bereikt: gewoon verder afspelen
            try:
                self.player.command("seek", str(lo if sp < 0 else max(lo, (hi or pos) - 1.5)), "absolute")
            except Exception:
                pass
            self._apply_trick(0)
            self.osd("⏮ Begin bereikt" if sp < 0 else "Live bereikt", 1500)
            return
        self._trick_pos = pos + step
        try:
            self.player.command("seek", f"{self._trick_pos:.2f}", "absolute+keyframes")
        except Exception:
            pass

    def seek_range(self):
        """(begin, eind) waarbinnen gespoeld kan worden. Eind = None als onbekend."""
        if self.vod is not None and self.prop("duration"):
            return 0.0, float(self.prop("duration"))
        st = self.prop("demuxer-cache-state") or {}
        ranges = st.get("seekable-ranges") or []
        if ranges:
            return float(ranges[0].get("start", 0) or 0), float(ranges[-1].get("end", 0) or 0)
        return 0.0, None

    def behind_live(self):
        """Hoeveel seconden je bij live tv achter het live-beeld zit (gepauzeerd of teruggespoeld)."""
        if self.vod is not None:
            return 0.0
        lo, hi = self.seek_range()
        pos = self.prop("time-pos")
        if hi is None or pos is None:
            return 0.0
        return max(0.0, hi - pos)

    # ------------------------------------------------------------ tijdbalk live tv
    def live_target_kind(self, t):
        """Wat er gebeurt als je naar tijdstip t sleept (tekst voor bij de tijdbalk)."""
        now = time.time()
        if t >= now - 5:
            return "● live"
        lo, hi = self.seek_range()
        if hi and now - t <= (hi - lo) - 1:
            return "uit de buffer"
        if self.current is not None:
            c = self.channels[self.current]
            if self.can_catchup(c, self.now_next(c)[0]):
                return "⟲ terugkijken via provider"
        return "verder terug kan niet (buffer te kort)"

    def seek_live_to(self, t):
        """Live tv naar tijdstip t: uit de eigen buffer, anders via terugkijken bij de provider."""
        now = time.time()
        if t >= now - 5:
            return self.go_live()
        lo, hi = self.seek_range()
        span = (hi - lo) if hi else 0
        if hi and now - t <= span - 1:
            self.trick_stop()
            self.shifted = True
            try:
                self.player["pause"] = False
                self.player.command("seek", str(hi - (now - t)), "absolute")
            except Exception:
                pass
            self.osd(f"⏱ {dt.datetime.fromtimestamp(t):%H:%M}", 1500)
            return
        if self.current is not None:
            c = self.channels[self.current]
            cur = self.now_next(c)[0]
            if self.can_catchup(c, cur):
                return self.catchup_play(self.current, cur, offset=t - cur[0].timestamp())
        if hi:
            self.trick_stop()
            self.shifted = True
            try:
                self.player.command("seek", str(lo + 1), "absolute")
            except Exception:
                pass
        self.osd(f"Verder terug kan niet: alleen de laatste {int(span // 60)} min. staan in de buffer", 3000)

    def go_live(self):
        self.trick_stop()
        self.shifted = False
        lo, hi = self.seek_range()
        try:
            self.player["pause"] = False
            if hi:
                self.player.command("seek", str(max(lo, hi - 1.5)), "absolute")
        except Exception:
            pass
        self.osd("● LIVE", 1200)

    def stop_vod(self):
        try:
            self.player.command("stop")
        except Exception:
            pass
        self.video.idle = True
        self.video.update()
        self.vod, self.vod_queue = None, []
        self.exit_player()

    def on_escape(self):
        if self.mini.isVisible():
            return self.mini.fade_out()
        if self.player_mode:
            self.exit_player()
        elif self.isFullScreen():
            self.toggle_window_fs()
        elif self.page_key() != "home":
            self.go("home")

    def toggle_pause(self):
        if getattr(self, "trick_speed", 0):      # tijdens spoelen: spatie/▶ = normaal verder
            return self.trick_stop()
        self.shifted = True                      # pauze = je loopt achter op live
        try:
            self.player["pause"] = not self._opt("pause")
            self.status_osd.refresh()
            if self.vod is not None:
                self.banner.show_vod(2500)
        except Exception:
            pass

    def open_settings(self, tab=None):
        if getattr(self, "_in_settings", False):
            return
        if QApplication.activePopupWidget() is not None:       # nog in een menu: eerst dat laten sluiten
            QTimer.singleShot(0, lambda: self.open_settings(tab))
            return
        self._in_settings = True
        try:
            self._open_settings(tab)
        finally:
            self._in_settings = False

    def _open_settings(self, tab=None):
        d = SettingsDialog(self, self.s)
        if tab:
            for i in range(d.tabs.count()):
                if d.tabs.tabText(i) == tab:
                    d.tabs.setCurrentIndex(i)
        old_media = (list(self.s.get("media_dirs") or []), self.s.get("tmdb_key", ""))
        if d.exec() != QDialog.Accepted:
            return
        QTimer.singleShot(0, lambda om=old_media: self._media_settings_changed(om))
        old = (self.s["source"], self.s["xt_server"], self.s["xt_user"], self.s["xt_pass"], self.s["xt_format"],
               self.s["playlist"], self.s["epg"], self.s.get("epg_extra", ""), self.s["user_agent"])
        accs, new_idx, old_idx = d.account_result()
        if new_idx != old_idx and not self._may_switch_account():
            return
        if new_idx != old_idx:
            if old_idx is not None:
                accs[old_idx]["state"] = self._take_state()
            self._put_state(accs[new_idx].pop("state", {}))
            self._stop_for_switch()
        self.s["accounts"], self.s["account"] = accs, new_idx
        old_theme = self.s.get("theme") or "indigo"
        old_layout = self.s.get("live_layout") or "gids"
        old_scale = float(self.s.get("ui_scale") or 1.0)
        old_logos = bool(self.s.get("show_logos", True))
        old_clean = bool(self.s.get("clean_names", True))
        self.s.update(d.values())
        if bool(self.s.get("show_logos", True)) != old_logos:
            self.toggle_logos(bool(self.s.get("show_logos", True)))
        if bool(self.s.get("clean_names", True)) != old_clean and self.channels:
            core.tidy_names(self.channels, bool(self.s.get("clean_names", True)))
            self.refresh_groups()
            self.refresh_list()
            self.home.refresh()
            self.update_info()
        if (self.s.get("live_layout") or "gids") != old_layout:     # andere voorkeuze: volgorde + onderkant mee
            order, bottom = self.LIVE_PRESETS.get(self.s["live_layout"], self.LIVE_PRESETS["gids"])
            self.s["live_order"], self.s["live_bottom"] = list(order), bottom
        if (self.s.get("theme") or "indigo") != old_theme or float(self.s.get("ui_scale") or 1.0) != old_scale:
            QTimer.singleShot(300, self._ask_theme_restart)
        self._hdr_peak_set = None               # helderheid opnieuw toepassen (zonder de beeldketen te herbouwen)
        self.update_account_button()
        self.apply_remote()
        self.set_osd_opacity(self.s.get("osd_opacity", 1.0))
        self.apply_refresh_setting()
        if not self.player_mode:
            self.apply_live_layout()
        self.refresh_groups()
        self.logos.ua = self.s["user_agent"] or core.DEFAULT_UA
        errs = self.apply_settings()
        if errs:
            QMessageBox.warning(self, "Eigen mpv-opties", "Deze opties zijn niet geaccepteerd door mpv:\n\n" + "\n".join(errs))
        save_settings(self.s)
        if (self.s["source"], self.s["xt_server"], self.s["xt_user"], self.s["xt_pass"], self.s["xt_format"],
                self.s["playlist"], self.s["epg"], self.s.get("epg_extra", ""), self.s["user_agent"]) != old:
            self.load_playlist()

    # ------------------------------------------------------------ meerdere accounts
    def update_account_button(self):
        accs = self.s.get("accounts") or []
        a = accs[self.s.get("account", 0)] if accs else {}
        self.acc_btn.setText(f" {a.get('name', 'Account')} ▾")

    def _fill_account_menu(self):
        m = self.acc_menu
        m.clear()
        if self.acc_top.text():
            T.menu_header(m, self.acc_top.text(), "sub")
        for i, a in enumerate(self.s.get("accounts") or []):
            act = m.addAction(a.get("name", f"Account {i + 1}"), lambda i=i: self.switch_account(i))
            act.setCheckable(True)
            act.setChecked(i == self.s.get("account", 0))
        m.addSeparator()
        m.addAction("Accounts beheren / toevoegen…", self.open_settings)

    def _take_state(self):
        import copy
        return {k: copy.deepcopy(self.s.get(k, DEFAULTS[k])) for k in ACCOUNT_STATE}

    def _put_state(self, st):
        import copy
        for k in ACCOUNT_STATE:
            self.s[k] = copy.deepcopy(st.get(k, DEFAULTS[k]))

    def _may_switch_account(self):
        busy = [r for r in self.recs if r["status"] == "bezig"]
        if busy and QMessageBox.question(
                self, "Account wisselen",
                "Er loopt een opname. Wisselen van account stopt die opname.\nToch wisselen?") != QMessageBox.Yes:
            return False
        for r in busy:
            self.stop_recording(r)
        return True

    def _stop_for_switch(self):
        self.want_play = False
        try:
            self.player.command("stop")
        except Exception:
            pass
        self.video.idle = True
        self.video.update()
        self.vod, self.vod_queue = None, []
        self.exit_player()
        try:
            self.hide_osds()
        except Exception:
            pass
        self.current, self.previous = None, None
        self.channels = []
        self.epg = None
        self._chan_sig_cur = None
        self.short_epg = {}
        try:
            self.list.clear()
        except Exception:
            pass

    def switch_account(self, i):
        accs = self.s.get("accounts") or []
        cur = self.s.get("account", 0)
        if i == cur or not (0 <= i < len(accs)) or not self._may_switch_account():
            return
        accs[cur].update({k: self.s[k] for k in ACCOUNT_KEYS})
        accs[cur]["state"] = self._take_state()
        self._stop_for_switch()
        a = accs[i]
        self.s.update({k: a.get(k, DEFAULTS[k]) for k in ACCOUNT_KEYS})
        self._put_state(a.pop("state", {}))
        self.s["account"] = i
        save_settings(self.s)
        self.update_account_button()
        self.logos.ua = self.s["user_agent"] or core.DEFAULT_UA
        self.go("home")
        self.statusBar().showMessage(f"Account: {a.get('name')}", 4000)
        self.load_playlist()

    def show_keys(self):
        from extras import KeysDialog
        KeysDialog(self).exec()

    def edit_layout(self):
        """Indeling aanpassen: OSD-onderdelen met de muis verplaatsen en vergroten (in volledig beeld)."""
        if self.current is None and self.vod is None:
            QMessageBox.information(self, "Indeling aanpassen",
                                    "Start eerst een zender of film; de indeling pas je aan op het beeld zelf.")
            return
        if not self.player_mode:
            self.enter_player()
            return QTimer.singleShot(700, self.edit_layout)
        from osdedit import LayoutEditor
        if self.layout_editor is None:
            self.layout_editor = LayoutEditor(self)
        self.layout_editor.start()

    def edit_bar_buttons(self):
        from osdedit import BarButtonsDialog
        if BarButtonsDialog(self).exec() == QDialog.Accepted:
            self.ctl.apply_order()
            self.ctl.refresh()

    # ------------------------------------------------------------ beeld-in-beeld
    def open_pip(self, i):
        if self.max_connections() <= 1 and not self.s.get("pip_warned"):
            if QMessageBox.question(self, "Beeld-in-beeld",
                                    "Een tweede zender gebruikt een tweede verbinding met je provider.\n"
                                    "Je abonnement staat er maar één tegelijk toe: de provider kan dan een van "
                                    "beide zenders stoppen.\n\nToch proberen?") != QMessageBox.Yes:
                return
            self.s["pip_warned"] = True
        if getattr(self, "pip", None) is None:
            from beeldinbeeld import PipWindow
            self.pip = PipWindow(self)
        self.pip.play(i)

    def close_pip(self):
        if getattr(self, "pip", None) is not None:
            self.pip.close_pip()

    # ------------------------------------------------------------ telefoon als afstandsbediening
    def apply_remote(self, quiet=False):
        on = bool(self.s.get("remote_on")) and bool(self.s.get("remote_token"))
        try:
            import remote
        except Exception:
            return
        if not on:
            if self.remote is not None:
                self.remote.stop()
                self.remote = None
            return
        if self.remote is not None and self.remote.token == self.s["remote_token"]:
            return
        if self.remote is not None:
            self.remote.stop()
        self.remote = remote.RemoteServer(self, self.s["remote_token"])
        if not self.remote.start():
            err = self.remote.error
            self.remote = None
            self._log_note(f"afstandsbediening niet gestart: {err}")
            if not quiet:
                QMessageBox.warning(self, "Afstandsbediening", f"De afstandsbediening kon niet starten:\n{err}\n\n"
                                    f"Mogelijk gebruikt een ander programma poort {remote.PORT} al.")
        elif not quiet:
            self.osd("Afstandsbediening aan — open het adres uit Instellingen op je telefoon", 4000)
            if sys.platform == "win32" and not self.s.get("remote_fw_done"):
                # zonder regel in Windows Firewall blijft de pagina op de telefoon leeg/zwart
                if QMessageBox.question(self, "Afstandsbediening",
                                        "Windows Firewall blokkeert je telefoon waarschijnlijk nog.\n\n"
                                        "Nu toestaan? Windows vraagt daarna om bevestiging.") == QMessageBox.Yes:
                    if remote.open_firewall():
                        self.s["remote_fw_done"] = True

    # ------------------------------------------------------------ systeemvak en Windows-meldingen
    def init_tray(self):
        """Icoon in het systeemvak (naast de klok): ZoomTV kan op de achtergrond doordraaien voor geplande
        opnames, en meldingen (herinneringen, opnames) verschijnen als Windows-melding."""
        from PySide6.QtWidgets import QSystemTrayIcon
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        t = QSystemTrayIcon(QApplication.windowIcon() if not QApplication.windowIcon().isNull()
                            else self.windowIcon(), self)
        t.setToolTip(APP_NAME)
        menu = QMenu(self)
        menu.addAction("ZoomTV openen", self.show_from_tray)
        menu.addAction("Opnames en planning…", lambda: (self.show_from_tray(), self.open_recordings()))
        menu.addSeparator()
        menu.addAction("ZoomTV afsluiten", self.quit_for_real)
        t.setContextMenu(menu)
        t.activated.connect(lambda reason: reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick)
                            and self.show_from_tray())
        t.messageClicked.connect(self.show_from_tray)
        t.show()
        self.tray = t

    def notify(self, title, text, ms=8000):
        """Windows-melding (rechtsonder), alleen als ZoomTV niet vooraan staat: anders is er de melding in beeld."""
        t = getattr(self, "tray", None)
        if t is None or (self.isActiveWindow() and self.isVisible() and not self.isMinimized()):
            return
        try:
            t.showMessage(title, text, t.icon(), ms)
        except Exception:
            pass

    def show_from_tray(self):
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        self._in_tray = False
        QApplication.instance().setQuitOnLastWindowClosed(True)

    def to_tray(self):
        """Venster weg, ZoomTV draait verder voor de geplande opnames (afspelen stopt)."""
        if self.player_mode:
            self.exit_player()
        if self.want_play or self.vod is not None:
            self.stop_playback()
        for w in QApplication.topLevelWidgets():
            if w is not self and w.isVisible() and not isinstance(w, QMenu):
                w.hide()
        QApplication.instance().setQuitOnLastWindowClosed(False)   # een meldingsvenstertje sluiten ≠ afsluiten
        self.hide()
        self._in_tray = True
        save_settings(self.s)
        if getattr(self, "tray", None) is not None:
            self.tray.showMessage(APP_NAME, "ZoomTV draait op de achtergrond voor je geplande opnames. "
                                            "Klik op het icoon bij de klok om terug te gaan.", self.tray.icon(), 6000)

    def quit_for_real(self):
        self._quit_for_real = True
        self.show_from_tray()
        self.close()

    def quit_app(self):
        """Afsluitknop: eerst uit volledig scherm zodat eventuele vragen goed zichtbaar zijn."""
        self.close()

    def closeEvent(self, e):
        live = [r for r in self.recs if r["status"] == "bezig"]
        planned = [r for r in self.recs if r["status"] == "gepland"]
        if (live or planned) and not getattr(self, "_quit_for_real", False):
            msg = []
            if live:
                msg.append(f"{len(live)} opname(s) lopen nog.")
            if planned:
                msg.append(f"{len(planned)} geplande opname(s) worden alleen gemaakt als ZoomTV blijft draaien.")
            box = QMessageBox(self)
            box.setWindowTitle("Afsluiten")
            box.setIcon(QMessageBox.Question)
            box.setText("\n".join(msg))
            bg = box.addButton("Op de achtergrond doorgaan", QMessageBox.AcceptRole) \
                if getattr(self, "tray", None) is not None else None
            quit_b = box.addButton("Toch afsluiten", QMessageBox.DestructiveRole)
            box.addButton("Annuleren", QMessageBox.RejectRole)
            if bg is not None:
                box.setDefaultButton(bg)
            box.exec()
            if bg is not None and box.clickedButton() is bg:
                e.ignore()
                return self.to_tray()
            if box.clickedButton() is not quit_b:
                e.ignore()
                return
            for r in live:
                self.stop_recording(r, "gestopt")
        if getattr(self, "tray", None) is not None:
            self.tray.hide()
        if getattr(self, "remote", None) is not None:
            self.remote.stop()
        self.close_pip()
        if self.isFullScreen():
            state, geo = "fullscreen", getattr(self, "_geo_before_fs", None)
        else:
            state, geo = ("maximized" if self.isMaximized() else "normal"), self.saveGeometry()
        self.s["win_state"] = state
        if geo is not None:
            self.s["win_geometry"] = bytes(geo.toBase64()).decode("ascii")
        if self.player_mode:
            self.exit_player()
        if not self.player_mode:
            self.s[self._split_key()] = self.split.sizes()
        self.s["vsplit_" + self.live_bottom()] = self.vsplit.sizes()
        self.overlay.close()
        for w in (self.banner, self.vol_osd, self.status_osd, self.mini, self.ctl, self.topnav):
            w.close()
        try:
            if not getattr(self, "_restored", False):     # na terugzetten back-up: niet overschrijven
                save_settings(self.s)
        except OSError:
            pass
        # andere vensters (TV-gids op scherm 2, opnames, zoeken…) mee dicht, anders blijft ZoomTV half draaien
        for w in QApplication.topLevelWidgets():
            if w is not self and w.isVisible():
                w.hide()
        self.win_hdr_restore()                      # HDR van Windows terug zoals het was
        if getattr(self, "_rr_set", None):          # monitor terug naar de Windows-stand
            self._restore_hz(wait=True)
        # alle timers stil, anders praat er na het afsluiten nog iets tegen de (gestopte) speler -> crash
        for t in self.findChildren(QTimer):
            t.stop()
        p, self.player = self.player, None
        self.vod, self.want_play = None, False
        if p:
            # mpv afsluiten in een eigen thread en ondertussen Windows-berichten blijven verwerken: mpv ruimt
            # zijn beeldvenster op en wacht daarbij op óns venster. Wachtend afsluiten liep soms vast (hang.log).
            done = threading.Event()

            def stop():
                try:
                    p.terminate()
                except Exception:
                    pass
                done.set()
            threading.Thread(target=stop, daemon=True, name="mpv-stop").start()
            t_end = time.time() + 6
            while not done.is_set() and time.time() < t_end:
                QApplication.processEvents()
                done.wait(0.02)
            if not done.is_set():
                self._log_note("afsluiten: mpv reageerde niet binnen 6 s, hard afgesloten")
                try:
                    if _CRASH_FILE:
                        _CRASH_FILE.flush()
                except Exception:
                    pass
                os._exit(0)
        super().closeEvent(e)

    def restore_geometry(self):
        """Herstel positie/monitor (Qt's eigen opslag) en zorg dat het venster echt op een scherm past."""
        g = self.s.get("win_geometry")
        if g:
            try:
                self.restoreGeometry(QByteArray.fromBase64(g.encode("ascii")))
            except Exception:
                pass
        sk, vk = self._split_key(), "vsplit_" + self.live_bottom()
        if self.s.get(sk) and len(self.s[sk]) == 3:
            self.split.setSizes(self.s[sk])
        if self.s.get(vk) and len(self.s[vk]) == 3 and max(self.s[vk][0], 1) > 0:
            self.vsplit.setSizes(self.s[vk])
        if not g or not self._fits_on_screen() or self.start_mode() == "centered":
            self.center_window()

    def _fits_on_screen(self):
        fg = self.frameGeometry()
        for scr in QApplication.screens():
            # availableGeometry = zonder taakbalk; met 'automatisch verbergen' is dat het hele scherm
            if scr.availableGeometry().adjusted(-8, -8, 8, 8).contains(fg):
                return True
        return False

    def center_window(self, scale=0.8):
        scr = self.screen() or QApplication.primaryScreen()
        av = scr.availableGeometry()
        w = min(max(self.width(), 900), int(av.width() * 0.95)) if self._fits_on_screen() else int(av.width() * scale)
        h = min(max(self.height(), 600), int(av.height() * 0.95)) if self._fits_on_screen() else int(av.height() * scale)
        self.resize(w, h)
        fg = self.frameGeometry()
        fg.moveCenter(av.center())
        self.move(fg.topLeft())

    def start_mode(self):
        m = self.s.get("start_mode", "window")
        if m == "window":        # gewoon venster: wel gemaximaliseerd onthouden, nooit volledig scherm
            st = self.s.get("win_state", "normal")
            return "maximized" if st == "maximized" else "normal"
        return self.s.get("win_state", "normal") if m == "last" else m

    def show_initial(self):
        mode = self.start_mode()
        if mode == "maximized":
            self.showMaximized()
        else:
            self.show()
        if mode == "fullscreen":
            QTimer.singleShot(300, lambda: self.isFullScreen() or self.toggle_window_fs())
        self.go("home")


def _scrub(text):
    """Wachtwoorden en gebruikersnamen uit tekst halen voordat iemand het deelt."""
    try:
        s = load_settings()
        # Alle accounts (niet alleen het actieve) en de OpenSubtitles-gegevens: in de logboeken kunnen
        # ook adressen van een eerder gebruikt account staan.
        secrets = [s.get(k) for k in ("xt_pass", "xt_user", "os_pass", "os_user", "os_key")]
        for a in s.get("accounts") or []:
            if isinstance(a, dict):
                secrets += [a.get("xt_pass"), a.get("xt_user")]
        for secret in sorted({x for x in secrets if isinstance(x, str) and len(x) >= 3}, key=len, reverse=True):
            text = text.replace(secret, "***")
    except Exception:
        pass
    import re as _re
    text = _re.sub(r"(password|username)=[^&\s]+", r"\1=***", text)
    return text


def log_error(kind, exc_type, exc, tb):
    import traceback
    msg = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  ZoomTV {APP_VERSION}  ({kind}) =====\n")
            f.write(_scrub(msg))
        # logboek klein houden
        if os.path.getsize(ERROR_LOG) > 512 * 1024:
            with open(ERROR_LOG, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-256 * 1024:]
            with open(ERROR_LOG, "w", encoding="utf-8") as f:
                f.write(tail)
    except Exception:
        pass
    sys.__stderr__ and sys.__stderr__.write(msg)
    app = QApplication.instance()
    w = getattr(app, "main_window", None) if app else None
    if w is not None:
        try:
            w.statusBar().showMessage("Er is een fout opgetreden — details staan in het foutenlogboek (☰ → Hulp).", 10000)
            w.osd("⚠ Er is een fout opgetreden. Zie ☰ → Hulp → Foutenlogboek openen.", 4000)
        except Exception:
            pass


class CachedPlayer:
    """Dunne laag om mpv heen. Vaak opgevraagde waarden (tijd, pauze, buffer, ...) laat mpv zelf doorgeven
    zodra ze veranderen; ZoomTV leest ze dan uit een lokaal geheugen in plaats van mpv te moeten 'vragen'.
    Een vraag aan mpv wacht namelijk tot mpv klaar is met wat hij doet - en als een film bijv. aan het openen
    of springen is, liep ZoomTV dan seconden lang vast (zie hang.log)."""
    OBSERVED = ("time-pos", "duration", "pause", "idle-active", "paused-for-cache", "seeking", "core-idle",
                "demuxer-cache-duration", "demuxer-cache-state", "video-params", "audio-params",
                "audio-out-params", "track-list", "vid", "aid", "sid", "hwdec-current", "video-target-params",
                "seekable", "volume", "mute", "speed", "container-fps", "estimated-vf-fps", "display-fps",
                "current-vo", "current-ao", "audio-codec-name", "vf", "eof-reached", "video-out-params", "frame-drop-count",
                "chapter-list", "video-dec-params", "video-format", "video-codec", "video-codec-name", "video-bitrate",
                "audio-device", "audio-device-list", "glsl-shaders", "audio-spdif", "decoder-frame-drop-count", "vo-delayed-frame-count",
                "interpolation", "cscale", "deband", "video-sync", "d3d11-flip", "mpv-version", "gpu-api",
                "video-zoom", "video-pan-x", "video-pan-y", "audio-delay")
    # Deze worden 'zonder wachten' gezet. Al het andere ook, behalve wat hieronder staat: bij een
    # wachtende (synchrone) opdracht kon ZoomTV vastlopen als mpv zelf op het venster wachtte (hang.log).
    SYNC_SET = ("d3d11-sync-interval", "deinterlace")

    def __init__(self, real):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_cache", {})
        object.__setattr__(self, "_pending", {})
        object.__setattr__(self, "_held", False)
        for name in self.OBSERVED:
            try:
                real.observe_property(name, self._update)
            except Exception:
                pass

    @staticmethod
    def _same(a, b):
        try:
            if isinstance(a, bool) or isinstance(b, bool):
                return bool(a) == bool(b)
            return abs(float(a) - float(b)) < 0.01
        except (TypeError, ValueError):
            return a == b

    def _update(self, name, value):
        # Net zelf gezet (volume schuiven, dempen)? Dan nog onderweg zijnde oudere meldingen van mpv
        # negeren, anders springt de schuif/het pictogram heel even terug ('schokkerig').
        pend = self._pending.get(name)
        if pend is not None:
            want, t = pend
            if self._same(value, want):
                self._pending.pop(name, None)
            elif time.time() - t < 0.8:
                return
            else:
                self._pending.pop(name, None)
        self._cache[name] = value

    def cached(self, name):
        """(True, waarde) als we hem al weten, anders (False, None)."""
        c = self._cache
        if name in c:
            return True, c[name]
        return False, None

    def __bool__(self):
        return True

    def hold(self, on):
        """Zolang mpv de beeldketen ombouwt: niets rechtstreeks aan mpv vragen (dat wacht tot hij klaar is, en
        mpv kan op zijn beurt op ons venster wachten). Bekende waarden komen gewoon uit het geheugen."""
        object.__setattr__(self, "_held", bool(on))

    def _get_property(self, name, *a):
        if self._held:
            raise RuntimeError("mpv is even bezig")
        return self._real._get_property(name, *a)

    def command(self, *args):
        """Ook opdrachten (springen, stoppen, filters) zonder te wachten."""
        self._real.command_async(*args)

    def play(self, url):
        """Starten zonder te wachten (een wachtend 'loadfile' kon ZoomTV laten vastlopen)."""
        self._cache["time-pos"] = None
        self._real.command_async("loadfile", url, "replace")

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)

    def __getitem__(self, name):
        if name in self._cache:
            return self._cache[name]
        if self._held:
            raise RuntimeError("mpv is even bezig")
        return self._real[name]

    def __setitem__(self, name, value):
        if name in self.SYNC_SET and not self._held:
            self._real[name] = value
            return
        if isinstance(value, bool):
            v = "yes" if value else "no"
        elif isinstance(value, (list, tuple)):
            v = ",".join(str(x) for x in value)
        else:
            v = str(value)
        self._real.command_async("set", name, v)
        if name in self.OBSERVED:
            self._cache[name] = value         # meteen bijwerken; mpv bevestigt het zo dadelijk zelf
            self._pending[name] = (value, time.time())


class HangWatch:
    """Merkt het als het venster vastloopt (> 6 s geen reactie) en schrijft dan van alle threads op waar ze
    stonden naar hang.log. Daarmee is achteraf te zien wát ZoomTV liet hangen."""

    def __init__(self, app):
        self.beat = time.time()
        self.reported = False
        self.stopped = False
        # Tijdens het afsluiten tikt de klok niet meer; dat is geen vastloper (hang.log 22-12-2026: 2x 'hing' met
        # de hoofdthread al buiten Python, vlak na snel opnieuw starten = traag afsluiten van de vorige ZoomTV).
        app.aboutToQuit.connect(self._stop)
        self.timer = QTimer()
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        threading.Thread(target=self._watch, daemon=True, name="hangwacht").start()

    def _tick(self):
        self.beat = time.time()
        self.reported = False

    def _stop(self):
        self.stopped = True

    def _watch(self):
        import faulthandler
        while not self.stopped:
            time.sleep(1.0)
            if time.time() - self.beat > 6 and not self.reported and not self.stopped:
                self.reported = True
                try:
                    os.makedirs(SETTINGS_DIR, exist_ok=True)
                    with open(os.path.join(SETTINGS_DIR, "hang.log"), "a", encoding="utf-8") as f:
                        f.write(f"\n===== ZoomTV {APP_VERSION} hing op {dt.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
                        f.flush()
                        faulthandler.dump_traceback(file=f, all_threads=True)
                except Exception:
                    pass


def crash_tail(path, n, since=None):
    """Laatste regels van crash.log zonder de onschuldige Lua-meldingen (0xe24c4a02) en hun threadlijsten."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return "(geen)\n"
    if since:      # alleen sessies vanaf deze datum
        start = 0
        for i, line in enumerate(lines):
            d = re.search(r"===== ZoomTV \S+ gestart (\d{4}-\d{2}-\d{2})", line)
            if d and d.group(1) >= since:
                start = i
                break
        else:
            start = len(lines)
        lines = lines[start:]
    out, skip, noise = [], False, 0
    for line in lines:
        if "Windows fatal exception" in line:
            line = line[line.index("Windows fatal exception"):]
            skip = "0xe24c4a02" in line
            noise += skip
            if skip:
                continue
        elif line.startswith("=====") or (line.strip() == "" and not skip):
            skip = False
        if not skip:
            out.append(line)
    text = "".join(out[-n:]) or "(geen echte crashes)\n"
    if noise:
        text += f"({noise}× onschuldige Lua-melding 0xe24c4a02 weggelaten)\n"
    return text


def install_error_handlers():
    sys.excepthook = lambda t, e, tb: log_error("programma", t, e, tb)
    threading.excepthook = lambda a: log_error(f"thread {a.thread.name if a.thread else ''}",
                                               a.exc_type, a.exc_value, a.exc_traceback)
    try:   # harde crashes (bijv. in een DLL) ook vastleggen
        import faulthandler
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        global _CRASH_FILE
        path = os.path.join(SETTINGS_DIR, "crash.log")
        try:   # niet eindeloos laten groeien
            if os.path.getsize(path) > 512 * 1024:
                os.replace(path, path + ".oud")
        except OSError:
            pass
        _CRASH_FILE = open(path, "a", encoding="utf-8")
        _CRASH_FILE.write(f"\n===== ZoomTV {APP_VERSION} gestart {dt.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        _CRASH_FILE.flush()
        # all_threads=False: alleen de thread die crasht uitschrijven. Alle threads 'live' doorlopen
        # terwijl ze nog draaien is in Python niet veilig en kon zelf een access violation geven.
        faulthandler.enable(_CRASH_FILE, all_threads=False)
    except Exception:
        pass


class TitleBarColor(QObject):
    """Windows-titelbalk (minimaliseren / maximaliseren / sluiten) in de kleur van ZoomTV in plaats van
    wit/grijs. Werkt op Windows 11; Windows 10 krijgt alleen de donkere stand. Voor elk venster dat opent."""

    def __init__(self, app):
        super().__init__(app)
        self.done = set()
        if sys.platform == "win32":
            app.installEventFilter(self)

    @staticmethod
    def _colorref(hexcol):
        c = QColor(hexcol)
        return c.red() | (c.green() << 8) | (c.blue() << 16)      # COLORREF = 0x00BBGGRR

    def apply(self, w):
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = wintypes.HWND(int(w.winId()))
            dwm = ctypes.windll.dwmapi

            def put(attr, value):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, ctypes.c_uint(attr), ctypes.byref(v), ctypes.sizeof(v))
            put(20, 1)                                   # donkere stand (lichte knoppen/tekst)
            put(35, self._colorref(T.BG))                # titelbalk = achtergrondkleur van het thema (balk onderin)
            put(36, self._colorref(T.TEXT))              # titeltekst
            put(34, self._colorref(T.BG))                # rand
        except Exception:
            pass

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            flags = obj.windowFlags()
            if not (flags & Qt.FramelessWindowHint) and obj.windowType() in (Qt.Window, Qt.Dialog):
                key = int(obj.winId())
                if key not in self.done:
                    self.done.add(key)
                    self.apply(obj)
        return False


def main():
    install_error_handlers()
    # (7.0 zette hier sys.setswitchinterval(0.002); dat gaf tijdens het kijken meer haperingen: weer standaard)
    # Grootte van de bediening (Instellingen > Uiterlijk): alles in ZoomTV groter, handig op een groot/breed
    # scherm. Moet vóór het maken van de QApplication gezet worden.
    try:
        _sc = float(load_settings().get("ui_scale") or 1.0)
        # Een QT_SCALE_FACTOR die we zelf (in een vorige ZoomTV, bij 'opnieuw starten') hebben gezet telt niet:
        # anders erft de herstart de oude grootte en is de nieuwe pas na nog een keer opstarten zichtbaar.
        if os.environ.get("ZOOMTV_OWN_SCALE"):
            os.environ.pop("QT_SCALE_FACTOR", None)
        if 0.8 <= _sc <= 2.0 and abs(_sc - 1.0) > 0.01 and not os.environ.get("QT_SCALE_FACTOR"):
            os.environ["QT_SCALE_FACTOR"] = f"{_sc:g}"
            os.environ["ZOOMTV_OWN_SCALE"] = "1"
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    # Nederlandse standaardknoppen (Ja/Nee/Annuleren/OK/Sluiten) in alle vensters en meldingen van Qt;
    # zonder vertaling toonde Qt die in het Engels ('Yes', 'No', 'Cancel').
    try:
        from PySide6.QtCore import QTranslator, QLibraryInfo, QLocale
        QLocale.setDefault(QLocale(QLocale.Dutch, QLocale.Netherlands))
        app._qt_nl = QTranslator(app)
        for _d in (os.path.join(RES_DIR, "translations"), QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            if app._qt_nl.load("qtbase_nl", _d):
                app.installTranslator(app._qt_nl)
                break
    except Exception:
        pass
    from PySide6.QtGui import QIcon as _QIcon
    for _p in (os.path.join(RES_DIR, "zoomtv.ico"), os.path.join(APP_DIR, "zoomtv.ico")):
        if os.path.exists(_p):
            app.setWindowIcon(_QIcon(_p))
            break
    app.setStyle("Fusion")
    app.setStyleSheet(T.STYLESHEET)
    app._titlebar = TitleBarColor(app)
    import locale
    locale.setlocale(locale.LC_NUMERIC, "C")  # vereist door libmpv
    try:
        import mpv
    except (OSError, ImportError) as e:
        QMessageBox.critical(None, APP_NAME,
                             "libmpv-2.dll is niet gevonden.\n\nDraai eerst install.bat, of zet libmpv-2.dll "
                             f"in deze map:\n{APP_DIR}\n\nDetails: {e}")
        return 1
    w = MainWindow(mpv)
    app.main_window = w
    w.restore_geometry()
    w.show_initial()
    QTimer.singleShot(0, w.init_player)
    app._hangwatch = HangWatch(app)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
