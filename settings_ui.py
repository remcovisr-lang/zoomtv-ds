"""ZoomTV - het venster Instellingen (tabbladen links, zoals de menu's van MYTVOnline 3)."""
import os

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtWidgets import (QScrollArea, QStackedWidget, QFrame, QSlider,
                               QApplication, QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QLineEdit, QComboBox,
                               QLabel, QMessageBox, QDialog, QFormLayout, QCheckBox, QSpinBox, QPushButton,
                               QFileDialog, QDialogButtonBox, QInputDialog)

import iptv_core as core
import display_modes as dmodes
import ui_theme as T
from config import *  # noqa: F401,F403  (lijsten, standaardwaarden, accounts)
from config import _group_prefix  # noqa: F401


# pictogram per tabblad (icons.py)
TAB_ICONS = {"Ondertitels": "subs", "Account": "user", "Beeld": "sparkle", "Geluid": "audio", "Uiterlijk": "palette",
             "Bediening": "keyboard", "Opnames": "recs", "Mijn media": "folder"}


class SideTabs(QWidget):
    """Tabbladen als lijst links (witte pil = gekozen), zoals de menu's van MYTVOnline 3."""

    def __init__(self):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("SetNav")
        self.nav.setFixedWidth(206)
        self.nav.setIconSize(QSize(20, 20))
        self.stack = QStackedWidget()
        h.addWidget(self.nav)
        h.addWidget(self.stack, 1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)

    def addTab(self, w, title):
        self.stack.addWidget(w)
        self.nav.addItem(title)
        if title in TAB_ICONS:
            self.nav.item(self.nav.count() - 1).setIcon(T.micon(TAB_ICONS[title], 20))
        if self.nav.count() == 1:
            self.nav.setCurrentRow(0)

    def count(self):
        return self.stack.count()

    def widget(self, i):
        return self.stack.widget(i)

    def setCurrentIndex(self, i):
        self.nav.setCurrentRow(i)

    def tabText(self, i):
        return self.nav.item(i).text()


