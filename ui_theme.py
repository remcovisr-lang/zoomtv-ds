"""ZoomTV - thema in de stijl van MYTVOnline 3: diep indigo/blauw verloop, witte 'pil' als selectie,
oranje naam bij de gekozen zender, dunne witte voortgangsbalken, ronde pictogramknoppen."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap, QPainter, QFont

# ------------------------------------------------------------------ kleurthema's
# Elk thema: basiskleuren + het achtergrondverloop + de donkere tint van de balken/menu's (OSD).
THEMES = {
    "indigo": dict(label="Indigo (MYTVOnline 3)",
                   BG="#101a45", PANEL="#141f52", PANEL2="#1b2964", HOVER="#26377a", ACCENT="#f5a43a",
                   ACCENT2="#3a4dbb", TEXT="#f2f4ff", MUTED="#9aa3c9", LINE="#2b3a7c", SEL_TEXT="#1b2350",
                   SUBTLE="#c9d0f0", SEL_SUB="#55608f", NAME_SEL="#e8892b",
                   GRAD=("#0a2a46", "#121d50", "#1a1f5e", "#261a5c"), OSD=(8, 10, 32),
                   MENU=((26, 34, 86), (14, 18, 52), (7, 9, 30)), ROW_ALT="#0b1824", PROG_NOW="#1b3a58"),
    "nacht": dict(label="Nacht (zwart, ideaal voor OLED)",
                  BG="#0b0c10", PANEL="#121318", PANEL2="#1b1d24", HOVER="#262932", ACCENT="#4da3ff",
                  ACCENT2="#2d5fa8", TEXT="#f1f3f7", MUTED="#8f96a6", LINE="#2a2d36", SEL_TEXT="#101218",
                  SUBTLE="#c4c9d4", SEL_SUB="#5a6170", NAME_SEL="#2f7fe0",
                  GRAD=("#050608", "#0d0f14", "#12141b", "#0a0b0f"), OSD=(4, 5, 8),
                  MENU=((30, 32, 40), (16, 17, 22), (6, 7, 10)), ROW_ALT="#101116", PROG_NOW="#1d2a3d"),
    "petrol": dict(label="Petrol (blauwgroen)",
                   BG="#08262c", PANEL="#0c2f36", PANEL2="#123c45", HOVER="#1b4d57", ACCENT="#ffb547",
                   ACCENT2="#1f8a8f", TEXT="#eefafa", MUTED="#8fb3b6", LINE="#1f5158", SEL_TEXT="#0b3138",
                   SUBTLE="#bfe0e0", SEL_SUB="#4f777b", NAME_SEL="#e8892b",
                   GRAD=("#04303a", "#073a44", "#0b3a4a", "#12304f"), OSD=(3, 22, 27),
                   MENU=((14, 64, 74), (7, 40, 47), (3, 20, 25)), ROW_ALT="#06232a", PROG_NOW="#0f4a52"),
    "bordeaux": dict(label="Bordeaux (wijnrood en goud)",
                     BG="#2a0d18", PANEL="#33111e", PANEL2="#421727", HOVER="#561e33", ACCENT="#f0c05a",
                     ACCENT2="#8e2a4a", TEXT="#fff3f5", MUTED="#c39aa6", LINE="#5a2238", SEL_TEXT="#3a0f1e",
                     SUBTLE="#ecc9d2", SEL_SUB="#7c4a58", NAME_SEL="#c9902a",
                     GRAD=("#3a0b1a", "#2f0d22", "#33102e", "#2a0f2a"), OSD=(24, 6, 14),
                     MENU=((84, 26, 48), (50, 14, 30), (24, 6, 14)), ROW_ALT="#250b15", PROG_NOW="#4f1a30"),
    "bos": dict(label="Bos (donkergroen)",
                BG="#0c2216", PANEL="#10291c", PANEL2="#173626", HOVER="#204633", ACCENT="#c8e65a",
                ACCENT2="#2f7a4f", TEXT="#f1fbf4", MUTED="#97b9a3", LINE="#24503a", SEL_TEXT="#0f2b1c",
                SUBTLE="#c8e3d1", SEL_SUB="#557563", NAME_SEL="#7aa324",
                GRAD=("#0a2a1a", "#0e2a1e", "#123224", "#0f2a26"), OSD=(4, 18, 10),
                MENU=((26, 70, 46), (14, 42, 27), (5, 18, 11)), ROW_ALT="#0a1e13", PROG_NOW="#1c4a32"),
    "grafiet": dict(label="Grafiet (grijs, rustig)",
                    BG="#1b1d22", PANEL="#212329", PANEL2="#2b2e36", HOVER="#363a44", ACCENT="#ff9f43",
                    ACCENT2="#5b6478", TEXT="#f4f5f7", MUTED="#a3a8b3", LINE="#3a3e48", SEL_TEXT="#1d2026",
                    SUBTLE="#d0d3da", SEL_SUB="#626875", NAME_SEL="#e8892b",
                    GRAD=("#22252b", "#1d1f24", "#25272e", "#1c1e23"), OSD=(14, 15, 18),
                    MENU=((52, 55, 64), (32, 34, 40), (16, 17, 20)), ROW_ALT="#1a1c20", PROG_NOW="#353a46"),
}
THEME = "indigo"
RED = "#ff4d5a"
SEL_BG = "#ffffff"      # selectie = witte pil (in elk thema)


def _rgba(rgb, a):
    return f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{a})"


def apply_theme(key):
    """Zet alle kleuren van dit module op het gekozen thema (vóór de rest van ZoomTV ze gebruikt)."""
    global THEME, BG, PANEL, PANEL2, HOVER, ACCENT, ACCENT2, TEXT, MUTED, LINE, SEL_TEXT, SUBTLE, SEL_SUB
    global NAME_SEL, GRADIENT, OSD, OSD_SOLID, MENU_BG, ROW_ALT, PROG_NOW, STYLESHEET
    t = THEMES.get(key) or THEMES["indigo"]
    THEME = key if key in THEMES else "indigo"
    BG, PANEL, PANEL2, HOVER = t["BG"], t["PANEL"], t["PANEL2"], t["HOVER"]
    ACCENT, ACCENT2, TEXT, MUTED, LINE = t["ACCENT"], t["ACCENT2"], t["TEXT"], t["MUTED"], t["LINE"]
    SEL_TEXT, SUBTLE, SEL_SUB, NAME_SEL = t["SEL_TEXT"], t["SUBTLE"], t["SEL_SUB"], t["NAME_SEL"]
    ROW_ALT, PROG_NOW = t["ROW_ALT"], t["PROG_NOW"]
    g = t["GRAD"]
    GRADIENT = (f"qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {g[0]}, stop:0.35 {g[1]}, "
                f"stop:0.75 {g[2]}, stop:1 {g[3]})")
    OSD = t["OSD"]
    OSD_SOLID = "rgb(%d,%d,%d)" % tuple(min(255, c + 4) for c in OSD)
    # alle menu's in dezelfde stijl als de zenderlijst/mini-gids in volledig beeld:
    # donker, half doorzichtig, dun randje
    MENU_BG = "rgba(%d,%d,%d,228)" % tuple(OSD)
    STYLESHEET = _build_stylesheet() + _spin_css()


def _saved_theme():
    """Thema uit de instellingen lezen (zonder de rest van de instellingen te laden)."""
    try:
        import json
        from config import SETTINGS_FILE
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f).get("theme") or "indigo"
    except Exception:
        return "indigo"


def _build_stylesheet():
    return f"""
