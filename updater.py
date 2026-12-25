"""ZoomTV DS - automatisch bijwerken.

Kijkt (op de achtergrond, hooguit één keer per dag) of er op GitHub een nieuwere versie van ZoomTV DS staat.
De installers staan als 'release' in de openbare repository RELEASES_REPO (alleen de installers, niet de
code). Is er een nieuwere versie, dan verschijnt er een vraag: nu bijwerken, later, of deze versie overslaan.
Bijwerken = installer downloaden naar de tijdelijke map en stil starten; ZoomTV DS sluit dan af en start
na het installeren vanzelf opnieuw. Je instellingen (in %APPDATA%\\ZoomTV DS) blijven gewoon staan.
"""
import vangnet
import json
import os
import re
import tempfile
import threading
import time
import urllib.request

from PySide6.QtCore import QEventLoop, QObject, Signal, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

RELEASES_REPO = "remcovisr-lang/zoomtv-releases"
# latest-ds.json staat in dezelfde openbare repository als ZoomTV (die gebruikt latest.json), met de installer ernaast.
JSON_URL = f"https://raw.githubusercontent.com/{RELEASES_REPO}/main/latest-ds.json"
# Zelfde bestand via de API: die is binnen een minuut bij. Het gewone adres blijft tot ruim 5 min oud (25-12-2026: 1.4.4 stond er, ZoomTV zei
# 'bijgewerkt'). De API mag maar 60x per uur per adres; lukt het niet, dan het gewone adres.
API_URL = f"https://api.github.com/repos/{RELEASES_REPO}/contents/latest-ds.json"
CHECK_EVERY = 24 * 3600


def parse_version(v):
    """'v7.5.6' / '7.5.6' -> (7, 5, 6). Onbekend -> ()."""
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(n) for n in nums[:4])


def is_newer(remote, local):
    r, l = parse_version(remote), parse_version(local)
    return bool(r) and r > l


def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw+json", "User-Agent": "ZoomTV-DS-updater",
                                               "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_latest(timeout=15):
    """-> dict(version, notes, url, size, sha256, page) van de nieuwste versie, of None als er nog niets staat.
    Kijkt eerst via de API, daarna op het gewone adres. Lukt geen van beide: fout."""
    err = None
    for url in (API_URL, JSON_URL + f"?t={int(time.time() // 600)}"):
        try:
            j = _get_json(url, timeout)
            if j.get("version") and j.get("url"):
                return dict(version=str(j["version"]), notes=str(j.get("notes") or ""), url=j["url"],
                            size=int(j.get("size") or 0), sha256=str(j.get("sha256") or ""),
                            page=f"https://github.com/{RELEASES_REPO}")
        except Exception as e:
            vangnet.quiet()
            err = e
    if err is not None:
        raise err                   # niet 'bijgewerkt' melden als er niets te lezen viel
    return None                     # niet naar de GitHub-'releases' kijken: die zijn van het gewone ZoomTV


class _Sig(QObject):
    found = Signal(object, bool)        # info (of None), handmatig?
    failed = Signal(str, bool)
    progress = Signal(int, int)
    downloaded = Signal(str)
    dl_failed = Signal(str)


