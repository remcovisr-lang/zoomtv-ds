"""ZoomTV DS - vangnet: instellingen veilig bewaren (met reservekopieën), schijfruimte voor opnames, de pc wekken voor een
geplande opname, en fouten die nergens getoond worden toch één keer in het logboek zetten. Alleen standaardmodules."""
import json
import os
import re
import shutil
import sys
import threading
import time

KEEP = 7                       # zoveel dagkopieën van de instellingen bewaren
LATEST = "settings-vorige.json"
_lock = threading.Lock()
notes = []                     # wat er bij het laden gebeurde; ZoomTV schrijft dit in het logboek
restored = ""                  # datum van de teruggezette kopie (dan een melding in beeld)


# -------------------------------------------------------------------- instellingen
def _read(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict) or not d:
        raise ValueError("leeg")
    return d


def _copies(path):
    """Reservekopieën, nieuwste eerst."""
    d = os.path.join(os.path.dirname(path), "reservekopie")
    try:
        got = [os.path.join(d, n) for n in os.listdir(d) if n.startswith("settings-") and n.endswith(".json")]
        return sorted(got, key=os.path.getmtime, reverse=True)
    except OSError:
        return []


def load_json(path):
    """Instellingen lezen. Beschadigd bestand: opzij zetten en de nieuwste goede reservekopie terugzetten. None = niets."""
    global restored
    if not os.path.exists(path):
        return None                                  # eerste keer, of bewust gewist
    for n in range(8):
        try:
            return _read(path)
        except ValueError:
            break
        except OSError:                              # even in gebruik (virusscanner, back-upprogramma)
            time.sleep(0.15)
    else:
        notes.append("instellingen konden niet gelezen worden (bestand in gebruik?)")
    with _lock:
        try:
            shutil.copyfile(path, path + ".beschadigd")
        except OSError:
            pass
        for c in _copies(path):
            try:
                d = _read(c)
            except (OSError, ValueError):
                continue
            restored = time.strftime("%d-%m %H:%M", time.localtime(os.path.getmtime(c)))
            notes.append(f"instellingen waren beschadigd: reservekopie van {restored} teruggezet")
            try:
                _write(path, json.dumps(d, indent=2, ensure_ascii=False))
            except OSError:
                pass
            return d
    notes.append("instellingen waren beschadigd en er is geen reservekopie")
    return None


def _write(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())                         # echt op de schijf, anders kan stroomuitval een leeg bestand geven
    for n in range(5):
        try:
            return os.replace(tmp, path)
        except PermissionError:                      # Windows: een ander programma heeft het bestand even open
            if n == 4:
                raise
            time.sleep(0.05)


def save_json(path, data):
    text = json.dumps(data, indent=2, ensure_ascii=False)       # eerst helemaal omzetten: een fout raakt het bestand niet
    with _lock:
        try:
            if os.path.exists(path):                 # de vorige stand erbij houden: hooguit de laatste wijziging gaat verloren
                d = os.path.join(os.path.dirname(path), "reservekopie")
                os.makedirs(d, exist_ok=True)
                shutil.copyfile(path, os.path.join(d, LATEST + ".tmp"))
                os.replace(os.path.join(d, LATEST + ".tmp"), os.path.join(d, LATEST))
        except OSError:
            pass
        _write(path, text)
        try:
            _daily(path)
        except OSError:
            pass


def _daily(path):
    """Eén kopie per dag, steeds bijgewerkt (hooguit elke 10 minuten); de oudste gaan weg."""
    d = os.path.join(os.path.dirname(path), "reservekopie")
    today = os.path.join(d, time.strftime("settings-%Y%m%d.json"))
    if os.path.exists(today) and 0 <= time.time() - os.path.getmtime(today) < 600:
        return
    os.makedirs(d, exist_ok=True)
    shutil.copyfile(path, today + ".tmp")
    os.replace(today + ".tmp", today)
    for old in [c for c in _copies(path) if not c.endswith(LATEST)][KEEP:]:
        os.remove(old)


# -------------------------------------------------------------------- schijfruimte voor opnames
SPARE, LAST = 2 << 30, 500 << 20                     # hieronder waarschuwen / de opname netjes stoppen


def free(path):
    """Vrije ruimte in bytes op de schijf van dit pad (None = onbekend)."""
    p = os.path.abspath(path or ".")
    while p and not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            return None
        p = up
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def expected(seconds, name=""):
    """Ruwe schatting van de grootte: 8 Mbit/s, 4K-zenders 25 Mbit/s."""
    return int(max(0, seconds) * (25e6 if re.search(r"\b(4K|UHD|2160)", name, re.I) else 8e6) / 8)


def space_warning(path, seconds, name=""):
    """Tekst als een opname van deze lengte waarschijnlijk niet past, anders ''."""
    f = free(path)
    if f is None or f - SPARE >= expected(seconds, name):
        return ""
    return f"Mogelijk te weinig schijfruimte voor deze opname ({gb(f)} vrij)"


def gb(n):
    return f"{n / (1 << 30):.1f} GB".replace(".", ",")


# -------------------------------------------------------------------- de pc wekken
class WakeTimer:
    """Windows vragen de pc op een tijdstip uit de slaapstand te halen (werkt zolang ZoomTV draait; niet als hij uit staat)."""

    def __init__(self):
        self.at, self.h, self.ok = None, None, False

    def set(self, at):
        """at = tijdstip (time.time()) of None. -> True als er iets veranderde."""
        at = int(at) if at else None
        if at == self.at:
            return False
        self.at = at
        if sys.platform != "win32":
            return True
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateWaitableTimerW.restype, k.CreateWaitableTimerW.argtypes = w.HANDLE, [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
        k.SetWaitableTimer.argtypes = [w.HANDLE, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, w.BOOL]
        k.CancelWaitableTimer.argtypes = [w.HANDLE]
        if self.h is None:
            self.h = k.CreateWaitableTimerW(None, True, None)
        if not self.h:
            self.ok = False
            return True
        if at is None:
            k.CancelWaitableTimer(self.h)
            self.ok = True
            return True
        due = ctypes.c_longlong(at * 10_000_000 + 116_444_736_000_000_000)      # UTC, in stappen van 100 ns sinds 1601
        ctypes.set_last_error(0)
        good = k.SetWaitableTimer(self.h, ctypes.byref(due), 0, None, None, True)
        self.ok = bool(good) and ctypes.get_last_error() != 50                  # 50: deze pc kan niet uit slaap gewekt worden
        return True


# -------------------------------------------------------------------- stille fouten
_seen, note = set(), None      # note(tekst): schrijft in het logboek (ZoomTV vult dit in)


def quiet():
    """In een 'except' die verder niets doet: de fout één keer per plek in het logboek. Adressen worden weggelaten."""
    try:
        _t, e, tb = sys.exc_info()
        if e is None or note is None or isinstance(e, FileNotFoundError):     # ontbrekend bestand: gewoon nog niet gemaakt
            return
        code = tb.tb_frame.f_code
        key = (code.co_filename, tb.tb_lineno, type(e).__name__)
        if key in _seen or len(_seen) > 200:
            return
        _seen.add(key)
        text = re.sub(r"\S+://\S+", "(adres)", str(e))[:160]
        note(f"stil: {os.path.basename(code.co_filename)}:{tb.tb_lineno} {code.co_name}: {type(e).__name__}: {text}")
    except Exception:
        pass