QWidget {{ background:transparent; color:{TEXT}; font-family:'Segoe UI', 'Roboto', 'Noto Sans', sans-serif; font-size:10.5pt; }}
QMainWindow, QDialog, #Central {{ background:{GRADIENT}; }}
QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; }}
QLabel {{ background:transparent; }}
QToolTip {{ background:{PANEL2}; color:{TEXT}; border:1px solid {LINE}; padding:6px; }}

QListWidget, QListView, QTableWidget, QTreeView {{
    background:rgba(255,255,255,6); border:none; border-radius:12px; outline:0; padding:4px; }}
QListWidget::item {{ padding:7px 10px; border-radius:8px; }}
QListWidget::item:hover {{ background:rgba(255,255,255,22); }}
QListWidget::item:selected {{ background:{SEL_BG}; color:{SEL_TEXT}; }}
QHeaderView::section {{ background:rgba(255,255,255,10); color:{MUTED}; border:none; padding:6px; }}
QTableWidget {{ gridline-color:{LINE}; }}
QTableWidget::item:selected {{ background:{SEL_BG}; color:{SEL_TEXT}; }}

QLineEdit, QComboBox, QSpinBox, QDateTimeEdit, QPlainTextEdit {{
    background:rgba(255,255,255,14); border:1px solid rgba(255,255,255,30); border-radius:10px; padding:6px 12px;
    selection-background-color:{ACCENT2}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border:1px solid white; }}
