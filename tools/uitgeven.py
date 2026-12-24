"""Installer van ZoomTV DS op de openbare pagina zetten (door Claude gebruikt, in de cloud).
python3 tools/uitgeven.py <map zoomtv-releases> <installer.exe> <sha256 van de pc> "<wat is er nieuw>"
Laat de bestanden van het gewone ZoomTV staan en controleert na afloop beide downloads."""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

rel, exe, want, notes = sys.argv[1:5]
RAW = "https://raw.githubusercontent.com/remcovisr-lang/zoomtv-releases/main/"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def git(*a):
    return subprocess.run(["git", *a], cwd=rel, check=True, capture_output=True, text=True).stdout


name = os.path.basename(exe)
ver = re.fullmatch(r"ZoomTV-DS-Setup-([\d.]+)\.exe", name)[1]
data = open(exe, "rb").read()
assert sha(data) == want, "installer is niet hetzelfde als op de pc"
z = json.load(open(os.path.join(rel, "latest.json"), encoding="utf-8"))
assert sha(open(os.path.join(rel, os.path.basename(z["url"])), "rb").read()) == z["sha256"], "installer van ZoomTV klopt niet"
for f in glob.glob(os.path.join(rel, "ZoomTV-DS-Setup-*.exe")):
    os.remove(f)
shutil.copy(exe, os.path.join(rel, name))
with open(os.path.join(rel, "latest-ds.json"), "w", encoding="utf-8") as f:
    json.dump({"version": ver, "notes": notes, "url": RAW + name, "size": len(data), "sha256": want}, f, indent=2, ensure_ascii=False)
git("checkout", "-q", "--orphan", "uitgave")
git("add", "-A")
git("commit", "-qm", f"ZoomTV {z['version']} en ZoomTV DS {ver}")
git("branch", "-D", "nieuw")
git("branch", "-m", "nieuw")
git("push", "-qf", "origin", "nieuw:main")
for _ in range(25):                                  # GitHub houdt de oude latest-ds.json tot 5 minuten vast
    got = json.load(urllib.request.urlopen(RAW + f"latest-ds.json?t={time.time()}"))
    if got["version"] == ver:
        break
    time.sleep(15)
print("openbare versie:", got["version"], "| DS goed:", sha(urllib.request.urlopen(got["url"]).read()) == want,
      "| ZoomTV goed:", sha(urllib.request.urlopen(z["url"]).read()) == z["sha256"])
