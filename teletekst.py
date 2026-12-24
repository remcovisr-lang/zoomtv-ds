"""Teletekst-lezer over het beeld (toets X): de pagina's van de zender zelf, of NOS Teletekst via internet als de provider
teletekst uit de stream heeft gehaald.

Cijfers = pagina, pijl omhoog/omlaag = volgende/vorige pagina, links/rechts = subpagina, Backspace = terug, Esc of X = sluiten.
Paginanummers en de gekleurde snelkeuzes onderaan zijn aan te klikken."""
import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser

import ttx
import ui_theme as T
from osd import OsdWindow
from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

COLS = [QColor(c) for c in ("#000000", "#ff3b3b", "#2fe04a", "#ffe93b", "#3b5bff", "#ff4bff", "#3be8ff", "#ffffff")]
NAMES = {"black": 0, "red": 1, "green": 2, "yellow": 3, "blue": 4, "magenta": 5, "cyan": 6, "white": 7}
FAST = (1, 2, 3, 6)                                  # rood, groen, geel, blauw(groen)
NOS = "https://teletekst-data.nos.nl/json/"
KEY = re.compile(r"[1-8]\d\d(?:[-_]\d{1,2})?")
KEYS = {Qt.Key_Escape: "ESC", Qt.Key_Up: "UP", Qt.Key_Down: "DOWN", Qt.Key_Left: "LEFT", Qt.Key_Right: "RIGHT",
        Qt.Key_Backspace: "BS", Qt.Key_Return: "ENTER", Qt.Key_Enter: "ENTER",
        **{getattr(Qt, f"Key_{n}"): str(n) for n in range(10)}}
EMPTY = (" ", 7, 0, 0)


class Pages:
    """Pagina's van de zender die nu speelt; gevuld door de leesthread van DSPlayer."""

    def __init__(self):
        self.lock, self.p, self.ver = threading.Lock(), {}, 0

    def clear(self):
        with self.lock:
            self.p, self.ver = {}, self.ver + 1

    def add(self, num, sub, nat, raw, extra, links):
        raw = base64.b64decode(raw)
        with self.lock:
            self.p.setdefault(f"{num:x}", {})[sub] = (raw, nat, {(r, c): ch for r, c, ch in extra}, [f"{n:x}" if n else "" for n in links])
            self.ver += 1

    def nums(self):
        with self.lock:
            return sorted(n for n in self.p if n.isdigit() and n != "888")

    def subs(self, num):
        with self.lock:
            return sorted(self.p.get(num) or {})

    def get(self, num, sub=None):
        with self.lock:
            d = self.p.get(num)
            if not d:
                return None
            raw, nat, extra, links = d[sub if sub in d else min(d)]
        return ttx.grid(raw, nat, extra), links[:4]


class _Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.stack = [[]], [(7, 0)]

    def handle_starttag(self, tag, attrs):
        fg, bg = self.stack[-1]
        for k in (dict(attrs).get("class") or "").split():
            if k in NAMES:
                fg = NAMES[k]
            elif k[:3] == "bg-" and k[3:] in NAMES:
                bg = NAMES[k[3:]]
        if tag not in ("br", "img"):
            self.stack.append((fg, bg))

    def handle_endtag(self, tag):
        if len(self.stack) > 1:
            self.stack.pop()

    def handle_data(self, data):
        fg, bg = self.stack[-1]
        for ch in data:
            if ch == "\n":
                self.rows.append([])
            elif ch != "\r":
                o = ord(ch)
                self.rows[-1].append((o - 0xF000, fg, bg, 1) if 0xF020 <= o <= 0xF07F else (ch, fg, bg, 0))


def parse_nos(d):
    """Antwoord van NOS Teletekst -> (raster, snelkeuzes, {vorige/volgende (sub)pagina})"""
    h = _Html()
    h.feed(str(d.get("content") or ""))
    h.close()
    rows = [(r + [EMPTY] * 40)[:40] for r in h.rows[:25]]
    rows += [[EMPTY] * 40 for _ in range(25 - len(rows))]
    links = [str(x.get("page") or "") for x in (d.get("fastTextLinks") or [])[:4]]
    nav = {k: str(d.get(k) or "") for k in ("prevPage", "nextPage", "prevSubPage", "nextSubPage")}
    return rows, [x if KEY.fullmatch(x) else "" for x in links], {k: v if KEY.fullmatch(v) else "" for k, v in nav.items()}