QComboBox QAbstractItemView {{ background:{OSD_SOLID}; border:1px solid {LINE}; padding:4px; outline:0;
    selection-background-color:{SEL_BG}; selection-color:{SEL_TEXT}; }}

QPushButton, QToolButton {{
    background:rgba(255,255,255,16); border:1px solid transparent; border-radius:17px; padding:7px 18px; color:{TEXT}; }}
QPushButton:hover, QToolButton:hover {{ background:rgba(255,255,255,40); }}
QPushButton:pressed, QPushButton:checked {{ background:{SEL_BG}; color:{SEL_TEXT}; }}
QPushButton#primary {{ background:{SEL_BG}; color:{SEL_TEXT}; font-weight:bold; padding:9px 26px; }}
QPushButton#primary:hover {{ background:#e8ebff; }}

QTabWidget::pane {{ border:none; }}
QTabBar::tab {{ background:transparent; color:{MUTED}; padding:8px 16px; margin:2px; border-radius:16px; }}
QTabBar::tab:hover {{ color:white; background:rgba(255,255,255,20); }}
QTabBar::tab:selected {{ background:{SEL_BG}; color:{SEL_TEXT}; }}

QScrollBar:vertical {{ background:transparent; width:8px; margin:2px; }}
QScrollBar::handle:vertical {{ background:rgba(255,255,255,50); border-radius:4px; min-height:30px; }}
QScrollBar::handle:vertical:hover {{ background:rgba(255,255,255,110); }}
QScrollBar:horizontal {{ background:transparent; height:8px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:rgba(255,255,255,50); border-radius:4px; min-width:30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}

/* menu's: zelfde zachte, doorzichtige stijl als de bedieningsbalk (verloop, ronde hoeken, witte pil) */
QMenu {{ background:{MENU_BG}; icon-size:18px; font-size:10.5pt;
         border:1px solid {LINE}; padding:8px 6px; border-radius:16px; color:{TEXT};
         menu-scrollable:1; }}
QMenu::icon {{ padding-left:10px; }}
QMenu::item {{ padding:6px 28px 6px 12px; border-radius:9px; margin:1px 2px; background:transparent; }}
QMenu::item:selected {{ background:{SEL_BG}; color:{SEL_TEXT}; }}
QMenu::item:disabled {{ color:rgba(242,244,255,95); }}
QMenu::separator {{ height:1px; background:rgba(255,255,255,26); margin:6px 14px; }}
QMenu::indicator {{ width:14px; height:14px; margin-left:6px; border-radius:7px; }}
QMenu::indicator:checked {{ background:{ACCENT}; border:2px solid rgba(255,255,255,200); }}
QMenu::right-arrow {{ width:10px; height:10px; margin-right:8px; }}
QLabel#MenuHead {{ color:{MUTED}; font-size:9pt; font-weight:bold; letter-spacing:1px;
                   padding:9px 16px 3px 16px; background:transparent; }}
QLabel#MenuTitle {{ color:white; font-size:11.5pt; font-weight:bold; padding:6px 16px 0 16px; background:transparent; }}
QLabel#MenuSub {{ color:{ACCENT}; font-size:9.5pt; padding:0 16px 6px 16px; background:transparent; }}
QMenuBar {{ background:transparent; }}
QStatusBar {{ background:transparent; color:{MUTED}; }}
QProgressBar {{ background:rgba(255,255,255,40); border:none; border-radius:2px; max-height:4px; }}
QProgressBar::chunk {{ background:white; border-radius:2px; }}
QSlider::groove:horizontal {{ height:4px; background:rgba(255,255,255,50); border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:white; border-radius:2px; }}
QSlider::handle:horizontal {{ background:white; width:14px; height:14px; margin:-5px 0; border-radius:7px; }}
QCheckBox {{ spacing:10px; }}
QCheckBox::indicator {{ width:18px; height:18px; border:2px solid rgba(255,255,255,150); border-radius:5px;
    background:transparent; }}