class Updater(QObject):
    def __init__(self, main, app_version, frozen):
        super().__init__(main)
        self.main, self.version, self.frozen = main, app_version, frozen
        self.sig = _Sig()
        self.sig.found.connect(self._on_found)
        self.sig.failed.connect(self._on_failed)
        self.sig.progress.connect(self._on_progress)
        self.sig.downloaded.connect(self._on_downloaded)
        self.sig.dl_failed.connect(self._on_dl_failed)
        self._busy = False
        self._dlg = None
        self._cancel = False

    # ---------------------------------------------------------------- controleren
    def check(self, manual=False):
        s = self.main.s
        if self._busy:
            return
        if not manual:
            if not s.get("update_check", True):
                return
            if time.time() - float(s.get("update_checked_at", 0) or 0) < CHECK_EVERY:
                return
        self._busy = True

        def work():
            try:
                info = fetch_latest()
                self.sig.found.emit(info, manual)
            except Exception as e:      # geen internet, repository nog leeg, GitHub druk: stil (behalve handmatig)
                self.sig.failed.emit(str(e), manual)
        threading.Thread(target=work, daemon=True, name="updatecheck").start()

    def _on_failed(self, err, manual):
        self._busy = False
        if manual:
            QMessageBox.information(self.main, "Bijwerken",
                                    f"Zoeken naar updates is niet gelukt. Controleer je internetverbinding.\n\nDetails: {err}")

    def _on_found(self, info, manual):
        self._busy = False
        s = self.main.s
        s["update_checked_at"] = time.time()
        if not info or not is_newer(info["version"], self.version):
            if manual:
                QMessageBox.information(self.main, "Bijwerken", f"ZoomTV is bijgewerkt (versie {self.version}).")
            return
        ver = info["version"].lstrip("vV")
        if not manual and s.get("update_skip") == ver:
            return
        box = QMessageBox(self.main)
        box.setWindowTitle("Nieuwe versie van ZoomTV DS")
        box.setIcon(QMessageBox.Information)
        box.setText(f"<b>ZoomTV DS {ver}</b> is beschikbaar (je hebt {self.version}).")
        if info.get("notes"):
            box.setInformativeText(info["notes"][:1200])
        now_b = box.addButton("Nu bijwerken", QMessageBox.AcceptRole)
        box.addButton("Later", QMessageBox.RejectRole)
        skip_b = box.addButton("Deze versie overslaan", QMessageBox.DestructiveRole)
        box.setDefaultButton(now_b)
        box.exec()
        if box.clickedButton() is skip_b:
            s["update_skip"] = ver
        elif box.clickedButton() is now_b:
            if not self.frozen:
                QMessageBox.information(self.main, "Bijwerken",
                                        "Bijwerken kan alleen vanuit de geïnstalleerde versie van ZoomTV DS.")
                return
            self._download(info, ver)

    # ---------------------------------------------------------------- downloaden en installeren
    def _download(self, info, ver):
        if not self.main.confirm_switch(None, "bijwerken (ZoomTV DS sluit daarna af)"):
            return
        pt = getattr(self.main, "_partner", None)
        if pt is not None and not pt.may_close():
            return
        self._cancel = False
        dlg = QProgressDialog(f"ZoomTV DS {ver} downloaden…", "Annuleren", 0, max(1, info.get("size") or 1), self.main)
        dlg.setWindowTitle("Bijwerken")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.canceled.connect(lambda: setattr(self, "_cancel", True))
        dlg.show()
        self._dlg = dlg
        path = os.path.join(tempfile.gettempdir(), f"ZoomTV-DS-Setup-{ver}.exe")

        def work():
            try:
                req = urllib.request.Request(info["url"], headers={"User-Agent": "ZoomTV-DS-updater"})
                tmp = path + ".part"
                with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                    total = int(r.headers.get("Content-Length") or info.get("size") or 0)
                    done = 0
                    while True:
                        if self._cancel:
                            raise RuntimeError("geannuleerd")
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        self.sig.progress.emit(done, total)
                if info.get("size") and os.path.getsize(tmp) != info["size"]:
                    raise RuntimeError("download onvolledig")
                if info.get("sha256"):                    # controleren dat het echt de juiste installer is
                    import hashlib
                    h = hashlib.sha256()
                    with open(tmp, "rb") as f2:
                        for blk in iter(lambda: f2.read(1 << 20), b""):
                            h.update(blk)
                    if h.hexdigest().lower() != info["sha256"].lower():
                        raise RuntimeError("controle van de download mislukt (sha256)")
                os.replace(tmp, path)
                self.sig.downloaded.emit(path)
            except Exception as e:
                self.sig.dl_failed.emit(str(e))
        threading.Thread(target=work, daemon=True, name="updatedownload").start()

    def _on_progress(self, done, total):
        if self._dlg is not None:
            if total:
                self._dlg.setMaximum(total)
            self._dlg.setValue(min(done, self._dlg.maximum()))
            self._dlg.setLabelText(f"Downloaden… {done / 1e6:.0f} van {max(done, total) / 1e6:.0f} MB")

    def _on_dl_failed(self, err):
        if self._dlg is not None:
            self._dlg.close()
            self._dlg = None
        if err != "geannuleerd":
            QMessageBox.warning(self.main, "Bijwerken", f"Downloaden is niet gelukt.\n\nDetails: {err}")

    def _on_downloaded(self, path):
        if self._dlg is not None:
            self._dlg.close()
            self._dlg = None
        import subprocess
        # eerst het speler-programma stoppen, anders is dat bestand nog in gebruik. In een eigen thread, met lopend venster:
        # madVR ruimt zijn venster op en wacht daarbij op het onze (hing 24-12 19:52 bij het bijwerken).
        pt = getattr(self.main, "_partner", None)
        if pt is not None:                           # de ZoomTV op het tweede scherm eerst dicht
            pt.close(wait=8)
            pt.other = {}
        t = threading.Thread(target=self.main.player.terminate, daemon=True, name="speler-stop")
        t.start()
        while t.is_alive():
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            t.join(0.02)
        try:
            # stil installeren; de installer sluit ZoomTV netjes af en start de nieuwe versie daarna zelf
            subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                             close_fds=True)
        except OSError as e:
            QMessageBox.warning(self.main, "Bijwerken", f"De update kon niet worden gestart.\n\nDetails: {e}")
            return
        self.main._quit_for_real = True
        self.main.close()
