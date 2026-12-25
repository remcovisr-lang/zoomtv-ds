"""ZoomTV - back-up maken en terugzetten: accounts, favorieten, groepen, indeling, opnamelijst, herinneringen
en alle instellingen in één .zip-bestand."""
import vangnet
import copy
import datetime as dt
import json
import os
import subprocess
import sys
import zipfile

from PySide6.QtWidgets import QFileDialog, QMessageBox, QApplication

from config import save_settings, DEFAULTS

MEMBER = "zoomtv_instellingen.json"


def _strip_passwords(s):
    s = copy.deepcopy(s)
    s["xt_pass"] = ""
    for a in s.get("accounts") or []:
        a["xt_pass"] = ""
    return s


def make_backup(main):
    name = f"ZoomTV-backup-{dt.datetime.now():%Y-%m-%d}.zip"
    start = os.path.join(os.path.expanduser("~"), "Documents", name)
    path, _ = QFileDialog.getSaveFileName(main, "Back-up opslaan", start, "ZoomTV-back-up (*.zip)")
    if not path:
        return
    ans = QMessageBox.question(
        main, "Back-up maken",
        "Wil je de wachtwoorden van je accounts meenemen in de back-up?\n\nKies Ja als je de back-up op een nieuwe pc wilt gebruiken. De wachtwoorden zijn leesbaar in het bestand, dus bewaar het veilig.\nKies Nee om de wachtwoorden na het herstellen opnieuw in te vullen.",
        QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
    if ans == QMessageBox.Cancel:
        return
    data = copy.deepcopy(main.s) if ans == QMessageBox.Yes else _strip_passwords(main.s)
    # het actieve account staat ook los in de instellingen: houd de lijst bij
    try:
        accs = data.get("accounts") or []
        i = int(data.get("account", 0) or 0)
        if accs and 0 <= i < len(accs):
            for k in ("source", "xt_server", "xt_user", "xt_pass", "xt_format", "playlist", "epg", "user_agent"):
                accs[i][k] = data.get(k, accs[i].get(k))
    except Exception:
        vangnet.quiet()
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MEMBER, json.dumps(data, indent=2, ensure_ascii=False))
            z.writestr("LEESMIJ.txt",
                       f"ZoomTV-back-up van {dt.datetime.now():%d-%m-%Y %H:%M}, versie {getattr(main, 'APP_VERSION', '?')}.\n"
                       "Terugzetten: ZoomTV > Account en zenders > Back-up herstellen…\n"
                       + ("Let op: bevat wachtwoorden.\n" if ans == QMessageBox.Yes else ""))
    except OSError as e:
        QMessageBox.warning(main, "Back-up", f"De back-up kon niet worden opgeslagen.\n\nDetails: {e}")
        return
    QMessageBox.information(main, "Back-up", f"Back-up opgeslagen:\n{path}")


def restore_backup(main):
    path, _ = QFileDialog.getOpenFileName(main, "Back-up terugzetten", os.path.join(os.path.expanduser("~"), "Documents"),
                                          "ZoomTV-back-up (*.zip)")
    if not path:
        return
    try:
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read(MEMBER).decode("utf-8"))
    except Exception as e:
        QMessageBox.warning(main, "Back-up", "Dit bestand is geen geldige back-up van ZoomTV.")
        return
    accs = data.get("accounts") or []
    favs = len(data.get("favorites") or [])
    if QMessageBox.question(
            main, "Back-up terugzetten",
            f"Terugzetten: {len(accs) or 1} account(s), {favs} favorieten, opnamelijst, indeling en alle instellingen.\n"
            "Je huidige instellingen worden vervangen. Doorgaan?") != QMessageBox.Yes:
        return
    # wachtwoorden die in de back-up leeg zijn: van hetzelfde account op deze pc overnemen
    known = {(a.get("xt_server"), a.get("xt_user")): a.get("xt_pass") for a in (main.s.get("accounts") or [])}
    known[(main.s.get("xt_server"), main.s.get("xt_user"))] = main.s.get("xt_pass")
    for a in accs:
        if not a.get("xt_pass"):
            a["xt_pass"] = known.get((a.get("xt_server"), a.get("xt_user")), "") or ""
    if not data.get("xt_pass"):
        data["xt_pass"] = known.get((data.get("xt_server"), data.get("xt_user")), "") or ""
    new = dict(DEFAULTS)
    new.update(data)
    try:
        save_settings(new)
    except OSError as e:
        QMessageBox.warning(main, "Back-up", f"De back-up kon niet worden hersteld.\n\nDetails: {e}")
        return
    main._restored = True          # bij afsluiten de teruggezette instellingen niet overschrijven
    if QMessageBox.question(main, "Back-up hersteld",
                            "De back-up is hersteld. Wil je ZoomTV nu opnieuw starten?") == QMessageBox.Yes:
        restart(main)


def restart(main):
    args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(sys.argv[0])]
    env = dict(os.environ)
    if env.pop("ZOOMTV_OWN_SCALE", None):        # eigen 'grootte van de bediening' niet doorgeven: de nieuwe
        env.pop("QT_SCALE_FACTOR", None)          # ZoomTV leest de (gewijzigde) instelling zelf opnieuw in
    try:
        subprocess.Popen(args, close_fds=True, env=env)
    except OSError:
        pass
    main.close()
    QApplication.quit()