QCheckBox::indicator:hover {{ border-color:white; }}
QCheckBox::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}
QRadioButton::indicator {{ width:16px; height:16px; border:2px solid rgba(255,255,255,150); border-radius:9px; }}
QRadioButton::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}

/* zijbalk-menu (zoals het MYTV-hoofdmenu) */
#SideBar {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 rgba(0,0,0,140), stop:1 rgba(0,0,0,60)); }}
#SideBar QPushButton {{ background:transparent; border:none; border-radius:10px; color:{TEXT};
    text-align:left; font-size:11.5pt; padding:9px 14px; margin:1px 10px; }}
#SideBar QPushButton:hover {{ background:rgba(255,255,255,28); }}
#SideBar QPushButton:checked {{ background:{SEL_BG}; color:{SEL_TEXT}; }}
#SideBar QPushButton#SideQuit:hover {{ background:{RED}; color:white; }}
#Logo {{ color:white; font-size:15pt; font-weight:bold; border:2px solid white; border-radius:9px;
    padding:2px 10px; margin:18px 18px 22px 18px; }}

/* kopregel rechts */
#TopBar {{ background:transparent; }}
#TopBar QToolButton {{ background:transparent; border:none; }}
#Brand {{ font-size:17pt; font-weight:bold; color:white; padding:0 18px 0 16px; }}
#PageTitle {{ font-size:16pt; color:white; padding:0 0 0 20px; }}
#Clock {{ font-size:14pt; color:white; padding:0 6px; }}
#Muted {{ color:{MUTED}; }}
#ColTitle {{ color:{MUTED}; font-size:9.5pt; font-weight:bold; letter-spacing:1px; padding:6px 4px 2px 4px; }}
#GroupHead {{ font-size:11.5pt; color:white; }}
#GroupHead QPushButton {{ background:transparent; border:none; padding:4px 8px; font-size:13pt; }}
#GroupHead QPushButton:hover {{ background:rgba(255,255,255,30); }}
#GroupName {{ background:transparent; border:none; text-align:left; font-size:12pt; color:white; padding:6px 8px; }}

/* startscherm: glas-tegels */
#Tile {{ border-radius:14px; border:1px solid rgba(255,255,255,30); background:rgba(255,255,255,12); }}
#Tile:hover {{ border:2px solid white; background:rgba(255,255,255,26); }}
#TileTitle {{ font-size:14pt; font-weight:bold; color:white; }}
#TileSub {{ color:{MUTED}; font-size:9.5pt; }}
#TileIcon {{ font-size:40pt; color:white; }}

/* informatie onder de preview (rechterpaneel zoals bij MYTV) */
#InfoPanel {{ background:rgba(0,0,0,40); border-radius:12px; }}
#InfoChannel {{ font-size:17pt; color:white; }}
#InfoNow {{ font-size:12.5pt; color:white; }}
#InfoTime {{ color:white; font-weight:bold; }}
#InfoDesc {{ color:{SUBTLE}; }}
#Detail {{ background:rgba(0,0,0,40); border-radius:12px; }}
#DetailTitle {{ font-size:18pt; font-weight:bold; color:white; }}
#DetailMeta {{ color:{ACCENT}; }}
QSplitter::handle {{ background:transparent; }}
QSplitter::handle:hover {{ background:rgba(255,255,255,80); }}
QSplitter::handle:pressed {{ background:white; }}

/* instellingen: linker lijst met witte pil */
#SetNav {{ background:rgba(0,0,0,70); border-radius:0; padding:10px 6px; }}
#SetNav::item {{ padding:10px 14px; margin:2px 6px; border-radius:10px; }}
#SetNav::item:selected {{ background:{SEL_BG}; color:{SEL_TEXT}; }}
#SetHead {{ color:{ACCENT}; font-size:9pt; font-weight:bold; letter-spacing:1px; padding:16px 0 4px 0;
            border-bottom:1px solid {LINE}; }}