def find_links(rows, fast):
    """[(regel, kolom, aantal vakjes, pagina)] voor alles wat aan te klikken is"""
    out = []
    for r, row in enumerate(rows[1:], 1):
        line = "".join(c[0] if isinstance(c[0], str) and not c[3] & 25 else "\0" for c in row)
        if r == 24 and any(fast):
            for want, page in zip(FAST, fast):
                cs = [c for c, x in enumerate(row) if x[1] == want and isinstance(x[0], str) and x[0] != " "]
                if cs and page:
                    out.append((r, cs[0], cs[-1] - cs[0] + 1, page))
            continue
        out += [(r, m.start(), 3, m.group()) for m in re.finditer(r"(?<![\d.,:€])[1-8]\d\d(?![\d:%]|[.,]\d)", line)]
    return out


class Reader(OsdWindow):
    USE_OSD_OPACITY = False
    LAYOUT_KEY = None
    got = Signal(str, object, str)                   # pagina, inhoud, fout

    def __init__(self, main, log):
        super().__init__(main, interactive=True)
        self.log = log
        self.src, self.page, self.sub, self.typed, self.back = "", "100", None, "", []
        self.rows, self.fast, self.links, self.note = None, [], [], ""
        self.had = False
        self.reveal, self.nos, self.busy, self.asked, self.ver, self.hits = False, {}, "", 0.0, -1, []
        self.empty = 0.0                             # sinds wanneer een (net gekozen) zender geen teletekst geeft
        self.setMouseTracking(True)
        self.got.connect(self._on_nos)
        self.tick_t = QTimer(self, interval=300)
        self.tick_t.timeout.connect(self.tick)
        self.type_t = QTimer(self, singleShot=True, interval=4000)
        self.type_t.timeout.connect(self._untype)

    # ---------------------------------------------------------------- openen, sluiten, bladeren
    @property
    def pages(self):
        return self.main.player.ttx

    def active(self):
        return self.isVisible() and not self._hiding

    def toggle(self):
        if self.active():
            return self.close_reader()
        if not self.can_show():
            return self.main.osd("Teletekst werkt over het beeld: kies eerst een zender", 3000)
        self.set_source("zender" if self.pages.nums() else "nos")
        self.pop(0)
        self.clear_view()
        self.main.activateWindow()                   # toetsen horen nu bij ZoomTV, niet bij het programma ernaast
        self.tick_t.start()
        QApplication.instance().installEventFilter(self)

    def close_reader(self):
        self.tick_t.stop()
        QApplication.instance().removeEventFilter(self)
        self.fade_out()

    def clear_view(self):
        """Balk, bovenmenu, zenderlijst, mini-gids en zenderbalk weg zolang teletekst open is."""
        m = self.main
        for w, fn in ((m.ctl, m.ctl.hide_bar), (m.topnav, m.topnav.fade_out), (m.overlay, m.overlay.slide_out),
                      (m.mini, m.mini.fade_out), (m.banner, m.banner.hide)):
            if w.isVisible() and not getattr(w, "_hiding", False):
                fn()

    def eventFilter(self, obj, e):
        """Toetsen eerst naar teletekst, ook in het kleine beeld, waar anders de zenderlijst de pijltjes en cijfers krijgt."""
        if e.type() not in (QEvent.KeyPress, QEvent.ShortcutOverride) or not self.active():
            return False
        name = KEYS.get(e.key())
        if name is None or e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier) \
                or QApplication.activeWindow() is not self.main or QApplication.activePopupWidget() is not None \
                or isinstance(QApplication.focusWidget(), (QLineEdit, QComboBox)):
            return False
        e.accept()
        if e.type() == QEvent.KeyPress:
            self.key(name)
        return True

    def set_source(self, src):
        if src != self.src:
            self.src, self.back = src, []
            self.log(f"teletekst: bron {src} ({len(self.pages.nums())} pagina's van de zender)")
        self.go(self.page.split("-")[0].split("_")[0], keep=False)

    def go(self, page, keep=True):
        if not page or not KEY.fullmatch(page):
            return
        if keep and page != self.page:
            self.back = (self.back + [self.page])[-50:]
        self.page, self.sub, self.typed, self.reveal, self.rows, self.note = page, None, "", False, None, ""
        self.load()

    def _untype(self):
        self.typed = ""
        self.update()

    def load(self):
        if self.src == "zender":
            self.ver = self.pages.ver
            hit = self.pages.get(self.page, self.sub)
            if hit:
                self.rows, self.fast = hit
                self.note = ""
            else:
                n = self.pages.nums()
                self.rows, self.fast = None, []
                self.note = f"Pagina {self.page} is nog niet langsgekomen" if n else "Wachten op teletekst van deze zender…"
                self.empty = self.empty if n == [] and self.empty else 0 if n else time.time()
        else:
            hit = self.nos.get(self.page)
            if hit:
                self.rows, self.fast, self.note = hit[1][0], hit[1][1], ""
            if not hit or time.time() - hit[0] > 45:
                self._fetch(self.page)
        self.links = find_links(self.rows, self.fast) if self.rows else []
        self.update()

    def _fetch(self, page):
        if self.busy == page and time.time() - self.asked < 12:
            return
        self.busy, self.asked = page, time.time()
        if not self.rows:
            self.note = f"Pagina {page} ophalen…"

        def run():
            try:
                rq = urllib.request.Request(NOS + page, headers={"User-Agent": "ZoomTV"})
                with urllib.request.urlopen(rq, timeout=8) as f:
                    res, err = parse_nos(json.loads(f.read(500_000).decode("utf-8", "replace"))), ""
            except urllib.error.HTTPError as e:
                res, err = None, f"Pagina {page} bestaat niet" if e.code == 404 else f"NOS Teletekst antwoordt niet goed ({e.code})"
            except Exception as e:
                res, err = None, f"NOS Teletekst is niet bereikbaar ({type(e).__name__})"
            try:
                self.got.emit(page, res, err)
            except RuntimeError:                     # programma is intussen gesloten
                pass
        threading.Thread(target=run, daemon=True, name="teletekst").start()

    def _on_nos(self, page, res, err):
        if self.busy == page:
            self.busy = ""
        if res:
            if len(self.nos) > 300:
                self.nos.clear()
            self.nos[page] = (time.time(), res)
        elif page in self.nos:                       # verversen mislukt: oude pagina laten staan, over 45 s weer proberen
            self.nos[page] = (time.time(), self.nos[page][1])
        if err:
            self.log(f"teletekst: {err}")
        if self.src == "nos" and page == self.page:
            if res or page in self.nos:
                self.load()
            else:
                self.rows, self.links, self.note = None, [], err
                self.update()

    def tick(self):
        if not self.active():
            return
        if not self.can_show():
            return self.close_reader()
        g = self.geometry()
        self.place()
        if g != self.geometry():                     # ook na wisselen tussen klein en volledig beeld: boven de muislaag
            self.raise_()
            self.update()
        if self.src == "zender" and self.ver != self.pages.ver:
            self.load()
        elif self.src == "zender" and self.empty and time.time() - self.empty > 6:
            self.empty = 0.0                         # gezapt naar een zender zonder teletekst
            self.set_source("nos")
        elif self.src == "nos" and bool(self.pages.nums()) != self.had:
            self.update()                            # knop 'Zender' erbij of weg
        elif self.src == "nos" and self.rows and self.page in self.nos and time.time() - self.nos[self.page][0] > 45:
            self._fetch(self.page)

    def step(self, d):
        cur = self.page[:3]
        if self.src == "zender":
            n = self.pages.nums()
            if n:
                later = [x for x in n if (x > cur if d > 0 else x < cur)]
                self.go((later[0] if d > 0 else later[-1]) if later else (n[0] if d > 0 else n[-1]))
            return
        hit = self.nos.get(self.page)
        to = hit[1][2]["nextPage" if d > 0 else "prevPage"] if hit else ""
        self.go(to or str(min(899, max(100, int(cur) + d))))

    def substep(self, d):
        if self.src == "zender":
            n = self.pages.subs(self.page)
            if len(n) > 1:
                i = n.index(self.sub) if self.sub in n else 0
                self.sub = n[(i + d) % len(n)]
                self.load()
            return
        hit = self.nos.get(self.page)
        self.go(hit[1][2]["nextSubPage" if d > 0 else "prevSubPage"] if hit else "", keep=False)

    def go_back(self):
        if self.typed:
            self.typed = self.typed[:-1]
            self.update()
        elif self.back:
            self.go(self.back.pop(), keep=False)

    def key(self, name):
        """Toets van het hoofdvenster; True = afgehandeld."""
        if len(name) == 1 and name.isdigit():
            if self.typed or name in "12345678":
                self.typed += name
                self.type_t.start()
                if len(self.typed) == 3:
                    self.go(self.typed)
                self.update()
            return True
        fn = {"ESC": self.close_reader, "UP": lambda: self.step(1), "DOWN": lambda: self.step(-1), "RIGHT": lambda: self.substep(1),
              "LEFT": lambda: self.substep(-1), "BS": self.go_back, "ENTER": lambda: None,
              "MBTN_LEFT": lambda: None}.get(name)
        if fn:
            fn()
        elif name in ("l", "e", "g", "p"):           # zenderlijst, mini-gids, gids, opnames: dan maakt teletekst plaats
            self.close_reader()
        return fn is not None

    # ---------------------------------------------------------------- tekenen
    def place(self):
        vr = self.vrect()
        ch = min(int(vr.height() * 0.94 / 26.6), int(vr.width() * 0.96 / 40 / 0.65))
        self.ch, self.cw = max(8, ch), max(6, round(ch * 0.65))
        self.bar = round(self.ch * 1.6)
        w, h = self.cw * 40 + 2 * self.cw, self.ch * 25 + self.bar
        self.setGeometry(vr.x() + (vr.width() - w) // 2, vr.y() + (vr.height() - h) // 2, w, h)

    def _paint(self, p):
        cw, ch, x0, y0 = self.cw, self.ch, self.cw, self.bar
        mix = bool(self.main.s.get("ttx_mix"))
        p.fillRect(self.rect(), QColor(0, 0, 0, 70 if mix else 255))
        self._bar(p)
        if not self.rows:
            p.setFont(self._font(ch * 0.9))
            p.setPen(COLS[7])
            p.drawText(QRect(0, y0, self.width(), self.height() - y0), Qt.AlignCenter, self.note)
            return
        p.setRenderHint(QPainter.Antialiasing, False)
        for r, row in enumerate(self.rows):
            for c, (_v, _fg, bg, _k) in enumerate(row):
                if bg or mix and (_v != " " or _k & 16):
                    p.fillRect(x0 + c * cw, y0 + r * ch, cw, ch, COLS[bg] if bg else QColor(0, 0, 0, 170))
        font = self._font(ch * 0.96)
        fm = QFontMetricsF(font)
        sx = cw / max(1.0, fm.horizontalAdvance("M"))
        for r, row in enumerate(self.rows):
            for c, (v, fg, _bg, k) in enumerate(row):
                if v in (" ", 0x20) or k & 16 or k & 8 and not self.reveal:
                    continue
                x, y, hh = x0 + c * cw, y0 + r * ch, 2 if k & 4 else 1
                if isinstance(v, int):
                    self._mosaic(p, v, x, y, cw, ch * hh, COLS[fg], k & 2)
                    continue
                p.save()
                p.translate(x, y)
                p.scale(sx, hh)
                p.setFont(font)
                p.setPen(COLS[fg])
                p.setRenderHint(QPainter.TextAntialiasing)
                p.drawText(QRectF(-cw, -ch * 0.3, cw / sx + 2 * cw, ch * 1.6), Qt.AlignCenter, v)
                p.restore()
        p.setPen(QColor(255, 255, 255, 110))
        for r, c, n, _pg in self.links:                      # dun lijntje: hier kun je klikken
            p.drawLine(x0 + c * cw, y0 + (r + 1) * ch - 1, x0 + (c + n) * cw - 1, y0 + (r + 1) * ch - 1)

    @staticmethod
    def _mosaic(p, v, x, y, w, h, col, sep):
        xs, ys, gap = (0, w // 2, w), (0, h // 3, h * 2 // 3, h), max(1, w // 8) if sep else 0
        for i, bit in enumerate((1, 2, 4, 8, 16, 64)):
            if v & bit:
                a, b = i & 1, i >> 1
                p.fillRect(x + xs[a], y + ys[b], xs[a + 1] - xs[a] - gap, ys[b + 1] - ys[b] - gap, col)

    @staticmethod
    def _font(px):
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPixelSize(max(6, int(px)))
        f.setBold(True)
        return f

    def _bar(self, p):
        """Balk bovenaan: paginanummer, subpagina, bron, doorzichtig, sluiten"""
        ch, self.hits, self.had = self.ch, [], bool(self.pages.nums())
        p.setFont(self._font(ch * 0.8))
        fm = QFontMetricsF(p.font())
        num = (self.typed + "---")[:3] if self.typed else self.page.replace("_", "-")
        if self.src == "zender" and len(self.pages.subs(self.page)) > 1:
            n = self.pages.subs(self.page)
            num += f"  {(n.index(self.sub) if self.sub in n else 0) + 1}/{len(n)}"
        p.setPen(COLS[3])
        p.drawText(QRectF(self.cw, 0, self.width(), self.bar), Qt.AlignVCenter, num)
        mix = bool(self.main.s.get("ttx_mix"))
        x = float(self.width())
        many = self.src == "nos" and self.page in self.nos and any(self.nos[self.page][1][2][k] for k in ("prevSubPage", "nextSubPage")) \
            or self.src == "zender" and len(self.pages.subs(self.page)) > 1
        for text, on, fn in (("✕", False, self.close_reader), ("Doorzichtig", mix, self.toggle_mix),
                             ("NOS", self.src == "nos", lambda: self.set_source("nos")),
                             ("Zender", self.src == "zender", lambda: self.set_source("zender")),
                             ("►", False, lambda: self.substep(1)), ("◄", False, lambda: self.substep(-1)),
                             ("▲", False, lambda: self.step(1)), ("▼", False, lambda: self.step(-1))):
            if text in "►◄" and not many or text == "Zender" and not self.pages.nums():
                continue
            w = fm.horizontalAdvance(text) + ch * 0.9
            x -= w
            rc = QRectF(x, ch * 0.15, w - ch * 0.2, self.bar - ch * 0.3)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.ACCENT) if on else QColor(255, 255, 255, 38))
            p.drawRoundedRect(rc, ch * 0.2, ch * 0.2)
            p.setPen(COLS[7])
            p.drawText(rc, Qt.AlignCenter, text)
            self.hits.append((rc, fn))

    def toggle_mix(self):
        self.main.s["ttx_mix"] = not self.main.s.get("ttx_mix")
        self.main.save_now()
        self.update()

    # ---------------------------------------------------------------- muis
    def _hit(self, pos):
        for rc, fn in self.hits:
            if rc.contains(pos):
                return fn
        c, r = (pos.x() - self.cw) / self.cw, (pos.y() - self.bar) / self.ch
        for lr, lc, n, page in self.links:
            if lr <= r < lr + 1 and lc <= c < lc + n:
                return lambda: self.go(page)
        return None

    def mouseMoveEvent(self, e):
        self.setCursor(Qt.PointingHandCursor if self._hit(e.position()) else Qt.ArrowCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            return self.go_back()
        if e.button() != Qt.LeftButton:
            return
        fn = self._hit(e.position())
        if fn:
            fn()
        elif self.rows and any(c[3] & 8 for row in self.rows for c in row):      # verborgen tekst (puzzels, quiz) tonen
            self.reveal = not self.reveal
            self.update()

    def wheelEvent(self, e):
        self.step(-1 if e.angleDelta().y() > 0 else 1)
