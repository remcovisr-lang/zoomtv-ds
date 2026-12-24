"""ZoomTV - kernlogica zonder GUI: M3U-playlist en XMLTV-EPG inlezen."""
import datetime as dt
import gzip
import io
import os
import re
import time
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from dataclasses import dataclass

DEFAULT_UA = "VLC/3.0.21 LibVLC/3.0.21"
ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')


@dataclass
class Channel:
    name: str
    url: str
    group: str = ""
    tvg_id: str = ""
    tvg_name: str = ""
    logo: str = ""
    user_agent: str = ""
    referrer: str = ""
    number: int = 0
    stream_id: object = None   # alleen bij Xtream
    archive_days: int = 0      # >0: provider bewaart uitzendingen (terugkijken)
    raw_name: str = ""         # naam zoals de provider hem levert (vóór opschonen)
    tag: str = ""              # kwaliteitslabel uit de naam, bv. '1080p', 'HEVC', '4K'
    event_ts: float = 0.0      # eventzender: begintijd (uit de naam gehaald), anders 0


# ------------------------------------------------------------------ nette zendernamen
# Providers zetten vaak een landcode vóór de naam ('NL: NPO 1', '|NL| RTL 4', '[UK] BBC One') en
# kwaliteit in superschrift erachter ('NPO 1 ¹⁰⁸⁰ᵖ', 'ESPN 1 ʰᵉᵛᶜ'). Voor de weergave halen we dat weg;
# de oorspronkelijke naam blijft bewaard (raw_name) en telt mee voor het koppelen aan de tv-gids.
_PREFIX_RE = re.compile(r"^\s*(?:[\[|(]\s*([A-Z]{2,3})\s*[\]|)]\s*[:|\-–]?|([A-Z]{2,3})\s*[:|\-–])\s+")
_BRANDS = {"BBC", "CNN", "HBO", "RTL", "SBS", "NPO", "TLC", "MTV", "CBS", "NBC", "ABC", "FOX", "AMC", "BET",
           "TNT", "TV", "AT5", "VTM", "VRT", "ZDF", "ARD", "SKY", "DAZN", "TF1", "BT"}


def _is_small(ch):
    import unicodedata
    dec = unicodedata.decomposition(ch)
    return dec.startswith(("<super>", "<sub>", "<small>")) or (unicodedata.category(ch) == "Lm" and ord(ch) > 0x2AF)


def tidy_name(raw):
    """'NL: NPO 1 ¹⁰⁸⁰ᵖ' -> ('NPO 1', '1080p'). Laat de naam staan als er na opschonen niets overblijft."""
    import unicodedata
    name, tags, run = [], [], []
    for ch in raw or "":
        if _is_small(ch):
            run.append(ch)
            continue
        if run:
            tags.append(unicodedata.normalize("NFKC", "".join(run)))
            run = []
        name.append(ch)
    if run:
        tags.append(unicodedata.normalize("NFKC", "".join(run)))
    out = re.sub(r"\s{2,}", " ", "".join(name)).strip(" -–|")
    m = _PREFIX_RE.match(out)
    if m and (m.group(1) or m.group(2)) not in _BRANDS and out[m.end():].strip():
        out = out[m.end():].strip()
    tag = " ".join(t.strip() for t in tags if t.strip())
    tag = re.sub(r"(?i)\b(\d{3,4})P\b", r"\1p", tag.upper()) if tag else ""
    return (out or (raw or "").strip()), tag