"""


def _arrow_png(up, path, w=12, h=8, rgba=(255, 255, 255, 230)):
    """Klein driehoekje als PNG (zonder Qt), voor de pijltjes van invoervakjes met getallen."""
    import struct
    import zlib
    rows = []
    for y in range(h):
        yy = (h - 1 - y) if up else y
        half = (w / 2.0) * (1 - yy / float(h))
        row = b"\x00"
        for x in range(w):
            inside = abs((x + 0.5) - w / 2.0) <= half
            row += bytes(rgba if inside else (0, 0, 0, 0))
        rows.append(row)
    raw = b"".join(rows)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def _check_png(path, n=28, rgba=(255, 255, 255)):
    """Vinkje als PNG (zonder Qt), voor aangevinkte selectievakjes: alleen een gekleurd vlak was niet
    duidelijk genoeg als 'aan'. Getekend op dubbele grootte met zachte randen (anti-aliasing)."""
    import struct
    import zlib
    pts = [(0.22, 0.52), (0.42, 0.72), (0.80, 0.30)]      # vinkje, relatief t.o.v. het vakje
    width = 0.095 * n

    def dist(px, py, a, b):
        ax, ay, bx, by = a[0] * n, a[1] * n, b[0] * n, b[1] * n
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / float(dx * dx + dy * dy)))
        return ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5
    rows = []
    for y in range(n):
        row = b"\x00"
        for x in range(n):
            d = min(dist(x + 0.5, y + 0.5, pts[0], pts[1]), dist(x + 0.5, y + 0.5, pts[1], pts[2]))
            alpha = max(0.0, min(1.0, width - d + 0.5))
            row += bytes(rgba) + bytes([int(alpha * 255)])
        rows.append(row)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def _spin_css():
    import os
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "zoomtv_ui")
    try:
        os.makedirs(d, exist_ok=True)
        up, dn = os.path.join(d, "up.png"), os.path.join(d, "down.png")
        _arrow_png(True, up)
        _arrow_png(False, dn)
        chk = os.path.join(d, "check.png")
        _check_png(chk)
    except OSError:
        return ""
    up, dn, chk = up.replace("\\", "/"), dn.replace("\\", "/"), chk.replace("\\", "/")
    return f"""