class SettingsDialog(QDialog):
    def __init__(self, parent, s):
        super().__init__(parent)
        self.setWindowTitle("Instellingen")
        self.setMinimumWidth(640)
        outer = QVBoxLayout(self)
        self.tabs = SideTabs()
        outer.addWidget(self.tabs, 1)
        f = self._page("Account")
        self.form = f

        import copy
        self.accounts = copy.deepcopy(s.get("accounts") or [account_from(s)])
        self.acc_idx = max(0, min(int(s.get("account") or 0), len(self.accounts) - 1))
        self.accounts[self.acc_idx].update({k: s[k] for k in ACCOUNT_KEYS})
        self.active_obj = self.accounts[self.acc_idx]
        aw = QWidget()
        ah = QHBoxLayout(aw)
        ah.setContentsMargins(0, 0, 0, 0)
        self.acc = QComboBox()
        self.acc.setMinimumWidth(240)
        ah.addWidget(self.acc, 1)
        for txt, tip, fn, icon in (("Nieuw", "Nog een account toevoegen", self._acc_new, "plus"),
                                   ("Naam…", "Naam van dit account wijzigen", self._acc_rename, None),
                                   ("", "Dit account verwijderen", self._acc_delete, "trash")):
            b = QPushButton(txt)
            if icon:
                b.setIcon(T.micon(icon, 16))
            b.setToolTip(tip)
            b.clicked.connect(fn)
            ah.addWidget(b)
        f.addRow("Account:", aw)

        self.source = QComboBox()
        self.source.addItems(["M3U-playlist (URL of bestand)", "Xtream Codes (server + inlog)"])
        self.source.setCurrentIndex(1 if s["source"] == "xtream" else 0)
        self.source.currentIndexChanged.connect(self._toggle)
        f.addRow("Bron:", self.source)

        self.playlist = QLineEdit(s["playlist"])
        self.playlist.setPlaceholderText("http://... of C:\\pad\\naar\\lijst.m3u  (Xtream get.php-link mag ook)")
        self.pl_row = self._with_browse(self.playlist, "Playlist (*.m3u *.m3u8);;Alle bestanden (*)")
        f.addRow("Playlist (M3U):", self.pl_row)

        self.xt_server = QLineEdit(s["xt_server"])
        self.xt_server.setPlaceholderText("http://server.nl:8080")
        self.xt_user = QLineEdit(s["xt_user"])
        self.xt_pass = QLineEdit(s["xt_pass"])
        self.xt_pass.setEchoMode(QLineEdit.Password)
        self.xt_fmt = QComboBox()
        self.xt_fmt.addItems(["auto", "ts", "m3u8"])
        self.xt_fmt.setCurrentText(s["xt_format"])
        self.xt_fmt.setToolTip("ts geeft meestal het snelste zappen; m3u8 (HLS) als ts niet werkt")
        self.xt_test = QPushButton("Verbinding testen")
        self.xt_test.clicked.connect(self._test_xtream)
        self.xt_rows = [("Server:", self.xt_server), ("Gebruikersnaam:", self.xt_user),
                        ("Wachtwoord:", self.xt_pass), ("Streamformaat:", self.xt_fmt), ("", self.xt_test)]
        for label, w in self.xt_rows:
            f.addRow(label, w)
        self.epg = QLineEdit(s["epg"])
        self.epg.setPlaceholderText("Leeg = automatisch (Xtream-server of url-tvg uit de playlist)")
        f.addRow("TV-gids (XMLTV):", self._with_browse(self.epg, "XMLTV (*.xml *.gz);;Alle bestanden (*)"))
        self.epg_extra = QLineEdit(s.get("epg_extra", ""))
        self.epg_extra.setPlaceholderText("Optioneel: tweede gids voor zenders zonder programma-informatie")
        self.epg_extra.setToolTip("Een extra XMLTV-gids (adres of bestand). Alleen zenders die in je eigen gids\n"
                                  "ontbreken worden hieruit aangevuld. Een zender zelf aan de gids koppelen:\n"
                                  "rechtsklik op de zender > Gids koppelen…")
        f.addRow("Extra TV-gids:", self._with_browse(self.epg_extra, "XMLTV (*.xml *.gz);;Alle bestanden (*)"))
        self.ua = QLineEdit(s["user_agent"])
        self.ua.setPlaceholderText(f"Leeg = standaard ({core.DEFAULT_UA})")
        self.ua.setToolTip("Hoe ZoomTV zich bij de server meldt. Alleen invullen als je provider daarom vraagt.")
        f.addRow("User-Agent (optioneel):", self.ua)

        f = self._page("Beeld")
        self.renderer = QComboBox()
        for key, label in (("madvr", "madVR (mooiste beeld, aanbevolen)"), ("mpcvr", "MPC Video Renderer (lichter voor de videokaart)"),
                           ("evr", "EVR (eenvoudig, zonder Superzoom)")):
            self.renderer.addItem(label, key)
        self.renderer.setCurrentIndex(max(0, self.renderer.findData(s.get("ds_renderer") or "madvr")))
        self.renderer.setToolTip("Waarmee het beeld getekend wordt. Kleur, HDR en opschalen stel je in bij madVR zelf\n"
                                 "(pictogram rechtsonder bij de klok).")
        f.addRow("Beeldweergave:", self.renderer)
        self.hdr = QCheckBox("HDR automatisch: Windows-HDR aan bij HDR-beeld, daarna weer uit")
        self.hdr.setChecked((s.get("hdr_mode") or "auto") != "uit")
        self.hdr.setToolTip("Uit = ZoomTV laat de HDR-stand van Windows met rust.")
        f.addRow(self.hdr)
        f_beeld = f
        f = self._page("Geluid")
        m = parent
        self.adev = QComboBox()
        devs = m.audio_devices() if hasattr(m, "audio_devices") and m.player else [("auto", "Standaardapparaat van Windows")]
        for n, desc in devs:
            self.adev.addItem(desc, n)
        cur_dev = s.get("audio_device") or "auto"
        if self.adev.findData(cur_dev) < 0 and cur_dev.startswith("ds/"):
            self.adev.addItem(cur_dev[3:] + "  (nu niet aangesloten)", cur_dev)
        self.adev.setCurrentIndex(max(0, self.adev.findData(cur_dev)))
        self.adev.setToolTip("Bijvoorbeeld je headset of versterker. Is het apparaat er niet, dan gaat het geluid naar\nhet standaardapparaat van Windows.")
        f.addRow("Geluid naar:", self.adev)
        f_geluid = f
        f = f_beeld
        self.refresh = QComboBox()
        self.refresh.addItem("Niet aanpassen (Windows-instelling)", "")
        dev = None
        try:
            dev = dmodes.device_for(parent.screen())
        except Exception:
            pass
        cur_hz = (dmodes.current(dev) or (0, 0, 0))[2] if dev else 0
        for hz in (dmodes.rates(dev) if dev else []):
            self.refresh.addItem(dmodes.label(hz) + ("   ← nu" if hz == cur_hz else ""), str(hz))
        self.refresh.setCurrentIndex(max(0, self.refresh.findData(str(s.get("refresh_mode") or ""))))
        self.refresh.setToolTip("Nederlandse tv is 25/50 beelden per seconde. Een stand die daar een veelvoud van is\n"
                                "(100, 150, 200, 250, 300, 350 Hz) geeft het meest vloeiende beeld zonder haperingen.\n"
                                "300 Hz past op 50 én 60 fps. Tijdelijk: bij afsluiten gaat de monitor terug.")
        if not dmodes.AVAILABLE:
            self.refresh.setEnabled(False)
            self.refresh.setToolTip("Alleen op Windows")
        f.addRow("Verversingssnelheid:", self.refresh)
        self.osd_opaque = QCheckBox("Menu's en balken dekkend tonen (alleen als noodoplossing: harde, niet-doorzichtige balken; na herstart)")
        self.osd_opaque.setChecked(bool(s.get("osd_opaque")))
        f = self._page("Uiterlijk")
        self.theme = QComboBox()
        self.theme.setIconSize(QSize(46, 22))
        for key, t in T.THEMES.items():
            self.theme.addItem(T.theme_swatch(key), t["label"], key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(s.get("theme") or "indigo")))
        self.theme.setToolTip("Kleuren van alle schermen, menu's en balken. Wordt toegepast na een herstart van ZoomTV.")
        f.addRow("Kleurthema:", self.theme)
        self.live_lay = QComboBox()
        self.live_lay.addItem("Beeld + gids: groot beeld, zenders rechts, gids eronder (aanbevolen)", "gids")
        self.live_lay.addItem("Klassiek: zenders links, beeld rechts met infovak", "klassiek")
        self.live_lay.setCurrentIndex(max(0, self.live_lay.findData(s.get("live_layout") or "gids")))
        self.live_lay.setToolTip("Indeling van de pagina Live TV. Zelf de volgorde kiezen en meer:\n"
                                 "☰ > Uiterlijk > Indeling Live TV aanpassen…")
        f.addRow("Indeling Live TV:", self.live_lay)
        self.ui_scale = QComboBox()
        for v, lab in ((1.0, "100% (normaal)"), (1.15, "115%"), (1.25, "125% (aanbevolen voor 34 inch)"),
                       (1.5, "150%"), (1.75, "175%")):
            self.ui_scale.addItem(lab, v)
        cur = float(s.get("ui_scale") or 1.0)
        self.ui_scale.setCurrentIndex(min(range(self.ui_scale.count()), key=lambda k: abs(self.ui_scale.itemData(k) - cur)))
        self.ui_scale.setToolTip("Maakt letters, knoppen, lijsten en posters in heel ZoomTV groter.\n"
                                 "Wordt toegepast na een herstart van ZoomTV.")
        f.addRow("Grootte van de bediening:", self.ui_scale)
        f_look = f
        self.mouse_cm = QSpinBox()
        self.mouse_cm.setRange(1, 10)
        self.mouse_cm.setSuffix(" cm")
        self.mouse_cm.setValue(int(s.get("mouse_cm", 3) or 3))
        self.mouse_cm.setToolTip("Hoe ver je de muis moet bewegen voordat de bedieningsbalk verschijnt.")
        self.osd_op = QSlider(Qt.Horizontal)
        self.osd_op.setRange(35, 100)
        self.osd_op.setValue(int(round(float(s.get("osd_opacity", 1.0)) * 100)))
        self.osd_op_lbl = QLabel()
        self.osd_op.valueChanged.connect(lambda v: self.osd_op_lbl.setText(f"{v}% zichtbaar"))
        self.osd_op_lbl.setText(f"{self.osd_op.value()}% zichtbaar")
        opw = QWidget()
        oph = QHBoxLayout(opw)
        oph.setContentsMargins(0, 0, 0, 0)
        oph.addWidget(self.osd_op, 1)
        oph.addWidget(self.osd_op_lbl)
        self.gcol = QCheckBox("Aparte groepenkolom naast de zenders (oude indeling)")
        self.gcol.setChecked(bool(s.get("groups_column", False)))
        self.pv_ctl = QCheckBox("Bedieningsbalk ook over het kleine beeld (muis boven het beeld)")
        self.pv_ctl.setChecked(bool(s.get("preview_controls", True)))
        self.bdesc = QCheckBox("Omschrijving van het programma / de film in de zenderbalk (toets I)")
        self.bdesc.setChecked(bool(s.get("banner_desc", True)))
        self.oled = QCheckBox("OLED-bescherming (menu's en balken verschuiven af en toe, blijvende labels dimmen, balk sneller weg)")
        self.oled.setChecked(bool(s.get("oled_protect", True)))
        f.addRow("Doorzichtigheid menu's:", opw)
        self._opw = opw
        self.logos_cb = QCheckBox("Zenderlogo's tonen (zenderlijst, gids, startscherm)")
        self.logos_cb.setChecked(bool(s.get("show_logos", True)))
        f.addRow(self.logos_cb)
        self.clean_cb = QCheckBox("Nette zendernamen ('NL: NPO 1 ¹⁰⁸⁰ᵖ' wordt 'NPO 1', kwaliteit als label)")
        self.clean_cb.setToolTip("Haalt de landcode vóór de naam en het kwaliteitslabel in superschrift weg.\n"
                                 "Zoeken en de TV-gids werken gewoon door; uitzetten toont weer de namen van je provider.")
        self.clean_cb.setChecked(bool(s.get("clean_names", True)))
        f.addRow(self.clean_cb)
        f.addRow(self.bdesc)
        self.blank_min = QSpinBox()
        self.blank_min.setRange(0, 60)
        self.blank_min.setSuffix(" min")
        self.blank_min.setSpecialValueText("uit")
        self.blank_min.setValue(int(s.get("blank_after_min", 5) or 0))
        self.blank_min.setToolTip("Staat het beeld op pauze en doe je niets, dan wordt het na deze tijd zwart\n"
                                  "(goed voor OLED). Muis bewegen, een toets of klikken = beeld terug.")
        f.addRow(self.gcol)
        f.addRow(self.osd_opaque)
        f.addRow(self.oled)
        f.addRow("Beeld zwart bij pauze na:", self.blank_min)
        self.osd_opaque.setObjectName("Muted")
        f = self._page("Bediening")
        self.bar_bottom = QCheckBox("Bedieningsbalk alleen tonen als de muis onderaan het scherm komt")
        self.bar_bottom.setChecked(bool(s.get("bar_bottom", True)))
        self.bar_bottom.setToolTip("Aan: de balk komt pas als de muis in de onderste strook komt, en verdwijnt snel\n"
                                   "als je met de muis van de balk af gaat. Uit: elke muisbeweging toont de balk.")
        self.bar_zone = QSpinBox()
        self.bar_zone.setRange(1, 10)
        self.bar_zone.setSuffix(" cm vanaf de onderrand")
        self.bar_zone.setValue(int(s.get("bar_zone_cm", 3) or 3))
        self.bar_zone.setEnabled(self.bar_bottom.isChecked())
        self.bar_bottom.toggled.connect(self.bar_zone.setEnabled)
        f.addRow(self.bar_bottom)
        f.addRow("Onderste strook:", self.bar_zone)
        self.list_zone = QSpinBox()
        self.list_zone.setRange(1, 10)
        self.list_zone.setSuffix(" cm vanaf de linkerrand")
        self.list_zone.setValue(int(s.get("list_zone_cm", 3) or 3))
        self.list_zone.setToolTip("Volledig beeld: komt de muis zo dicht bij de linkerrand, dan schuift de zenderlijst in beeld.\n"
                                  "Ga je met de muis van de lijst af, dan verdwijnt hij weer snel.")
        f.addRow("Zenderlijst links tonen binnen:", self.list_zone)
        f.addRow("Muisaanwijzer tonen na beweging van:", self.mouse_cm)
        f.addRow(self.pv_ctl)
        # telefoon als afstandsbediening
        self.remote_cb = QCheckBox("Telefoon als afstandsbediening (via je wifi)")
        self.remote_cb.setChecked(bool(s.get("remote_on")))
        self.remote_cb.setToolTip("Open het adres hieronder op je telefoon (zelfde wifi). Windows vraagt de eerste\n"
                                  "keer om toestemming voor het netwerk: kies dan 'Privé netwerken'.")
        f.addRow(self.remote_cb)
        self.remote_url = QLabel("")
        self.remote_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.remote_url.setObjectName("Muted")
        self.remote_url.setWordWrap(True)
        rr = QHBoxLayout()
        rr.addWidget(self.remote_url, 1)
        cp = QPushButton("Kopiëren")
        cp.clicked.connect(lambda: QApplication.clipboard().setText(self._remote_link()))
        rr.addWidget(cp)
        rw = QWidget()
        rw.setLayout(rr)
        f.addRow("Adres op je telefoon:", rw)
        rb = QHBoxLayout()
        fw = QPushButton("Windows Firewall toestaan…")
        fw.setToolTip("Zonder deze toestemming blokkeert Windows de telefoon (de pagina blijft dan leeg of zwart).\n"
                      "Windows vraagt om bevestiging (beheerder).")
        fw.clicked.connect(self._remote_firewall)
        tb = QPushButton("Testen")
        tb.setToolTip("Controleert of de afstandsbediening op dit adres reageert")
        tb.clicked.connect(self._remote_test)
        rb.addWidget(fw)
        rb.addWidget(tb)
        rb.addStretch(1)
        rbw = QWidget()
        rbw.setLayout(rb)
        f.addRow("", rbw)
        self.remote_cb.toggled.connect(lambda on: self._show_remote_url())
        self._remote_token = s.get("remote_token") or ""
        self._show_remote_url()
        self.anorm = QCheckBox("Gelijk volume tussen zenders en reclames (normaliseren)")
        self.anorm.setChecked(bool(s.get("audio_norm")))
        self.anight = QCheckBox("Nachtmodus: harde geluiden zachter")
        self.anight.setChecked(bool(s.get("audio_night")))
        self.anorm.setToolTip("Zachte zenders gaan harder en harde reclames zachter, zonder vervorming.")
        self.anight.setToolTip("Knallen en harde muziek worden zachter, zachte stemmen iets harder.")
        for w in (self.anorm, self.anight):
            f_geluid.addRow(w)
        f_bed = f
        f = f_beeld

        self.zoom = QComboBox()
        self.zoom.addItems(ZOOM_MODES)
        self.zoom.setCurrentIndex(int(s["zoom_default"]))
        f.addRow("Standaard zoomstand:", self.zoom)
        self.sz = QSpinBox()
        self.sz.setRange(0, 100)
        self.sz.setSuffix(" %")
        self.sz.setValue(int(s["superzoom_strength"]))
        self.sz.setToolTip("100% = midden exact de juiste verhouding, randen het meest gestretcht.\n"
                           "Lager = gelijkmatiger verdeeld.  Live aanpassen met [ en ].")
        f.addRow("Superzoom-sterkte:", self.sz)
        self.szc = QSpinBox()
        self.szc.setRange(0, 20)
        self.szc.setSuffix(" %")
        self.szc.setValue(int(s["superzoom_crop"]))
        self.szc.setToolTip("Snijdt boven en onder samen dit deel van het beeld weg, zodat er minder\n"
                            "in de breedte gerekt hoeft te worden (minder fishbowl).\n"
                            "Let op: scorebalken en nieuwstickers kunnen deels wegvallen.  Live: Alt+↑/↓.")
        f.addRow("Superzoom bijsnijden:", self.szc)
        self.rec_dir = QLineEdit(s["rec_dir"])
        self.rec_dir.setPlaceholderText(os.path.join(os.path.expanduser("~"), "Videos", "ZoomTV"))
        rw = QWidget()
        rh = QHBoxLayout(rw)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addWidget(self.rec_dir)
        rb = QPushButton("Bladeren…")
        rb.clicked.connect(lambda: (lambda d: d and self.rec_dir.setText(d))(
            QFileDialog.getExistingDirectory(self, "Opnamemap kiezen", self.rec_dir.text())))
        rh.addWidget(rb)
        f = self._page("Opnames")
        f.addRow("Opnamemap:", rw)
        self.pad_b = QSpinBox()
        self.pad_b.setRange(0, 30)
        self.pad_b.setSuffix(" min eerder")
        self.pad_b.setValue(int(s["pad_before"]))
        self.pad_a = QSpinBox()
        self.pad_a.setRange(0, 60)
        self.pad_a.setSuffix(" min later")
        self.pad_a.setValue(int(s["pad_after"]))
        pw = QWidget()
        ph = QHBoxLayout(pw)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.addWidget(self.pad_b)
        ph.addWidget(self.pad_a)
        f.addRow("Opname-marge:", pw)
        gw = QWidget()
        gh = QHBoxLayout(gw)
        gh.setContentsMargins(0, 0, 0, 0)
        self.gsort = QComboBox()
        for key, label in GROUP_SORTS:
            self.gsort.addItem(label, key)
        self.gsort.setCurrentIndex(max(0, self.gsort.findData(s.get("group_sort", "az"))))
        gh.addWidget(self.gsort, 1)
        gh.addWidget(QLabel("bovenaan:"))
        self.gfirst = QLineEdit(s.get("group_first", ""))
        self.gfirst.setPlaceholderText("bijv. NL, BE")
        self.gfirst.setMaximumWidth(110)
        self.gfirst.setToolTip("Groepen die met deze letters beginnen komen bovenaan (bijv. 'NL | Sport'). Meerdere: NL, BE, UK")
        gh.addWidget(self.gfirst)
        self.gsort.currentIndexChanged.connect(lambda _: self.gfirst.setEnabled(self.gsort.currentData() == "az"))
        self.gfirst.setEnabled(self.gsort.currentData() == "az")
        f = f_bed
        f.addRow("Groepen sorteren:", gw)
        self._gw = gw
        self.start = QComboBox()
        self.start_opts = [("window", "Venster, zoals een gewone Windows-app (plek en grootte onthouden)"),
                           ("last", "Zoals bij afsluiten (ook volledig scherm)"), ("fullscreen", "Volledig scherm"),
                           ("maximized", "Gemaximaliseerd"), ("centered", "Gecentreerd venster")]
        for key, label in self.start_opts:
            self.start.addItem(label, key)
        self.start.setCurrentIndex(max(0, [k for k, _ in self.start_opts].index(s.get("start_mode", "last"))))
        f.addRow("Bij opstarten:", self.start)
        self.resume = QCheckBox("Laatste zender meteen afspelen bij opstarten")
        self.resume.setChecked(bool(s.get("resume_last")))
        self.resume.setToolTip("Uit: ZoomTV start stil op het beginscherm; je kiest zelf wat je kijkt.")
        f.addRow(self.resume)
        self.tvfirst = QCheckBox("Tv eerst: meteen de laatste zender in volledig beeld")
        self.tvfirst.setChecked(bool(s.get("start_tv_first")))
        self.tvfirst.setToolTip("ZoomTV opent direct met tv kijken, zoals een tv-kastje. De zenderlijst (muis links),\n"
                                "de balk (muis onder) en de gids (G) zijn er gewoon; Esc = naar het overzicht.")
        f.addRow(self.tvfirst)
        self.upd_cb = QCheckBox("Dagelijks controleren of er een nieuwe versie van ZoomTV DS is")
        self.upd_cb.setChecked(bool(s.get("update_check", True)))
        f.addRow(self.upd_cb)
        # ---- ondertitels van OpenSubtitles.com
        f = self._page("Ondertitels")
        uitleg = QLabel("Ondertitels zoeken voor films en series (tijdens het kijken: Ondertitels > "
                        "<b>Ondertitels zoeken op OpenSubtitles…</b>).<br>Nodig, gratis: een account op "
                        f"<a href='https://www.opensubtitles.com' style='color:{T.ACCENT}'>opensubtitles.com</a> "
                        "en een eigen API-sleutel "
                        "(op de site: je naam rechtsboven &gt; <i>API consumers</i> &gt; nieuwe maken).<br>"
                        "Je gegevens worden versleuteld op deze pc bewaard.<br><i>Lukt inloggen niet na het wijzigen "
                        "van je gebruikersnaam of wachtwoord? Log op de site eerst één keer uit en weer in.</i>")
        uitleg.setWordWrap(True)
        uitleg.setOpenExternalLinks(True)
        f.addRow(uitleg)
        self.os_user = QLineEdit(s.get("os_user", ""))
        self.os_user.setPlaceholderText("je gebruikersnaam (NIET je e-mailadres)")
        self.os_user.setToolTip("Je OpenSubtitles-gebruikersnaam: die staat rechtsboven op opensubtitles.com als je "
                                "ingelogd bent. Inloggen met je e-mailadres werkt via een app niet.")
        self.os_pass = QLineEdit(s.get("os_pass", ""))
        self.os_pass.setEchoMode(QLineEdit.Password)
        self.os_key = QLineEdit(s.get("os_key", ""))
        self.os_key.setPlaceholderText("lange code van 'API consumers'")
        f.addRow("Gebruikersnaam:", self.os_user)
        f.addRow("Wachtwoord:", self.os_pass)
        f.addRow("API-sleutel:", self.os_key)
        self.os_test = QPushButton("Verbinding testen")
        self.os_result = QLabel("")
        self.os_result.setWordWrap(True)
        self.os_test.clicked.connect(self._test_opensubs)
        f.addRow(self.os_test, self.os_result)

        # ---- Mijn media (films en series van de pc)
        f = self._page("Mijn media")
        uitleg_m = QLabel("Kies de mappen met je eigen films en series. ZoomTV zoekt daarin (ook in submappen) naar "
                          "videobestanden en toont ze onder <b>Mijn media</b>. Series worden herkend aan namen als "
                          "<i>Serie.S01E03</i> of <i>1x03</i>.")
        uitleg_m.setWordWrap(True)
        f.addRow(uitleg_m)
        self.media_list = QListWidget()
        self.media_list.setFixedHeight(130)
        for d in (s.get("media_dirs") or []):
            self.media_list.addItem(d)
        mw = QWidget()
        mh = QHBoxLayout(mw)
        mh.setContentsMargins(0, 0, 0, 0)
        add_b, del_b = QPushButton("Map toevoegen…"), QPushButton("Weghalen")

        def add_dir():
            d = QFileDialog.getExistingDirectory(self, "Map met films of series kiezen")
            if d and not self.media_list.findItems(d, Qt.MatchExactly):
                self.media_list.addItem(os.path.normpath(d))

        add_b.clicked.connect(add_dir)
        del_b.clicked.connect(lambda: self.media_list.currentRow() >= 0
                              and self.media_list.takeItem(self.media_list.currentRow()))
        mh.addWidget(add_b)
        mh.addWidget(del_b)
        mh.addStretch(1)
        f.addRow("Mappen:", self.media_list)
        f.addRow("", mw)
        self.tmdb_key = QLineEdit(s.get("tmdb_key", ""))
        self.tmdb_key.setEchoMode(QLineEdit.Password)
        self.tmdb_key.setPlaceholderText("optioneel - zonder sleutel: TVmaze (series) en iTunes (films)")
        f.addRow("TMDB-sleutel:", self.tmdb_key)
        tmdb_help = QLabel("Zonder sleutel haalt ZoomTV posters en info van TVmaze (series, Engels) en de Nederlandse "
                           "iTunes-winkel (films). Met een TMDB-sleutel komt alles van TMDB, met de beste Nederlandse "
                           "teksten. Gratis: maak een account op <a href='https://www.themoviedb.org/signup'>themoviedb.org</a>, "
                           "ga naar <a href='https://www.themoviedb.org/settings/api'>Instellingen → API</a>, vraag een "
                           "sleutel aan (persoonlijk gebruik) en plak de <i>API Key</i> of het <i>API Read Access Token</i> hier.")
        tmdb_help.setWordWrap(True)
        tmdb_help.setOpenExternalLinks(True)
        tmdb_help.setObjectName("Muted")
        f.addRow("", tmdb_help)

        # tussenkopjes, zodat lange tabbladen overzichtelijk blijven
        for form, before, title in ((f_beeld, self.renderer, "Weergave"), (f_beeld, self.zoom, "Zoom"),
                                    (f_geluid, self.adev, "Apparaat"),
                                    (f_geluid, self.anorm, "Klank"),
                                    (f_look, self.theme, "Kleuren"), (f_look, self._opw, "Menu's en balken"),
                                    (f_bed, self.mouse_cm, "Bedieningsbalk"), (f_bed, self._gw, "Zenderlijst"),
                                    (f_bed, self.start, "Opstarten"),
                                    (f_look, self.oled, "OLED-scherm"),
                                    (f_bed, self.remote_cb, "Telefoon als afstandsbediening")):
            self._section(form, before, title)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Ok).setText("Opslaan")
        bb.button(QDialogButtonBox.Cancel).setText("Annuleren")
        outer.addWidget(bb)
        self._fill_acc_combo()
        self.acc.currentIndexChanged.connect(self._acc_changed)
        self._toggle()
        # nooit hoger dan het scherm: elk tabblad scrolt zelf als het niet past
        scr = (parent.screen() if parent else QApplication.primaryScreen()).availableGeometry()
        need = max(self.tabs.widget(i).widget().sizeHint().height() for i in range(self.tabs.count())) + 130
        # Breed genoeg voor het breedste tabblad (lange vinkjes, de profielknoppen): anders liepen de
        # keuzelijsten rechts buiten beeld en kwam er een horizontale schuifbalk.
        need_w = (max(self.tabs.widget(i).widget().sizeHint().width() for i in range(self.tabs.count()))
                  + self.tabs.nav.width() + 60)
        self.resize(min(max(900, need_w), scr.width() - 80), min(need, int(scr.height() * 0.85)))

    @staticmethod
    def _section(form, before, title):
        """Kopje boven de regel met widget `before`."""
        row = form.getWidgetPosition(before)[0]
        if row < 0:
            return
        lab = QLabel(title.upper())
        lab.setObjectName("SetHead")
        form.insertRow(row, lab)

    def _remote_link(self):
        if not self._remote_token:
            import secrets
            self._remote_token = secrets.token_hex(4)
        import remote
        return f"http://{remote.lan_ip()}:{remote.PORT}/?k={self._remote_token}"

    def _remote_firewall(self):
        import remote
        if remote.open_firewall():
            QMessageBox.information(self, "Afstandsbediening",
                                    "Kies 'Ja' in het venster van Windows. Daarna mag je telefoon ZoomTV bereiken.\n\n"
                                    "Laad de pagina op je telefoon daarna opnieuw.")
        else:
            QMessageBox.warning(self, "Afstandsbediening", "Dat kan alleen op Windows.")

    def _remote_test(self):
        import remote
        main = self.parent()
        if not self.remote_cb.isChecked() or getattr(main, "remote", None) is None:
            QMessageBox.information(self, "Afstandsbediening", "Zet de afstandsbediening eerst aan en klik op Opslaan.")
            return
        ok, err = remote.self_test(main.remote.token)
        ips = remote.all_ips()
        extra = ("\n\nAndere adressen van deze pc: " + ", ".join(i for i in ips if i != remote.lan_ip())) \
            if len(ips) > 1 else ""
        if ok:
            QMessageBox.information(self, "Afstandsbediening",
                                    f"ZoomTV reageert op {remote.lan_ip()}:{remote.PORT}.\n\n"
                                    "Blijft je telefoon toch zwart of laden?\n"
                                    "• Zit je telefoon op dezelfde wifi (niet 4G/5G, niet een gastnetwerk)?\n"
                                    "• Klik op 'Windows Firewall toestaan…'.\n"
                                    "• Typ het adres precies over, met http:// en de code erachter." + extra)
        else:
            QMessageBox.warning(self, "Afstandsbediening", f"ZoomTV reageert niet op het netwerkadres:\n{err}" + extra)

    def _show_remote_url(self):
        on = self.remote_cb.isChecked()
        self.remote_url.setText(self._remote_link() + ("" if on else "   (werkt na aanzetten en Opslaan)")
                                if on or self._remote_token else "Zet het vinkje aan om een adres te krijgen.")

    def _test_opensubs(self):
        import opensubs
        from PySide6.QtWidgets import QApplication
        c = opensubs.Client(getattr(self.parent(), "APP_VERSION", "7"))
        c.configure(self.os_key.text().strip(), self.os_user.text().strip(), self.os_pass.text())
        self.os_result.setText("Bezig…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            c.token = None
            c.login()
            u = getattr(c, "user_info", {}) or {}
            left = u.get("remaining_downloads", u.get("allowed_downloads"))
            self.os_result.setText("✓ Gelukt" + (f": je kunt vandaag nog {left} ondertitel(s) downloaden." if left is not None else "."))
        except opensubs.OsError as e:
            self.os_result.setText("⚠ " + str(e))
        finally:
            QApplication.restoreOverrideCursor()

    def _page(self, title):
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 14, 14, 14)
        form.setVerticalSpacing(10)
        sa.setWidget(w)
        self.tabs.addTab(sa, title)
        return form

    # ---------------------------------------------------------- accounts
    def _fill_acc_combo(self):
        self.acc.blockSignals(True)
        self.acc.clear()
        for a in self.accounts:
            self.acc.addItem(("● " if a is self.active_obj else "   ") + a.get("name", "Account"))
        self.acc.setCurrentIndex(self.acc_idx)
        self.acc.blockSignals(False)

    def _form_account(self):
        return dict(source="xtream" if self.source.currentIndex() == 1 else "m3u",
                    xt_server=self.xt_server.text().strip(), xt_user=self.xt_user.text().strip(),
                    xt_pass=self.xt_pass.text().strip(), xt_format=self.xt_fmt.currentText(),
                    playlist=self.playlist.text().strip(), epg=self.epg.text().strip(),
                    epg_extra=self.epg_extra.text().strip(), user_agent=self.ua.text().strip())

    def _show_account(self, a):
        self.source.setCurrentIndex(1 if a.get("source") == "xtream" else 0)
        self.playlist.setText(a.get("playlist", ""))
        self.xt_server.setText(a.get("xt_server", ""))
        self.xt_user.setText(a.get("xt_user", ""))
        self.xt_pass.setText(a.get("xt_pass", ""))
        self.xt_fmt.setCurrentText(a.get("xt_format") or "auto")
        self.epg.setText(a.get("epg", ""))
        self.epg_extra.setText(a.get("epg_extra", ""))
        self.ua.setText(a.get("user_agent", ""))
        self._toggle()

    def _acc_changed(self, i):
        if i < 0:
            return
        if 0 <= self.acc_idx < len(self.accounts):
            self.accounts[self.acc_idx].update(self._form_account())
        self.acc_idx = i
        self._show_account(self.accounts[i])

    def _acc_new(self):
        name, ok = QInputDialog.getText(self, "Nieuw account", "Naam (bijv. 'Provider 2' of 'Reserve'):",
                                        text=f"Account {len(self.accounts) + 1}")
        if not ok:
            return
        self.accounts[self.acc_idx].update(self._form_account())
        a = {k: DEFAULTS[k] for k in ACCOUNT_KEYS}
        a.update(source="xtream", name=name.strip() or f"Account {len(self.accounts) + 1}")
        self.accounts.append(a)
        self.acc_idx = len(self.accounts) - 1
        self._fill_acc_combo()
        self._show_account(a)
        self.xt_server.setFocus()

    def _acc_rename(self):
        a = self.accounts[self.acc_idx]
        name, ok = QInputDialog.getText(self, "Naam wijzigen", "Naam:", text=a.get("name", ""))
        if ok and name.strip():
            a["name"] = name.strip()
            self._fill_acc_combo()

    def _acc_delete(self):
        if len(self.accounts) <= 1:
            QMessageBox.information(self, "Account", "Je hebt minstens één account nodig.")
            return
        a = self.accounts[self.acc_idx]
        if QMessageBox.question(self, "Account verwijderen",
                                f"'{a.get('name')}' verwijderen?\nFavorieten en kijkgeschiedenis van dit account gaan verloren.") \
                != QMessageBox.Yes:
            return
        del self.accounts[self.acc_idx]
        self.acc_idx = min(self.acc_idx, len(self.accounts) - 1)
        self._fill_acc_combo()
        self._show_account(self.accounts[self.acc_idx])

    def account_result(self):
        """(lijst met accounts, gekozen index, index van het account dat actief wás of None als dat verwijderd is)"""
        self.accounts[self.acc_idx].update(self._form_account())
        for a in self.accounts:
            if not a.get("name"):
                a["name"] = guess_account_name(a)
        old = next((i for i, a in enumerate(self.accounts) if a is self.active_obj), None)
        return self.accounts, self.acc_idx, old

    def _toggle(self):
        xt = self.source.currentIndex() == 1
        self.form.setRowVisible(self.pl_row, not xt)
        for _, w in self.xt_rows:
            self.form.setRowVisible(w, xt)

    def _test_xtream(self):
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            x = core.Xtream(self.xt_server.text(), self.xt_user.text(), self.xt_pass.text(),
                            self.ua.text().strip() or None)
            x.login()
            msg = "Verbonden. " + x.account_summary()
            ok = True
        except Exception as e:
            msg, ok = f"Mislukt: {e}", False
        finally:
            QApplication.restoreOverrideCursor()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Xtream", msg)

    def _with_browse(self, edit, filt):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(edit)
        b = QPushButton("Bladeren…")
        b.clicked.connect(lambda: self._browse(edit, filt))
        h.addWidget(b)
        return w

    def _browse(self, edit, filt):
        p, _ = QFileDialog.getOpenFileName(self, "Kies bestand", "", filt)
        if p:
            edit.setText(p)

    def values(self):
        return dict(media_dirs=[self.media_list.item(i).text() for i in range(self.media_list.count())],
                    tmdb_key=self.tmdb_key.text().strip(),
                    source="xtream" if self.source.currentIndex() == 1 else "m3u",
                    xt_server=self.xt_server.text().strip(), xt_user=self.xt_user.text().strip(),
                    xt_pass=self.xt_pass.text().strip(), xt_format=self.xt_fmt.currentText(),
                    playlist=self.playlist.text().strip(), epg=self.epg.text().strip(),
                    epg_extra=self.epg_extra.text().strip(),
                    user_agent=self.ua.text().strip(),
                    ds_renderer=self.renderer.currentData(), audio_device=self.adev.currentData() or "auto",
                    zoom_default=self.zoom.currentIndex(), refresh_mode=self.refresh.currentData() or "",
                    superzoom_strength=self.sz.value(), superzoom_crop=self.szc.value(),
                    rec_dir=self.rec_dir.text().strip(), pad_before=self.pad_b.value(), pad_after=self.pad_a.value(),
                    start_mode=self.start.currentData(), resume_last=self.resume.isChecked(),
                    start_tv_first=self.tvfirst.isChecked(), live_layout=self.live_lay.currentData(), ui_scale=float(self.ui_scale.currentData()),
                    preview_controls=self.pv_ctl.isChecked(), banner_desc=self.bdesc.isChecked(), osd_opacity=self.osd_op.value() / 100.0,
                    groups_column=self.gcol.isChecked(),
                    group_sort=self.gsort.currentData(), group_first=self.gfirst.text().strip(),
                    hdr_mode="auto" if self.hdr.isChecked() else "uit",
                    oled_protect=self.oled.isChecked(), blank_after_min=self.blank_min.value(), show_logos=self.logos_cb.isChecked(), clean_names=self.clean_cb.isChecked(), update_check=self.upd_cb.isChecked(), remote_on=self.remote_cb.isChecked(), remote_token=self._remote_token, osd_opaque=self.osd_opaque.isChecked(), theme=self.theme.currentData() or "indigo",
                    mouse_cm=self.mouse_cm.value(),
                    os_user=self.os_user.text().strip(), os_pass=self.os_pass.text(), os_key=self.os_key.text().strip(),
                    bar_bottom=self.bar_bottom.isChecked(), bar_zone_cm=self.bar_zone.value(), list_zone_cm=self.list_zone.value(),
                    audio_norm=self.anorm.isChecked(), audio_night=self.anight.isChecked())