# ------------------------------------------------------------------ eventzenders
# Sport-/eventkanalen hebben de begintijd in de naam, in allerlei vormen:
#   'Nr.: 2 - 13:25: PDC Darts WK'                      'NHL 1: 2026-12-13 19:00 - Bruins vs. Hurricanes'
#   '2026-12-13 15:00: Extra Event: 03: Bournemouth at Arsenal'   '18:00 Glory Collision PPV'
#   'ESPN Plus 2: 13-12-2026 14:00 PDC World Darts'      '2026-08-08 20:25: DAZN nr. 3 - Westerlo - Union SG'
# Daar maken we 'titel' + begintijd van; de tijd toont de lijst als label ('13:25', 'ma 15-12 19:00').
_EV_DATE = r"(?:(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})-(\d{1,2})-(\d{4}))"
_EV_TIME = r"(\d{1,2}):(\d{2})"
_EV_PATTERNS = [
    # 'Nr.: 2 - 13:25: titel'
    re.compile(r"^\s*Nr\.?\s*:?\s*\d+\s*[-–]\s*" + _EV_TIME + r"\s*[:\-–]\s*(?P<title>.+)$", re.I),
    # 'NHL 1: 2026-12-13 19:00 - titel'  /  'ESPN Plus 2: 13-12-2026 14:00 titel'
    re.compile(r"^\s*(?P<pre>[^:]{2,30}?)\s*:\s*" + _EV_DATE + r"\s+" + _EV_TIME + r"\s*[:\-–]?\s*(?P<title>.+)$"),
    # '2026-12-13 15:00: [Extra Event: 03: | DAZN nr. 3 - | NFL Gamepass 16:] titel'
    re.compile(r"^\s*" + _EV_DATE + r"\s+" + _EV_TIME + r"\s*[:\-–]?\s*(?P<title>.+)$"),
    # '18:00 titel' (alleen tijd vooraan)
    re.compile(r"^\s*" + _EV_TIME + r"\s+(?P<title>[A-Za-z].+)$"),
]
_EV_FEED = re.compile(r"^(?:Extra Event|DAZN nr\.?|NFL Gamepass|Event|Feed)\s*:?\s*\d*\s*[:\-–]\s*", re.I)


def parse_event(name, now=None):
    """'Nr.: 2 - 13:25: PDC Darts' -> ('PDC Darts', begintijd als timestamp). Geen event: (name, 0)."""
    import datetime as _dt
    for k, rx in enumerate(_EV_PATTERNS):
        m = rx.match(name or "")
        if not m:
            continue
        g = [x for x in m.groups()]
        nums = [x for x in g if x is not None and x.isdigit()]
        try:
            if k == 0 or k == 3:
                hh, mm = int(nums[0]), int(nums[1])
                d = (now or _dt.datetime.now()).date()
            else:
                y1, mo1, d1, d2, mo2, y2 = m.group(*range(2 if k == 1 else 1, 8 if k == 1 else 7))
                if y1:
                    d = _dt.date(int(y1), int(mo1), int(d1))
                else:
                    d = _dt.date(int(y2), int(mo2), int(d2))
                hh = int(m.group(8 if k == 1 else 7))
                mm = int(m.group(9 if k == 1 else 8))
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                continue
            ts = _dt.datetime.combine(d, _dt.time(hh, mm)).timestamp()
        except (ValueError, IndexError, TypeError):
            continue
        title = _EV_FEED.sub("", m.group("title").strip(" :-–")).strip(" :-–") or name
        pre = (m.groupdict().get("pre") or "").strip()
        if pre and not title.lower().startswith(pre.lower()):
            title = f"{pre} · {title}"
        return title, ts
    return name, 0.0


def event_label(ts, now=None):
    """Regel bij een eventzender: 'begint om 19:00', 'begint morgen 00:00', 'begint ma 15-12 19:00',
    'begonnen om 13:25' of 'afgelopen'. Geen event: ''."""
    import datetime as _dt
    if not ts:
        return ""
    now = now or _dt.datetime.now()
    t = _dt.datetime.fromtimestamp(ts)
    if t <= now:
        return "begonnen om " + f"{t:%H:%M}" if now - t < _dt.timedelta(hours=6) else "afgelopen"
    days = (t.date() - now.date()).days
    if days == 0:
        return f"begint om {t:%H:%M}"
    if days == 1:
        return f"begint morgen {t:%H:%M}"
    dagen = ["ma", "di", "wo", "do", "vr", "za", "zo"]
    return f"begint {dagen[t.weekday()]} {t:%d-%m} {t:%H:%M}"


def event_over(ts, now=None):
    """Is dit event (waarschijnlijk) voorbij? (begonnen > 6 uur geleden)"""
    import time as _t
    return bool(ts) and (now or _t.time()) - ts > 6 * 3600