QSpinBox, QDoubleSpinBox {{ padding-right:30px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin:border; width:26px; background:rgba(255,255,255,26); border:none; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position:top right; border-top-right-radius:10px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position:bottom right; border-bottom-right-radius:10px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {{ background:rgba(255,255,255,70); }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url({up}); width:12px; height:8px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image:url({dn}); width:12px; height:8px; }}
QCheckBox::indicator:checked {{ image:url({chk}); }}
"""


_LIGHT_LOGO = {}


def logo_is_light(pm):
    """True als een logo vooral wit/licht is (bv. Ziggo Sport, Eurosport): op een wit tegeltje is dat
    onzichtbaar, dus dan krijgt het een donker tegeltje. Uitkomst wordt per afbeelding onthouden."""
    if pm is None or pm.isNull():
        return False
    key = pm.cacheKey()
    if key in _LIGHT_LOGO:
        return _LIGHT_LOGO[key]
    light = False
    try:
        img = pm.toImage().scaled(32, 18)
        tot = lum = 0.0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                a = c.alphaF()
                if a < 0.15:
                    continue
                tot += a
                lum += a * (0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF())
        light = tot > 20 and lum / tot > 0.80
    except Exception:
        light = False
    if len(_LIGHT_LOGO) > 4000:
        _LIGHT_LOGO.clear()
    _LIGHT_LOGO[key] = light
    return light


apply_theme(_saved_theme())


_ICON_FONT = None
# Windows heeft lijn-pictogrammen in 'Segoe Fluent Icons' / 'Segoe MDL2 Assets' (zoals de MYTV-iconen)
_MDL2 = {"home": "\ue80f", "tv": "\ue7f4", "film": "\ue8b2", "series": "\ue8a9", "rec": "\ue7c8",
         "guide": "\ue787", "search": "\ue721", "settings": "\ue713", "quit": "\ue7e8"}
_FALLBACK = {"home": "⌂", "tv": "▭", "film": "🎬", "series": "🎞", "rec": "◉", "guide": "☷", "search": "⌕",
             "settings": "⚙", "quit": "⏻"}


def _icon_font():
    global _ICON_FONT
    if _ICON_FONT is None:
        from PySide6.QtGui import QFontDatabase
        fams = set(QFontDatabase.families())
        _ICON_FONT = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), "")
    return _ICON_FONT


_UI_TO_ICONS = {"home": "home", "tv": "tv", "film": "film", "series": "series", "rec": "recs", "guide": "guide",
                "search": "search", "settings": "set", "quit": "quit", "folder": "folder"}


def ui_qicon(name, size=22, color="white"):
    """Lijn-pictogram als QIcon: licht normaal, donker als de knop gekozen is (witte pil).
    Sinds 7.0 uit icons.py (zelfde stijl als de bedieningsbalk), met het oude lettertype als reserve."""
    if name in _UI_TO_ICONS:
        import icons
        nm = _UI_TO_ICONS[name]
        icon = QIcon()
        light = TEXT if color == "white" else color
        for col, state in ((light, QIcon.Off), (SEL_TEXT, QIcon.On)):
            pm = icons.pixmap(nm, col, size)
            for mode in (QIcon.Normal, QIcon.Active, QIcon.Selected):
                icon.addPixmap(pm, mode, state)
        return icon
    fam = _icon_font()
    glyph = _MDL2[name] if fam else _FALLBACK.get(name, "•")
    icon = QIcon()
    for color, state in ((QColor(color), QIcon.Off), (QColor(SEL_TEXT), QIcon.On)):
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            f = QFont(fam) if fam else QFont()
            f.setPixelSize(int(size * 1.5))
            p.setFont(f)
            p.setPen(color)
            p.drawText(pm.rect(), Qt.AlignCenter, glyph)
        finally:
            p.end()
        pm.setDevicePixelRatio(2.0)
        icon.addPixmap(pm, QIcon.Normal, state)
        icon.addPixmap(pm, QIcon.Active, state)
    return icon



def micon(name, size=18):
    """Lijn-pictogram voor een menuregel (licht; donker zodra de regel gekozen is)."""
    import icons
    return icons.menu_icon(name, TEXT, SEL_TEXT, size)


def qc(hexstr):
    return QColor(hexstr)



def fit_to_screen(w, width, height):
    """Venster nooit groter dan het (beschikbare) scherm: hoogte max. 85%, breedte max. 95%."""
    try:
        par = w.parentWidget()
        scr = (par.screen() if par is not None else w.screen()).availableGeometry()
        w.resize(min(width, int(scr.width() * 0.95)), min(height, int(scr.height() * 0.85)))
    except Exception:
        w.resize(width, height)


def menu_header(menu, text, kind="head"):
    """Kopje in een menu (geen klikbare regel): kind = head (klein, grijs), title (groot) of sub (oranje)."""
    from PySide6.QtWidgets import QLabel, QWidgetAction
    lab = QLabel(text.upper() if kind == "head" else text)
    lab.setObjectName({"head": "MenuHead", "title": "MenuTitle", "sub": "MenuSub"}[kind])
    act = QWidgetAction(menu)
    act.setDefaultWidget(lab)
    act.setEnabled(False)
    menu.addAction(act)
    return act


def theme_swatch(key, w=46, h=22):
    """Klein voorbeeldje van een thema (verloop + accentkleur) voor keuzelijsten."""
    from PySide6.QtGui import QLinearGradient, QBrush
    t = THEMES.get(key) or THEMES["indigo"]
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, w, h)
    for i, c in enumerate(t["GRAD"]):
        g.setColorAt(i / 3.0, QColor(c))
    p.setBrush(QBrush(g))
    p.setPen(QColor(255, 255, 255, 90))
    p.drawRoundedRect(0.5, 0.5, w - 1, h - 1, 6, 6)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(t["ACCENT"]))
    p.drawEllipse(w - h + 4, 4, h - 8, h - 8)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(5, h / 2 - 3, w / 2 - 4, 6, 3, 3)
    p.end()
    return QIcon(pm)
