"""ZoomTV - ondertitels zoeken en downloaden via OpenSubtitles.com (REST API v1).

Nodig (gratis): een account op opensubtitles.com en een eigen API-sleutel (Profiel > API consumers).
Die staan versleuteld in de instellingen. Zoeken kost niets; elke download telt mee voor je daglimiet.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QPushButton, QComboBox, QSpinBox,
                               QTreeWidget, QTreeWidgetItem, QHeaderView, QAbstractItemView)

import ui_theme as T

API = "https://api.opensubtitles.com/api/v1"
LANGS = (("Nederlands", "nl"), ("Engels", "en"), ("Nederlands + Engels", "en,nl"))
LANG_NAMES = {"nl": "Nederlands", "en": "Engels", "de": "Duits", "fr": "Frans", "es": "Spaans"}


class OsError(Exception):
    pass


class Client:
    """Kleine OpenSubtitles-client. Eén per ZoomTV; onthoudt het inlog-token (24 uur geldig)."""

    def __init__(self, app_version):
        self.ua = f"ZoomTV v{app_version}"
        self.token = None
        self.base = API
        self.token_at = 0
        self.key = self.user = self.pw = ""
        self.login_error = None        # mislukt inloggen onthouden: niet steeds opnieuw proberen (account-blokkade)

    def configure(self, key, user, pw):
        if (key, user, pw) != (self.key, self.user, self.pw):
            self.key, self.user, self.pw = key, user, pw
            self.token = None
            self.login_error = None

    def _req(self, method, path, params=None, body=None, auth=False, base=None):
        if not self.key:
            raise OsError("Nog geen API-sleutel ingevuld (Instellingen > Ondertitels).")
        token = self.login() if auth else None          # eerst inloggen: dat bepaalt ook het serveradres
        url = (base or self.base) + path
        if params:
            # OpenSubtitles wil de parameters op alfabet en in kleine letters (anders een omleiding)
            items = sorted((k, str(v).lower() if k != "query" else str(v).lower()) for k, v in params.items()
                           if v not in (None, "", 0))
            url += "?" + urllib.parse.urlencode(items)
        headers = {"Api-Key": self.key, "User-Agent": self.ua, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode("utf-8")).get("message", "")
            except Exception:
                msg = ""
            raise OsError({
                401: "Inloggen mislukt: klopt je gebruikersnaam (niet je e-mailadres) en wachtwoord?",
                403: "OpenSubtitles weigert toegang. Klopt je API-sleutel?",
                406: "Je daglimiet voor downloads is bereikt. Morgen kan het weer.",
                429: "Te veel verzoeken achter elkaar. Probeer het over een minuut opnieuw.",
            }.get(e.code, f"OpenSubtitles antwoordt met fout {e.code}") + (f"\n({msg})" if msg else ""))
        except OsError:
            raise
        except Exception as e:
            raise OsError(f"Geen verbinding met OpenSubtitles ({type(e).__name__}).")

    def login(self):
        if self.token and time.time() - self.token_at < 20 * 3600:
            return self.token
        if not (self.user and self.pw):
            raise OsError("Nog geen OpenSubtitles-gebruikersnaam en wachtwoord ingevuld (Instellingen > Ondertitels).")
        if self.login_error:
            raise OsError(self.login_error + "\n(ZoomTV probeert het pas opnieuw als je je gegevens in de "
                                             "instellingen aanpast, om een blokkade van je account te voorkomen.)")
        if "@" in self.user:
            raise OsError("Vul bij Instellingen > Ondertitels je OpenSubtitles-gebruikersnaam in, niet je "
                          "e-mailadres. Je gebruikersnaam staat rechtsboven op opensubtitles.com als je ingelogd bent.")
        try:
            d = self._req("POST", "/login", body={"username": self.user, "password": self.pw}, base=API)
        except OsError as e:
            if "401" in str(e) or "Inloggen mislukt" in str(e):
                self.login_error = str(e)
            raise
        self.token = d.get("token")
        if not self.token:
            raise OsError("Inloggen bij OpenSubtitles is mislukt.")
        b = d.get("base_url") or ""
        self.base = f"https://{b}/api/v1" if b and "://" not in b else (b + "/api/v1" if b else API)
        self.token_at = time.time()
        self.user_info = d.get("user") or {}
        return self.token

    def search(self, query, year="", season=0, episode=0, tmdb="", languages="nl"):
        p = {"languages": languages, "order_by": "download_count"}
        if season or episode:
            p.update(type="episode", season_number=season, episode_number=episode)
            if tmdb:
                p["parent_tmdb_id"] = tmdb
            else:
                p["query"] = query
        else:
            p["type"] = "movie"
            if tmdb:
                p["tmdb_id"] = tmdb
            else:
                p["query"] = query
                if year:
                    p["year"] = year
        out = []
        for item in (self._req("GET", "/subtitles", params=p).get("data") or []):
            a = item.get("attributes") or {}
            files = a.get("files") or []
            if not files:
                continue
            fd = a.get("feature_details") or {}
            out.append({
                "file_id": files[0].get("file_id"), "file_name": files[0].get("file_name") or "",
                "lang": a.get("language") or "", "release": a.get("release") or files[0].get("file_name") or "",
                "downloads": int(a.get("download_count") or 0), "hi": bool(a.get("hearing_impaired")),
                "ai": bool(a.get("ai_translated") or a.get("machine_translated")),
                "title": fd.get("title") or fd.get("movie_name") or "", "year": fd.get("year") or "",
            })
        return out

    def download(self, file_id, folder):
        d = self._req("POST", "/download", body={"file_id": int(file_id), "sub_format": "srt"}, auth=True)
        link = d.get("link")
        if not link:
            raise OsError(d.get("message") or "Downloaden is mislukt.")
        req = urllib.request.Request(link, headers={"User-Agent": self.ua})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
        os.makedirs(folder, exist_ok=True)
        name = re.sub(r'[\\/:*?"<>|]+', "_", d.get("file_name") or f"{file_id}.srt")
        if not name.lower().endswith((".srt", ".ass", ".ssa", ".vtt", ".sub")):
            name += ".srt"
        path = os.path.join(folder, name)
        with open(path, "wb") as f:
            f.write(data)
        return path, d.get("remaining")


def clean_title(name):
    """'NL ▎ 2099: The Soldier Protocol (2024) 4K' -> '2099: The Soldier Protocol'."""
    t = name or ""
    t = re.sub(r"^\s*(\[[^\]]{1,6}\]|[A-Z]{2,3}\s*[▎|:\-–]+)\s*", "", t)          # NL ▎ / [NL] / EN:
    t = re.sub(r"\s*[-–]?\s*S\d{1,2}\s*E\d{1,3}.*$", "", t, flags=re.I)           # afleveringsnummer en verder
    t = re.sub(r"\b(4K|UHD|FHD|HD|1080p|720p|2160p|HEVC|x265|MULTI|NL ?SUBS?)\b", "", t, flags=re.I)
    t = re.sub(r"\s*\((19|20)\d\d\)\s*$", "", t.strip())
    return re.sub(r"\s{2,}", " ", t).strip(" -–|")


class _Bridge(QObject):
    done = Signal(object, object)       # resultaat, fout


class SearchDialog(QDialog):
    """Ondertitel zoeken voor wat er nu speelt, kiezen, en meteen laden."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Ondertitels zoeken – OpenSubtitles")
        self.setObjectName("OsDlg")
        self.setStyleSheet(f"#OsDlg {{ background:{T.OSD_SOLID}; }}")
        T.fit_to_screen(self, 900, 560)
        v = main.vod or {}
        meta = v.get("meta") or {}
        self.meta = meta
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit(clean_title(meta.get("os_name") or v.get("title") or ""))
        self.query.setPlaceholderText("Titel van de film of serie")
        self.year = QLineEdit(str(meta.get("os_year") or ""))
        self.year.setPlaceholderText("Jaar")
        self.year.setMaximumWidth(70)
        row.addWidget(QLabel("Titel:"))
        row.addWidget(self.query, 1)
        row.addWidget(self.year)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        self.season = QSpinBox()
        self.season.setRange(0, 99)
        self.season.setValue(int(meta.get("os_season") or 0))
        self.episode = QSpinBox()
        self.episode.setRange(0, 999)
        self.episode.setValue(int(meta.get("os_episode") or 0))
        self.lang = QComboBox()
        for label, code in LANGS:
            self.lang.addItem(label, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(main.s.get("os_lang") or "nl")))
        self.go = QPushButton("Zoeken")
        self.go.setIcon(T.micon("search", 16))
        self.go.setDefault(True)
        row2.addWidget(QLabel("Seizoen:"))
        row2.addWidget(self.season)
        row2.addWidget(QLabel("Aflevering:"))
        row2.addWidget(self.episode)
        row2.addSpacing(12)
        row2.addWidget(QLabel("Taal:"))
        row2.addWidget(self.lang)
        row2.addStretch(1)
        row2.addWidget(self.go)
        lay.addLayout(row2)
        hint = QLabel("Seizoen en aflevering op 0 laten voor een film.")
        hint.setStyleSheet(f"color:{T.MUTED};")
        lay.addWidget(hint)
        self.res = QTreeWidget()
        self.res.setColumnCount(4)
        self.res.setHeaderLabels(["Taal", "Versie (release)", "Downloads", "Bijzonder"])
        self.res.setRootIsDecorated(False)
        self.res.setStyleSheet(f"QTreeWidget::item {{ padding:5px 2px; }}"
                               f"QTreeWidget::item:selected {{ background:{T.SEL_BG}; color:{T.SEL_TEXT}; }}")
        self.res.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.res.header()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        lay.addWidget(self.res, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bb = QHBoxLayout()
        tip = QLabel("Tip: kies een versie (release) die lijkt op de bestandsnaam of bron (WEB, BluRay ...): die loopt het best gelijk.")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"color:{T.MUTED};")
        self.use = QPushButton("Gebruiken")
        self.use.setIcon(T.micon("check", 16))
        self.use.setEnabled(False)
        close = QPushButton("Sluiten")
        bb.addWidget(tip, 1)
        bb.addWidget(self.use)
        bb.addWidget(close)
        lay.addLayout(bb)

        self.bridge = _Bridge()
        self.bridge.done.connect(self._done)
        self.go.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        self.use.clicked.connect(self.download)
        self.res.itemDoubleClicked.connect(lambda *_: self.download())
        self.res.itemSelectionChanged.connect(lambda: self.use.setEnabled(bool(self.res.selectedItems())))
        close.clicked.connect(self.reject)
        self._busy = None
        if self.query.text():
            self.search()

    def _client(self):
        return self.main.opensubs_client()

    def _run(self, kind, fn):
        if self._busy:
            return
        self._busy = kind
        self.go.setEnabled(False)
        self.use.setEnabled(False)

        def work():
            try:
                self.bridge.done.emit((kind, fn()), None)
            except OsError as e:
                self.bridge.done.emit((kind, None), str(e))
            except Exception as e:
                self.bridge.done.emit((kind, None), f"Zoeken naar ondertitels is niet gelukt ({type(e).__name__}).")
        threading.Thread(target=work, daemon=True).start()

    def search(self):
        q = self.query.text().strip()
        if not q:
            return
        self.main.s["os_lang"] = self.lang.currentData()
        self.status.setText("Zoeken…")
        self.res.clear()
        tmdb = self.meta.get("os_tmdb") if clean_title(self.meta.get("os_name") or "") == q else ""
        args = dict(query=q, year=self.year.text().strip(), season=self.season.value(), episode=self.episode.value(),
                    tmdb=tmdb or "", languages=self.lang.currentData())
        c = self._client()
        self._run("search", lambda: c.search(**args) or (c.search(**dict(args, tmdb="")) if args["tmdb"] else []))

    def download(self):
        it = self.res.currentItem()
        if it is None:
            return
        r = it.data(0, Qt.UserRole)
        self.status.setText("Downloaden…")
        folder = os.path.join(self.main.settings_dir(), "ondertitels")
        c = self._client()
        self._run("download", lambda: c.download(r["file_id"], folder))

    def _done(self, res, err):
        kind, value = res
        self._busy = None
        self.go.setEnabled(True)
        self.use.setEnabled(bool(self.res.selectedItems()))
        if err:
            self.status.setText("⚠ " + err)
            return
        if kind == "search":
            for r in value:
                bits = [x for x in ("slechthorend" if r["hi"] else "", "automatisch vertaald" if r["ai"] else "") if x]
                it = QTreeWidgetItem([LANG_NAMES.get(r["lang"], r["lang"]), r["release"], f"{r['downloads']:,}".replace(",", "."),
                                      ", ".join(bits)])
                it.setData(0, Qt.UserRole, r)
                it.setToolTip(1, r["release"])
                self.res.addTopLevelItem(it)
            if value:
                self.res.setCurrentItem(self.res.topLevelItem(0))
                self.status.setText(f"{len(value)} ondertitel(s) gevonden. Kies er een en klik op Gebruiken.")
            else:
                self.status.setText("Niets gevonden. Probeer de titel korter, zonder jaar, of een andere taal.")
        else:
            path, remaining = value
            self.main.load_external_sub(path)
            extra = f" Je kunt vandaag nog {remaining} ondertitel(s) downloaden." if remaining is not None else ""
            self.status.setText("Geladen: " + os.path.basename(path) + "." + extra)
            self.main.osd("Ondertitel geladen", 2500)
            self.accept()