def tidy_names(chans, on=True):
    """Zendernamen opschonen (on=True) of terugzetten naar de providernaam (on=False). Mag vaker."""
    for c in chans:
        raw = getattr(c, "raw_name", "") or c.name
        if not getattr(c, "raw_name", ""):
            c.raw_name = raw
            if not c.tvg_name:
                c.tvg_name = raw           # gids-koppeling op de oude naam blijft werken
        if on:
            c.name, c.tag = tidy_name(raw)
            c.name, c.event_ts = parse_event(c.name)
        else:
            c.name, c.tag, c.event_ts = raw, "", 0.0
    return chans


def fetch(src, user_agent=None, timeout=60):
    """Haal een bestand of URL op; pakt .gz automatisch uit."""
    src = src.strip().strip('"')
    if re.match(r"^https?://", src, re.I):
        req = urllib.request.Request(src, headers={"User-Agent": user_agent or DEFAULT_UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    else:
        with open(os.path.expanduser(src), "rb") as f:
            data = f.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


def probe_url(url, user_agent=None, timeout=10):
    """Korte controle: wat zegt de server over dit adres? -> (statuscode, uitleg in gewone taal)."""
    req = urllib.request.Request(url, headers={"User-Agent": user_agent or DEFAULT_UA, "Range": "bytes=0-1023"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, "De server stuurt de film wel."
    except urllib.error.HTTPError as e:
        why = {401: "De server weigert toegang (fout 401).",
               403: "De server weigert toegang (fout 403). Mogelijk staan er te veel verbindingen open op je account.",
               404: "De provider heeft deze titel niet (meer) op de server staan (fout 404).",
               410: "De provider heeft deze titel verwijderd (fout 410).",
               451: "Deze titel is bij je provider niet beschikbaar (fout 451)."}.get(e.code, f"De server antwoordt met fout {e.code}.")
        return e.code, why
    except Exception as e:
        return 0, f"Geen verbinding met de server ({type(e).__name__})."


def decode(data):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", "replace")


def parse_m3u(text):
    """Geeft (zenders, header-attributen) terug."""
    channels, header = [], {}
    pending, opts, group_ext = None, {}, ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        up = line.upper()
        if up.startswith("#EXTM3U"):
            header.update({k.lower(): v for k, v in ATTR_RE.findall(line)})
            continue
        if up.startswith("#EXTINF"):
            body = line[line.find(":") + 1:]
            attrs = {k.lower(): v for k, v in ATTR_RE.findall(body)}
            rest = ATTR_RE.sub("", body)
            comma = rest.find(",")
            name = rest[comma + 1:].strip() if comma >= 0 else ""
            pending = dict(
                name=name or attrs.get("tvg-name", "") or "Zender",
                group=attrs.get("group-title", ""),
                tvg_id=attrs.get("tvg-id", ""),
                tvg_name=attrs.get("tvg-name", ""),
                logo=attrs.get("tvg-logo", ""),
            )
            continue
        if up.startswith("#EXTGRP:"):
            group_ext = line[8:].strip()
            continue
        if up.startswith("#EXTVLCOPT:"):
            k, _, v = line[11:].partition("=")
            k = k.strip().lower()
            if k == "http-user-agent":
                opts["user_agent"] = v.strip()
            elif k in ("http-referrer", "http-referer"):
                opts["referrer"] = v.strip()
            continue
        if line.startswith("#"):
            continue
        # Dit is een stream-URL
        info = pending or dict(name=line.rsplit("/", 1)[-1], group="", tvg_id="", tvg_name="", logo="")
        if not info["group"] and group_ext:
            info["group"] = group_ext
        url = line
        if "|" in url:  # Kodi-stijl: url|User-Agent=...&Referer=...
            url, _, extra = url.partition("|")
            for part in extra.split("&"):
                k, _, v = part.partition("=")
                kl = k.strip().lower()
                if kl == "user-agent":
                    opts.setdefault("user_agent", urllib.parse.unquote(v))
                elif kl in ("referer", "referrer"):
                    opts.setdefault("referrer", urllib.parse.unquote(v))
        channels.append(Channel(url=url, number=len(channels) + 1, **info, **opts))
        pending, opts, group_ext = None, {}, ""
    return channels, header


def load_playlist(src, user_agent=None):
    return parse_m3u(decode(fetch(src, user_agent)))


# ---------------------------------------------------------------- EPG

def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _norm_loose(s):
    n = _norm(s)
    return re.sub(r"(uhd|fhd|hd|sd|4k|hevc|h265)$", "", n) or n


_TZ_CACHE = {}


def parse_xmltv_time(s):
    """'20261203193000 +0100' -> datetime met tijdzone. Zonder strptime: dat is hier ~5× sneller
    (strptime doet bij elke aanroep taal-/importcontroles; bij 60.000 programma's scheelt dat seconden)."""
    s = s.strip()
    if len(s) < 14 or not s[:14].isdigit():
        raise ValueError(f"onbekende tijd: {s!r}")
    t = dt.datetime(int(s[0:4]), int(s[4:6]), int(s[6:8]), int(s[8:10]), int(s[10:12]), int(s[12:14]))
    rest = s[14:].strip()
    key = rest[:5] if len(rest) >= 5 and rest[0] in "+-" else ""
    tz = _TZ_CACHE.get(key)
    if tz is None:
        if key:
            off = dt.timedelta(hours=int(key[1:3]), minutes=int(key[3:5]))
            tz = dt.timezone(-off if key[0] == "-" else off)
        else:
            tz = dt.timezone.utc
        _TZ_CACHE[key] = tz
    return t.replace(tzinfo=tz)


class _CleanReader:
    """Leest een XMLTV-bestand in stukjes en repareert onderweg losse '&'-tekens en verboden stuurtekens."""
    BAD_AMP = re.compile(rb"&(?!(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);)")
    CTRL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")

    def __init__(self, data):
        self.src = io.BytesIO(data)
        self.carry = b""

    def read(self, n=-1):
        chunk = self.src.read(n if n and n > 0 else -1)
        buf = self.carry + chunk
        self.carry = b""
        if chunk:                        # laatste '&' kan een half entiteit zijn: bewaren voor het volgende stuk
            amp = buf.rfind(b"&", max(0, len(buf) - 12))
            if amp >= 0:
                buf, self.carry = buf[:amp], buf[amp:]
        if not buf and self.carry:
            buf, self.carry = self.carry, b""
        return self.CTRL.sub(b"", self.BAD_AMP.sub(b"&amp;", buf))


class Epg:
    partial_error = ""

    def __init__(self):
        self.progs = {}   # channel-id -> [(start, stop, titel, omschrijving)]
        self.names = {}   # genormaliseerde naam -> channel-id
        self.loose = {}
        self.display = {} # channel-id -> naam zoals in de gids (voor 'Gids koppelen')
        self.manual = {}  # zender-URL -> channel-id: zelf gekoppeld (gaat voor alles)

    @classmethod
    def from_bytes(cls, data, hours_back=72, hours_ahead=7 * 24 + 6):   # 7 dagen vooruit (opnames plannen)
        """XMLTV inlezen. Soepel: een fout in het bestand (los '&'-teken, half bestand, Cloudflare-stukjes in
        een titel) laat niet alles mislukken: eerst opschonen en opnieuw, anders bewaren wat al binnen is.
        Sommige servers plakken meerdere gidsen achter elkaar in één bestand ('junk after document element'):
        die worden los ingelezen en samengevoegd."""
        e = cls()
        errors, first_err = [], None
        for doc in cls._split_docs(data):
            try:
                part = cls._parse(doc, hours_back, hours_ahead)
            except ET.ParseError as first:
                first_err = first_err or first
                try:                    # opgeschoond opnieuw (stukje voor stukje: geen kopie, venster blijft vlot)
                    part = cls._parse(doc, hours_back, hours_ahead, clean=True)
                except ET.ParseError:
                    part = cls._parse(doc, hours_back, hours_ahead, partial=True, clean=True)
                    errors.append(str(first))
            e._merge(part)
        if not e.progs and first_err is not None:
            raise first_err
        for lst in e.progs.values():
            lst.sort(key=lambda p: p[0])
        if errors:
            e.partial_error = "; ".join(errors[:3])
        return e

    @staticmethod
    def _split_docs(data):
        """Eén bestand met meerdere <tv>...</tv>-gidsen achter elkaar: in losse stukken knippen."""
        ends = [m.end() for m in re.finditer(rb"</tv\s*>", data)]
        if len(ends) <= 1 and (not ends or not data[ends[0]:].strip()):
            return [data]                       # gewoon één gids (het gewone geval: niets kopiëren)
        parts, start = [], 0
        for end in ends + [len(data)]:
            p = data[start:end].lstrip()
            if p.startswith(b"\xef\xbb\xbf"):
                p = p[3:]
            if b"<tv" in p[:4096] or b"<programme" in p[:65536]:
                parts.append(p)
            start = end
        return parts or [data]

    def merge_extra(self, other):
        """Tweede gidsbron: alleen zenders toevoegen die deze gids nog niet heeft (de eigen gids gaat voor)."""
        for k, v in other.names.items():
            self.names.setdefault(k, v)
        for k, v in other.loose.items():
            self.loose.setdefault(k, v)
        for k, v in getattr(other, "display", {}).items():
            self.__dict__.setdefault("display", {}).setdefault(k, v)
        added = 0
        for cid, lst in other.progs.items():
            if cid not in self.progs:
                self.progs[cid] = lst
                added += 1
        return added

    def channel_choices(self):
        """[(naam, channel-id)] van alle gidszenders met programma's, op naam gesorteerd."""
        disp = getattr(self, "display", {}) or {}
        return sorted(((disp.get(cid) or cid, cid) for cid in self.progs), key=lambda x: x[0].lower())

    def _merge(self, other):
        for k, v in getattr(other, "display", {}).items():
            self.__dict__.setdefault("display", {}).setdefault(k, v)
        for k, v in other.names.items():
            self.names.setdefault(k, v)
        for k, v in other.loose.items():
            self.loose.setdefault(k, v)
        for cid, lst in other.progs.items():
            have = self.progs.get(cid)
            if have is None:
                self.progs[cid] = lst
            else:                                # zelfde zender in twee gidsen: dubbele uitzendingen overslaan
                seen = {p[0] for p in have}
                have.extend(p for p in lst if p[0] not in seen)

    @staticmethod
    def _text(el, tag):
        sub = el.find(tag)
        if sub is None:
            return ""
        t = "".join(sub.itertext()).strip()            # ook tekst binnen bijv. een <a>-stukje van Cloudflare
        return t.replace("[email\u00a0protected]", "[e-mail]").replace("[email protected]", "[e-mail]")

    @classmethod
    def _parse(cls, data, hours_back, hours_ahead, partial=False, clean=False):
        e = cls()
        now = dt.datetime.now(dt.timezone.utc)
        lo, hi = now - dt.timedelta(hours=hours_back), now + dt.timedelta(hours=hours_ahead)
        n = 0
        mark = time.perf_counter()
        try:
            for _, el in ET.iterparse(_CleanReader(data) if clean else io.BytesIO(data), events=("end",)):
                n += 1
                if n % 200 == 0 and time.perf_counter() - mark > 0.02:
                    # Echt even pauzeren (niet sleep(0)): anders krijgt het venster de beurt bijna nooit en
                    # 'hangt' ZoomTV zolang een grote gids ingelezen wordt (hang.log 7.5.2).
                    time.sleep(0.005)
                    mark = time.perf_counter()
                if el.tag == "channel":
                    cid = el.get("id", "")
                    dns = [dn.text for dn in el.findall("display-name") if dn.text]
                    e.display.setdefault(cid, (dns[0] if dns else cid).strip())
                    for key in [cid] + dns:
                        e.names.setdefault(_norm(key), cid)
                        e.loose.setdefault(_norm_loose(key), cid)
                    el.clear()
                elif el.tag == "programme":
                    try:
                        start = parse_xmltv_time(el.get("start", ""))
                        stop = parse_xmltv_time(el.get("stop", "")) if el.get("stop") else start + dt.timedelta(hours=1)
                    except ValueError:
                        el.clear()
                        continue
                    if stop >= lo and start <= hi:
                        e.progs.setdefault(el.get("channel", ""), []).append(
                            (start, stop, cls._text(el, "title"), cls._text(el, "desc")))
                    el.clear()
        except ET.ParseError:
            if not partial:
                raise
        return e

    @classmethod
    def load(cls, src, user_agent=None):
        return cls.from_bytes(fetch(src, user_agent, timeout=120))

    def _programmes(self, ch):
        cid = (getattr(self, "manual", None) or {}).get(getattr(ch, "url", None))
        if cid and cid in self.progs:
            return self.progs[cid]
        if ch.tvg_id in self.progs:
            return self.progs[ch.tvg_id]
        for key in (ch.tvg_id, ch.tvg_name, ch.name):
            cid = self.names.get(_norm(key))
            if cid in self.progs:
                return self.progs[cid]
        for key in (ch.tvg_id, ch.tvg_name, ch.name):
            cid = self.loose.get(_norm_loose(key))
            if cid in self.progs:
                return self.progs[cid]
        return []

    def now_next(self, ch, now=None):
        now = now or dt.datetime.now(dt.timezone.utc)
        cur = nxt = None
        for p in self._programmes(ch):
            if p[0] <= now < p[1]:
                cur = p
            elif p[0] >= now:
                nxt = p
                break
        return cur, nxt

    def __len__(self):
        return sum(len(v) for v in self.progs.values())


# ---------------------------------------------------------------- Xtream Codes

import base64
import json


def parse_xtream_url(url):
    """Herken een Xtream-link (get.php / player_api.php / xmltv.php) -> (server, user, pass) of None."""
    try:
        u = urllib.parse.urlparse(url.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    q = urllib.parse.parse_qs(u.query)
    if "username" in q and "password" in q and u.path.rstrip("/").split("/")[-1] in (
            "get.php", "player_api.php", "xmltv.php", "panel_api.php"):
        return f"{u.scheme}://{u.netloc}", q["username"][0], q["password"][0]
    return None


def _b64(s):
    if not s:
        return ""
    try:
        return base64.b64decode(s).decode("utf-8", "replace").strip()
    except Exception:
        return str(s).strip()


class Xtream:
    def __init__(self, server, username, password, user_agent=None, fmt="auto"):
        server = server.strip().rstrip("/")
        if not re.match(r"^https?://", server, re.I):
            server = "http://" + server
        for suffix in ("/player_api.php", "/get.php", "/c"):
            if server.endswith(suffix):
                server = server[: -len(suffix)]
        self.server, self.user, self.pw = server, username.strip(), password.strip()
        self.ua, self.fmt = user_agent or DEFAULT_UA, fmt
        self.info = {}

    def _q(self, **extra):
        return urllib.parse.urlencode({"username": self.user, "password": self.pw, **extra})

    def api(self, **params):
        url = f"{self.server}/player_api.php?{self._q(**params)}"
        data = fetch(url, self.ua, timeout=60)
        return json.loads(decode(data) or "null")

    @property
    def epg_url(self):
        return f"{self.server}/xmltv.php?{self._q()}"

    def login(self):
        info = self.api()
        if not isinstance(info, dict) or not info.get("user_info"):
            raise RuntimeError("Geen geldig antwoord van de Xtream-server")
        ui = info["user_info"]
        if str(ui.get("auth", "1")) == "0":
            raise RuntimeError("Inloggen mislukt: controleer gebruikersnaam en wachtwoord")
        self.info = info
        return info

    def account_summary(self):
        ui = self.info.get("user_info", {})
        status = str(ui.get("status") or "?")
        nl = {"active": "Actief", "expired": "Verlopen", "banned": "Geblokkeerd", "disabled": "Uitgeschakeld",
              "trial": "Proefperiode"}
        parts = [nl.get(status.lower(), status)]
        exp = ui.get("exp_date")
        if exp and str(exp).isdigit():
            parts.append("geldig tot " + dt.datetime.fromtimestamp(int(exp)).strftime("%d-%m-%Y"))
        if ui.get("max_connections"):
            parts.append(f"{ui.get('active_cons', 0)}/{ui['max_connections']} verbindingen")
        return "  ·  ".join(parts)

    def _ext(self):
        if self.fmt in ("ts", "m3u8"):
            return self.fmt
        allowed = self.info.get("user_info", {}).get("allowed_output_formats") or []
        return "ts" if (not allowed or "ts" in allowed) else (allowed[0] if allowed else "ts")

    def load(self):
        if not self.info:
            self.login()
        cats = self.api(action="get_live_categories") or []
        catname = {str(c.get("category_id")): c.get("category_name", "") for c in cats}
        catorder = {str(c.get("category_id")): i for i, c in enumerate(cats)}
        streams = self.api(action="get_live_streams") or []
        streams.sort(key=lambda s: (catorder.get(str(s.get("category_id")), 9999), _num(s.get("num"))))
        ext = self._ext()
        chans = []
        for i, s in enumerate(streams, 1):
            sid = s.get("stream_id")
            if sid is None:
                continue
            ch = Channel(
                name=(s.get("name") or "").strip() or f"Zender {sid}",
                url=f"{self.server}/live/{self.user}/{self.pw}/{sid}.{ext}",
                group=catname.get(str(s.get("category_id")), ""),
                tvg_id=s.get("epg_channel_id") or "",
                tvg_name=s.get("name") or "",
                logo=s.get("stream_icon") or "",
                number=i,
            )
            ch.stream_id = sid
            if str(s.get("tv_archive") or "0") == "1":
                try:
                    ch.archive_days = max(1, int(float(s.get("tv_archive_duration") or 1)))
                except (TypeError, ValueError):
                    ch.archive_days = 1
            chans.append(ch)
        return chans, {"url-tvg": self.epg_url, "x-account": self.account_summary()}

    def short_epg(self, stream_id, limit=6):
        """Snelle EPG voor één zender (reserve als xmltv.php niets oplevert)."""
        data = self.api(action="get_short_epg", stream_id=stream_id, limit=limit) or {}
        out = []
        for e in data.get("epg_listings", []) if isinstance(data, dict) else []:
            try:
                st = dt.datetime.fromtimestamp(int(e["start_timestamp"]), dt.timezone.utc)
                en = dt.datetime.fromtimestamp(int(e.get("stop_timestamp") or e.get("end_timestamp")), dt.timezone.utc)
            except (KeyError, TypeError, ValueError):
                continue
            out.append((st, en, _b64(e.get("title")), _b64(e.get("description"))))
        out.sort(key=lambda p: p[0])
        return out


def _num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 10 ** 9


def now_next_from(progs, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    cur = nxt = None
    for p in progs:
        if p[0] <= now < p[1]:
            cur = p
        elif p[0] >= now:
            nxt = p
            break
    return cur, nxt


# ---------------------------------------------------------------- VOD: films en series (Xtream)

@dataclass
class VodItem:
    kind: str            # "movie" of "series"
    id: object
    name: str
    poster: str = ""
    category_id: str = ""
    rating: float = 0.0
    year: str = ""
    ext: str = ""
    added: int = 0
    plot: str = ""
    genre: str = ""


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _year(*vals):
    for v in vals:
        m = re.search(r"(19|20)\d\d", str(v or ""))
        if m:
            return m.group(0)
    return ""


def _xt_vod_categories(self, kind):
    act = "get_vod_categories" if kind == "movie" else "get_series_categories"
    return [(str(c.get("category_id")), c.get("category_name", "")) for c in (self.api(action=act) or [])]


def _xt_vod_items(self, kind):
    out = []
    if kind == "movie":
        for s in self.api(action="get_vod_streams") or []:
            if s.get("stream_id") is None:
                continue
            out.append(VodItem("movie", s["stream_id"], (s.get("name") or "").strip(), s.get("stream_icon") or "",
                               str(s.get("category_id")), _f(s.get("rating_5based")) * 2 or _f(s.get("rating")),
                               _year(s.get("year"), s.get("releasedate"), s.get("name")),
                               s.get("container_extension") or "mp4", int(_f(s.get("added")))))
    else:
        for s in self.api(action="get_series") or []:
            if s.get("series_id") is None:
                continue
            out.append(VodItem("series", s["series_id"], (s.get("name") or "").strip(), s.get("cover") or "",
                               str(s.get("category_id")), _f(s.get("rating_5based")) * 2 or _f(s.get("rating")),
                               _year(s.get("releaseDate"), s.get("release_date"), s.get("name")), "",
                               int(_f(s.get("last_modified"))), (s.get("plot") or "").strip(), s.get("genre") or ""))
    return out


def _xt_movie_info(self, vod_id):
    d = self.api(action="get_vod_info", vod_id=vod_id) or {}
    info = d.get("info") or {}
    if isinstance(info, list):
        info = {}
    return {
        "plot": (info.get("plot") or info.get("description") or "").strip(),
        "genre": info.get("genre") or "",
        "cast": info.get("cast") or info.get("actors") or "",
        "director": info.get("director") or "",
        "duration": info.get("duration") or "",
        "year": _year(info.get("releasedate"), info.get("release_date"), info.get("year")),
        "rating": _f(info.get("rating")),
        "poster": info.get("movie_image") or info.get("cover_big") or "",
        "backdrop": (info.get("backdrop_path") or [""])[0] if isinstance(info.get("backdrop_path"), list) else (info.get("backdrop_path") or ""),
        "ext": (d.get("movie_data") or {}).get("container_extension") or "",
        "tmdb": str(info.get("tmdb_id") or info.get("tmdb") or "").strip(),
    }


def _xt_series_info(self, series_id):
    d = self.api(action="get_series_info", series_id=series_id) or {}
    info = d.get("info") or {}
    eps_raw = d.get("episodes") or {}
    seasons = {}
    if isinstance(eps_raw, dict):
        items = eps_raw.items()
    else:  # sommige panels geven een lijst van lijsten
        items = [(str(i + 1), lst) for i, lst in enumerate(eps_raw)]
    for sk, lst in items:
        for e in lst or []:
            ei = e.get("info") or {}
            if isinstance(ei, list):
                ei = {}
            try:
                season = int(e.get("season") or sk)
            except (TypeError, ValueError):
                season = 0
            seasons.setdefault(season, []).append({
                "id": e.get("id"), "num": int(_f(e.get("episode_num"))), "title": (e.get("title") or "").strip(),
                "ext": e.get("container_extension") or "mkv", "plot": (ei.get("plot") or "").strip(),
                "duration": ei.get("duration") or "", "image": ei.get("movie_image") or "",
            })
    for lst in seasons.values():
        lst.sort(key=lambda e: e["num"])
    bd = info.get("backdrop_path")
    return {
        "plot": (info.get("plot") or "").strip(), "genre": info.get("genre") or "",
        "cast": info.get("cast") or "", "director": info.get("director") or "",
        "year": _year(info.get("releaseDate"), info.get("release_date")), "rating": _f(info.get("rating")),
        "poster": info.get("cover") or "", "backdrop": (bd[0] if isinstance(bd, list) and bd else bd) or "",
        "tmdb": str(info.get("tmdb_id") or info.get("tmdb") or "").strip(),
        "seasons": dict(sorted(seasons.items())),
    }


def _xt_movie_url(self, item_id, ext):
    return f"{self.server}/movie/{self.user}/{self.pw}/{item_id}.{ext or 'mp4'}"


def _xt_episode_url(self, ep_id, ext):
    return f"{self.server}/series/{self.user}/{self.pw}/{ep_id}.{ext or 'mkv'}"


Xtream.vod_categories = _xt_vod_categories
Xtream.vod_items = _xt_vod_items
Xtream.movie_info = _xt_movie_info
Xtream.series_info = _xt_series_info
Xtream.movie_url = _xt_movie_url
Xtream.episode_url = _xt_episode_url



# ---------------------------------------------------------------- terugkijken (catch-up / timeshift)

def _xt_timeshift_url(self, stream_id, start_utc, minutes):
    """Xtream-timeshift: starttijd moet in de tijdzone van de server."""
    tzname = (self.info.get("server_info") or {}).get("timezone") or "UTC"
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tzname)
    except Exception:
        tz = dt.timezone.utc
    st = start_utc.astimezone(tz).strftime("%Y-%m-%d:%H-%M")
    return f"{self.server}/timeshift/{self.user}/{self.pw}/{int(minutes)}/{st}/{stream_id}.ts"


Xtream.timeshift_url = _xt_timeshift_url
