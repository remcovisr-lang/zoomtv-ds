"""Doorgeefluik tussen de provider en LAV (draait in het speler-proces, alleen bereikbaar op deze pc).

Live zenders beginnen meestal midden in een beeldreeks. LAV Splitter ziet dan soms alleen het geluid en laat het
beeldspoor weg. Daarom haalt ZoomTV DS de stream zelf op en geeft hem pas door vanaf een compleet beeld (met de
SPS erin), met de inhoudsopgave (PAT/PMT) ervoor.

Films gaan er ook door: zelfde programmanaam (User-Agent) als ZoomTV, en nooit twee verbindingen tegelijk (het
abonnement staat er maar één toe). In het logboek komen nooit adressen (daar staan de inloggegevens in)."""
import json
import os
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import tsstore

TS = 188
KEY_WAIT = 8.0                       # zo lang op een compleet beeld wachten, daarna alles doorgeven
VIDEO_TYPES = {0x01: "mpeg1", 0x02: "mpeg2", 0x1B: "h264", 0x24: "hevc"}


class Dns:
    """Onthoudt opgezochte adressen. Op de pc van de gebruiker duurde het opzoeken van de servernaam vaak 2, 6 of
    11 s (gemeten 24-12-2026; Windows probeert dan meerdere DNS-servers). Een bekend adres wordt meteen gebruikt
    en op de achtergrond ververst; lukt verbinden niet, dan wordt het vergeten. Adressen worden ook op
    schijf bewaard: dan is de eerste zender na het starten ook meteen snel."""
    REFRESH = 120
    KEEP = 14 * 86400
    FILE = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ZoomTV DS", "cache", "adressen.json")

    def __init__(self):
        self.real, self.known, self.busy, self.log = socket.getaddrinfo, {}, set(), lambda t: None
        self.lock = threading.Lock()
        for name, (t, res) in self._load().items():
            host, _, port = name.rpartition(":")
            if time.time() - t < self.KEEP:
                self.known[(host, int(port), 0, socket.SOCK_STREAM)] = (t, [(*r[:4], tuple(r[4])) for r in res])

    def _load(self):
        try:
            with open(self.FILE, encoding="utf-8") as f:
                d = json.load(f)
            return {k: v for k, v in d.items() if isinstance(v, list) and len(v) == 2 and v[1]}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self, change):
        """change(dict) past de bewaarde adressen aan (twee processen gebruiken hetzelfde bestand)"""
        with self.lock:
            d = self._load()
            old = json.dumps(d)
            change(d)
            if json.dumps(d) == old:
                return
            try:
                os.makedirs(os.path.dirname(self.FILE), exist_ok=True)
                tmp = f"{self.FILE}.{os.getpid()}"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f)
                os.replace(tmp, self.FILE)
            except OSError:
                pass

    def lookup(self, host, port, *a, **k):
        if host in ("127.0.0.1", "localhost") or not isinstance(host, str):
            return self.real(host, port, *a, **k)
        key = (host, port) + a + tuple(sorted(k.items()))
        hit = self.known.get(key)
        if hit:
            if time.time() - hit[0] > self.REFRESH and key not in self.busy:
                self.busy.add(key)
                threading.Thread(target=self._fresh, args=(key, host, port, a, k), daemon=True).start()
            return hit[1]
        return self._ask(key, host, port, a, k)

    def _ask(self, key, host, port, a, k):
        t = time.time()
        res = self.real(host, port, *a, **k)
        if time.time() - t > 1:
            self.log(f"DS: servernaam opzoeken (DNS) duurde {time.time() - t:.1f} s")
        self.known[key] = (time.time(), res)
        if a == (0, socket.SOCK_STREAM) and not k:
            self._save(lambda d: self._add(d, f"{host}:{port}", res))
        return res

    def _add(self, d, name, res):
        """Altijd bewaren, ook als het vlot ging: na een herstart duurde dezelfde film opeens 11 s (25-12-2026 15:25). De nieuwste 30."""
        d[name] = [time.time(), res]
        for old in sorted(d, key=lambda n: d[n][0])[:-30]:
            del d[old]

    def _fresh(self, key, *a):
        try:
            self._ask(key, *a)
        except OSError:
            pass
        finally:
            self.busy.discard(key)

    def forget(self):
        self.known.clear()
        self._save(lambda d: d.clear())

    def warm(self, url):
        """Adres vast opzoeken (bij het starten), zodat de eerste zender ook snel is."""
        u = urllib.parse.urlsplit(url)
        if u.hostname:
            port = u.port or (443 if u.scheme == "https" else 80)
            threading.Thread(target=lambda: self._try(u.hostname, port), daemon=True).start()

    def _try(self, host, port):
        try:
            self.lookup(host, port, 0, socket.SOCK_STREAM)      # precies zoals http.client het straks vraagt
        except OSError:
            pass


DNS = Dns()
socket.getaddrinfo = DNS.lookup


def _has_key(kind, data):
    """Zit hier het begin van een compleet te openen beeld in (SPS / sequence header)?"""
    i = data.find(b"\0\0\1")
    while 0 <= i < len(data) - 3:
        b = data[i + 3]
        if kind == "h264" and b & 0x1F == 7 or kind == "hevc" and (b >> 1) & 0x3F == 33 \
                or kind in ("mpeg1", "mpeg2") and b == 0xB3:
            return True
        i = data.find(b"\0\0\1", i + 3)
    return False


class TsStart:
    """Zoekt in een transportstream het eerste complete beeld. feed() geeft b'' tot het gevonden is."""

    def __init__(self):
        self.rest = b""
        self.pat = self.pmt_pid = self.vpid = self.kind = self.apid = None
        self.pmt, self.pmt_new, self.pmt_sec = b"", b"", b""
        self.no_video = self.started = False
        self.held = bytearray()          # alles sinds het begin van het huidige beeld
        self.all = bytearray()           # alles (voor als er geen compleet beeld komt)
        self.pes, self.in_pes = bytearray(), False

    def feed(self, data):
        if self.started:
            return data
        buf = self.rest + data
        n = len(buf) // TS * TS
        for p in range(0, n, TS):
            pkt = buf[p:p + TS]
            if pkt[0] != 0x47:           # synchronisatie kwijt: opnieuw zoeken
                q = p
                while q < len(buf) - TS and not (buf[q] == 0x47 and buf[q + TS] == 0x47):
                    q += 1
                self.rest = b""
                return self.feed(buf[q:]) if p < q < len(buf) - TS else b""
            if self._packet(pkt):
                self.started = True
                self.rest = b""
                return (self.pat or b"") + self.pmt + bytes(self.held) + buf[p + TS:]
        self.rest = buf[n:]
        return b""

    def give_up(self):
        self.started = True
        return bytes(self.all) + self.rest

    def _packet(self, pkt):
        self.all += pkt
        pid = (pkt[1] & 0x1F) << 8 | pkt[2]
        pusi, afc = pkt[1] & 0x40, pkt[3] >> 4 & 3
        off = 4 + (1 + pkt[4] if afc & 2 else 0)
        pay = pkt[off:] if afc & 1 and off < TS else b""
        if pid == 0 and pusi and pay:
            sec = pay[1 + pay[0]:]
            if len(sec) > 12:
                end = 3 + ((sec[1] & 0x0F) << 8 | sec[2]) - 4
                for i in range(8, min(end, len(sec) - 3), 4):
                    if sec[i] << 8 | sec[i + 1]:
                        self.pmt_pid = (sec[i + 2] & 0x1F) << 8 | sec[i + 3]
                        self.pat = pkt
                        break
        elif pid == self.pmt_pid and pay:
            if pusi:
                self.pmt_new, self._sec = pkt, pay[1 + pay[0]:]
            elif self.pmt_new:
                self.pmt_new += pkt
                self._sec += pay
            if self.pmt_new and len(self._sec) > 12:
                need = 3 + ((self._sec[1] & 0x0F) << 8 | self._sec[2])
                if len(self._sec) >= need:
                    self._parse_pmt(self._sec[:need - 4])
                    self.pmt, self.pmt_new = self.pmt_new, b""
                    if self.no_video:
                        return True
        elif self.vpid is not None and pid == self.vpid:
            if pusi:
                self.held.clear()
                self.pes.clear()
                self.in_pes = True
            if self.in_pes:
                self.pes += pay
                self.held += pkt
                return _has_key(self.kind, self.pes)
        if self.in_pes and pid != self.vpid:
            self.held += pkt
        return False

    def _parse_pmt(self, s):
        self.pmt_sec = bytes(s)                 # voor ondertitels en teletekst (tssubs.py)
        i = 12 + ((s[10] & 0x0F) << 8 | s[11])
        found = None
        while i + 5 <= len(s):
            if s[i] in VIDEO_TYPES and found is None:
                found = (VIDEO_TYPES[s[i]], (s[i + 1] & 0x1F) << 8 | s[i + 2])
            elif s[i] in (0x03, 0x04, 0x0F, 0x11, 0x81, 0x87) and self.apid is None:
                self.apid = (s[i + 1] & 0x1F) << 8 | s[i + 2]
            i += 5 + ((s[i + 3] & 0x0F) << 8 | s[i + 4])
        if found:
            self.kind, self.vpid = found
        else:
            self.no_video = True


class _Hops(urllib.request.HTTPRedirectHandler):
    """Onthoudt hoe lang elke doorverwijzing duurde (voor het logboek)."""

    def __init__(self):
        self.t = []

    def redirect_request(self, *a):
        self.t.append(time.time())
        return super().redirect_request(*a)


def _open(url, ua, rng=None, timeout=20, hops=None):
    h = {"User-Agent": ua, "Accept": "*/*", "Connection": "close"}
    if rng:
        h["Range"] = rng
    op = urllib.request.build_opener(*([hops] if hops else []))
    return op.open(urllib.request.Request(url, headers=h), timeout=timeout)


def _kill(resp):
    """Verbinding met de provider nu verbreken, zonder erop te wachten. shutdown() meldt de provider meteen dat we weg zijn;
    resp.close() kan daarna nog blokkeren zolang een andere thread op data wacht (op Windows tot de time-out van 20 s:
    zappen na een stilgevallen zender duurde daardoor 13 s, gemeten 25-12), dus dat gebeurt apart."""
    try:
        resp.fp.raw._sock.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass

    def later():
        try:
            resp.close()
        except Exception:
            pass
    threading.Thread(target=later, daemon=True, name="verbinding-dicht").start()


class Writer(threading.Thread):
    """Opname: schrijft de live-buffer vanaf een gekozen plek naar een bestand (geen extra verbinding).
    Plakt achter een bestaand bestand, dus na opnieuw verbinden gaat dezelfde opname gewoon verder."""

    def __init__(self, live, path, off, after=None):
        super().__init__(daemon=True)
        self.live, self.path, self.off, self.after = live, path, off, after
        self.stop_at, self.error = None, ""

    def stop(self):
        """Nog afmaken tot en met wat er nu binnen is."""
        with self.live.cond:
            if self.stop_at is None:
                self.stop_at = self.live.store.end
            self.live.cond.notify_all()

    def run(self):
        lv = self.live
        try:
            if self.after is not None:
                self.after.join()                    # vorige verbinding van dezelfde opname eerst klaar
            with open(self.path, "ab", buffering=0) as f:
                f.write(lv.head)
                while True:
                    with lv.cond:
                        while self.stop_at is None and self.off >= lv.store.end and not lv.done:
                            lv.cond.wait(1)
                        end = lv.store.end if self.stop_at is None else self.stop_at
                        if self.off >= end:
                            break
                        if self.off < lv.store.start:
                            ix = lv.index
                            self.off = ix.off[0] if ix is not None and ix.off else lv.store.start
                    d = lv.store.read(self.off, min(1 << 20, end - self.off))
                    if not d:
                        break
                    f.write(d)
                    self.off += len(d)
        except OSError as e:
            self.error = "de schijf is vol" if e.errno == 28 else f"schrijven mislukt ({e.strerror or type(e).__name__})"
            lv.log(f"DS: opname: {self.error}")
        finally:
            lv.writer_done(self)


class Live:
    """Live zender: haalt de stream op, bewaart hem op schijf (tsstore) en geeft hem door vanaf een gekozen plek."""

    def __init__(self, url, ua, log, patience=(25,), subs=None):
        self.subs, self.tv = subs, None             # subs: waar ondertitels/teletekst heen gaan (dsengine)
        self.url, self.ua, self.log, self.patience = url, ua, log, patience
        self.cond = threading.Condition()
        self.mode = None                 # None = bezig, "ts", "direct" (geen transportstream) of "fout"
        self.error, self.video, self.closed, self.done = "", True, False, False
        self.resp = self.store = self.index = None
        self.head, self.gen = b"", 0
        self.lag = 0.0                              # achterstand van het beeld op live (s), meldt de speler
        self.play_off, self.play_t = 0, 0.0         # waar de speler begint te lezen
        self.read_off = 0                           # hoever de speler is
        self.writers = []                           # lopende opnames
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _set_mode(self, m):
        with self.cond:
            self.mode = m
            self.cond.notify_all()

    def _put(self, data, idx):
        with self.cond:
            self.store.append(data)
            if self.index is not None and idx:
                self.index.feed(data)
                self.index.trim(self.store.start)
            self.cond.notify_all()
        if self.tv is not None and idx:
            try:
                self.tv.feed(data)
            except Exception as e:
                self.log(f"DS: ondertitels van de zender gestopt: {e!r}")
                self.tv = None

    def _connect(self):
        for n, wait in enumerate(self.patience):
            hops = _Hops()
            try:
                r = _open(self.url, self.ua, None, wait, hops)
                break
            except urllib.error.HTTPError:
                raise
            except OSError as e:
                DNS.forget()                          # misschien een verouderd adres
                if self.closed or n == len(self.patience) - 1:
                    raise
                self.log(f"DS: provider reageert niet ({type(getattr(e, 'reason', e)).__name__}), opnieuw vragen")
        try:
            r.fp.raw._sock.settimeout(20)
        except Exception:
            pass
        self.resp = r
        return r, hops

    def _pull(self, r, start, t0, t_conn, first):
        """Stream lezen tot hij stopt."""
        t_data, got = None, 0
        while not self.closed:
            d = r.read1(65536)
            if not d or self.closed:
                return
            if t_data is None:
                t_data = time.time()
                if first and (0x47 not in d[:TS] or d[:7] == b"#EXTM3U"):
                    self.log("DS: geen gewone transportstream, LAV opent hem zelf")
                    self._set_mode("direct")
                    return
            got += len(d)
            was = start.started
            out = start.feed(d)
            why = "compleet beeld" if start.started else ""
            if not start.started and (time.time() - t_data > KEY_WAIT or len(start.all) > 24_000_000):
                out, why = start.give_up(), "GEEN compleet beeld gevonden, alles doorgegeven"
            if not was and start.started and first:
                self.video = not start.no_video
                self.head = (start.pat or b"") + start.pmt
                self.store = tsstore.Store()
                if start.kind:
                    self.index = tsstore.Index(start.kind, start.vpid, _has_key)
                    self.index.apid = start.apid
                    try:
                        import tssubs
                        if self.subs and start.pmt_sec:
                            self.tv = tssubs.TsSubs(start.pmt_sec, self.index, self.subs.on_tracks, self.subs.on_live,
                                                    self.subs.on_page, self.log)
                    except Exception as e:           # nooit de zender laten mislukken om een ondertitel
                        self.log(f"DS: ondertitels van de zender: {e!r}")
                self.log(f"DS: verbonden na {t_conn:.1f} s, data na {t_data - t0:.1f} s, {why} na "
                         f"{time.time() - t0:.1f} s ({start.kind or 'geen beeld'}, {got // 1024} kB)")
            if out:
                self._put(out, True)
            if first and self.mode is None and start.started:
                self._set_mode("ts")

    def hdr_kind(self):
        """'pq', 'hlg', 'sdr' of None (onbekend), gelezen uit het begin van de stream."""
        if self.index is None:
            return None
        if self.index.kind != "hevc":
            return "sdr"
        import hevcinfo
        d, es, pid = self.store.read(0, 188 * 3000), bytearray(), self.index.vpid
        for i in range(0, len(d) - 187, 188):
            if d[i] == 0x47 and (d[i + 1] & 0x1F) << 8 | d[i + 2] == pid:
                es += tsstore.Index._pay(d[i:i + 188])
        return hevcinfo.from_annexb(bytes(es))

    def behind(self):
        """Hoeveel seconden de speler (ongeveer) achterloopt op de provider."""
        with self.cond:
            if self.index is None or not self.index.t:
                return 0.0
            return max(self.lag, self.index.now - self.index.find_off(self.read_off))

    def _run(self):
        t0 = time.time()
        try:
            r, hops = self._connect()
            if self.closed:
                return
            t_conn = time.time() - t0
            if t_conn > 2:
                self.log("DS: trage provider; doorverwezen na " + (", ".join(f"{t - t0:.1f}" for t in hops.t) or "-")
                         + f" s, antwoord na {t_conn:.1f} s")
            try:
                self._pull(r, TsStart(), t0, t_conn, True)
            except OSError:
                if self.mode != "ts":
                    raise
            tries = 0
            # Verbinding weg terwijl er gepauzeerd/teruggespoeld is: zelf opnieuw verbinden en verder bewaren,
            # anders mist de gebruiker dat stuk. Loopt hij gelijk met live, dan start ZoomTV de zender opnieuw.
            while self.mode == "ts" and not self.closed and self.behind() > 8 and tries < 8:
                tries += 1
                self.log(f"DS: provider verbrak de verbinding tijdens pauze/terugkijken, opnieuw verbinden ({tries})")
                _kill(self.resp)
                time.sleep(min(10, 1.5 * tries))
                size = self.store.end
                try:
                    r, _h = self._connect()
                    self._pull(r, TsStart(), time.time(), 0, False)
                except OSError as e:
                    self.log(f"DS: opnieuw verbinden: {type(e).__name__}")
                if self.store.end - size > 1_000_000:
                    tries = 0
            if self.mode is None and not self.closed:
                self.error = "de provider stuurde geen (bruikbare) gegevens"
        except urllib.error.HTTPError as e:
            self.error = f"de provider antwoordt met fout {e.code}"
        except Exception as e:
            self.error = f"geen verbinding ({type(e).__name__})"
        finally:
            _kill(self.resp) if self.resp is not None else None
            with self.cond:
                self.done = True
                if self.mode is None:
                    self.mode = "fout"
                self.cond.notify_all()
            if self.closed:
                self._drop()
            if self.error and not self.closed:
                self.log(f"DS: zender ophalen: {self.error} (na {time.time() - t0:.1f} s)")

    def wait(self, abort, timeout=30):
        end = time.time() + timeout
        with self.cond:
            while self.mode is None and time.time() < end:
                if abort():
                    return "weg"
                self.cond.wait(0.1)
            return self.mode or "fout"

    # ---- terugspoelen
    def range(self):
        """(begin, eind) in seconden van wat er bewaard is, of None."""
        with self.cond:
            ix = self.index
            return (ix.t[0], ix.now) if ix is not None and ix.t else None

    def seek(self, t):
        """Volgende keer dat de speler opent: vanaf het complete beeld op of voor t (niet te dicht op live)."""
        with self.cond:
            ix = self.index
            hit = ix.find(min(t, ix.now - 4.0)) if ix is not None else None
            if hit is None:
                return False
            self.play_t, self.play_off = hit
            self.gen += 1                            # oude lezer stopt
            self.cond.notify_all()
            return True

    def serve(self, h):
        with self.cond:
            self.gen += 1
            gen, off = self.gen, self.play_off
        h.send_response(200)
        h.send_header("Content-Type", "video/mp2t")
        h.send_header("Connection", "close")
        h.end_headers()
        if off:
            h.wfile.write(self.head)
        while True:
            with self.cond:
                self.read_off = off
                while not self.closed and gen == self.gen and off >= self.store.end and not self.done:
                    self.cond.wait(1)
                if self.closed or gen != self.gen or off >= self.store.end:
                    return
                if off < self.store.start:           # te lang gepauzeerd: dat stuk is al weggegooid
                    off = self.index.off[0] if self.index is not None and self.index.off else self.store.start
            d = self.store.read(off, 262144)
            off += len(d)
            h.wfile.write(d)

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        if self.resp is not None:
            _kill(self.resp)
        for w in list(self.writers):
            w.stop()
        self._drop()

    # ---- opnemen
    def record(self, path, t=None, after=None):
        """Opnemen vanaf tijd t (None = vanaf nu). -> Writer"""
        with self.cond:
            if self.mode != "ts" or self.store is None or self.closed:
                return None
            hit = self.index.find(self.index.now if t is None else t) if self.index is not None else None
            w = Writer(self, path, hit[1] if hit else self.store.start, after)
            self.writers.append(w)
        w.start()
        return w

    def writer_done(self, w):
        with self.cond:
            if w in self.writers:
                self.writers.remove(w)
        if self.closed:
            self._drop()

    def _drop(self):
        """Buffer weggooien, maar pas als een opname het laatste stuk eruit gehaald heeft."""
        with self.cond:
            if self.writers or self.store is None:
                return
        self.store.close()


class _FileResp:
    """Bestand op de pc, in dezelfde vorm als een antwoord van een server."""

    def __init__(self, path, rng):
        size = os.path.getsize(path)
        m = re.match(r"bytes=(\d+)-(\d*)", rng or "")
        a = min(int(m[1]), size) if m else 0
        end = min(int(m[2]), size - 1) if m and m[2] else size - 1
        self.left = end - a + 1
        self.status = 206 if m else 200
        self.headers = {"Content-Length": str(self.left), "Accept-Ranges": "bytes"}
        if m:
            self.headers["Content-Range"] = f"bytes {a}-{end}/{size}"
        self.f = open(path, "rb")
        self.f.seek(a)

    def read1(self, n):
        d = self.f.read(min(n, self.left))
        self.left -= len(d)
        return d

    def close(self):
        self.f.close()


class Film:
    """Film/aflevering: bytes doorgeven inclusief springen (Range). Eén verbinding tegelijk."""

    def __init__(self, url, ua, log, subs=None):
        self.subs = subs                 # dssubs.MkvSubs: kijkt mee voor de ondertitels
        self.url, self.ua, self.log = url, ua, log
        self.lock = threading.Lock()
        self.cur, self.closed, self.n = None, False, 0
        self.web = bool(re.match(r"https?://", url, re.I))
        self.known, self.total, self.ctype = {}, 0, "video/x-matroska"    # begin van elk opgevraagd stuk, zie _again

    KNOWN = 1 << 20

    def _again(self, h, a):
        """Dezelfde film nog een keer openen (HDR schakelen, andere beeldweergave): LAV vraagt dan weer precies
        dezelfde stukjes. Die staan nog in het geheugen, dat scheelt 5-6 vragen aan de provider (2,5 s)."""
        with self.lock:
            if self.cur is not None:
                _kill(self.cur)
                self.cur = None
            self.n += 1
            me, d = self.n, bytes(self.known[a])
        h.send_response(206)
        for k, v in (("Content-Type", self.ctype), ("Content-Length", self.total - a), ("Accept-Ranges", "bytes"),
                     ("Content-Range", f"bytes {a}-{self.total - 1}/{self.total}"), ("Connection", "close")):
            h.send_header(k, str(v))
        h.end_headers()
        look = self.subs.reader(a) if self.subs else None
        if look:
            look.feed(d)
        h.wfile.write(d)
        end = time.time() + 0.3                      # meestal heeft LAV nu genoeg en sluit hij; dan niets opvragen
        while time.time() < end:
            if select.select([h.connection], [], [], 0.05)[0]:
                return
        with self.lock:
            if self.closed or self.n != me:
                return
            r = _open(self.url, self.ua, f"bytes={a + len(d)}-", 30)
            self.cur = r
        try:
            if r.status != 206:
                return
            while not self.closed:
                d = r.read1(262144)
                if not d:
                    break
                if look:
                    look.feed(d)
                h.wfile.write(d)
        finally:
            _kill(r)

    def serve(self, h):
        m = re.fullmatch(r"bytes=(\d+)-", h.headers.get("Range") or "")
        if m and int(m[1]) in self.known and self.total and not self.closed:
            return self._again(h, int(m[1]))
        with self.lock:
            if self.cur is not None:
                _kill(self.cur)
                self.cur = None
            if self.closed:
                return
            self.n += 1
            t0 = time.time()
            try:
                rng = h.headers.get("Range")
                r = _open(self.url, self.ua, rng, 30) if self.web else _FileResp(self.url, rng)
            except urllib.error.HTTPError as e:
                self.log(f"DS: film: de provider antwoordt met fout {e.code}")
                h.send_error(e.code)
                return
            except Exception as e:
                DNS.forget()                         # misschien een verouderd adres: volgende keer opnieuw opzoeken
                self.log(f"DS: film: geen verbinding ({type(e).__name__})")
                h.send_error(502)
                return
            self.cur = r
            if self.n <= 12 or time.time() - t0 > 1.5:
                self.log(f"DS: film: verzoek {self.n} ({h.headers.get('Range') or 'alles'}) -> {r.status} "
                         f"in {time.time() - t0:.1f} s")
        try:
            h.send_response(r.status)
            for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if r.headers.get(k):
                    h.send_header(k, r.headers[k])
            h.send_header("Connection", "close")
            h.end_headers()
            m = re.match(r"bytes=(\d+)", rng or "") if r.status == 206 else None
            look = self.subs.reader(int(m[1]) if m else 0) if self.subs else None
            keep = None
            t = re.fullmatch(r"bytes \d+-(\d+)/(\d+)", r.headers.get("Content-Range") or "")
            if m and t and self.web and int(t[1]) == int(t[2]) - 1 and len(self.known) < 12:
                self.total, self.ctype = int(t[2]), r.headers.get("Content-Type") or self.ctype
                keep = bytearray()
            while not self.closed:
                d = r.read1(262144)
                if not d:
                    break
                if look:
                    look.feed(d)
                h.wfile.write(d)
                if keep is not None:
                    keep += d
                    self.known[int(m[1])] = keep
                    if len(keep) >= self.KNOWN:
                        keep = None
        finally:
            _kill(r)

    def close(self):
        self.closed = True
        if self.cur is not None:
            _kill(self.cur)


class Relay:
    # Zo lang (s) wachten op antwoord van de provider; komt er niets, dan verbreken en opnieuw vragen.
    patience = (5, 25)

    def __init__(self, log):
        self.log, self.item, self.n = log, None, 0
        DNS.log = log
        if not os.environ.get("ZOOMTVDS_TWEEDE"):     # het tweede beeld ruimt niet de buffer van het eerste op
            tsstore.cleanup()
        relay = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(h):
                h.close_connection = True
                m = re.match(r"/(\d+)\.", h.path)
                it = relay.item
                if it is None or not m or int(m[1]) != relay.n:
                    h.send_error(404)
                    return
                try:
                    it.serve(h)
                except (OSError, ValueError, AttributeError):
                    pass                  # LAV of de provider heeft de verbinding gesloten

            def log_message(h, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        it, self.item = self.item, None
        if it is not None:
            it.close()

    def open(self, url, ua, abort=lambda: False, subs=None):
        """-> (adres voor LAV of None bij mislukt/afgebroken, zit er beeld in?)"""
        self.close()
        web = re.match(r"https?://", url, re.I)
        if not web and not url.lower().endswith((".mkv", ".webm")):
            return url, True
        self.n += 1
        port = self.srv.server_address[1]
        path = url.split("?")[0].lower()
        ext = path.rsplit(".", 1)[-1]
        if not web or re.search(r"/(movie|series|timeshift)/", path) or ext in ("mp4", "mkv", "avi", "mov", "m4v", "webm"):
            self.item = Film(url, ua, self.log, subs)
            return f"http://127.0.0.1:{port}/{self.n}.{ext if len(ext) < 5 else 'ts'}", True
        if ext in ("m3u8", "mpd"):
            return url, True
        self.item = it = Live(url, ua, self.log, self.patience, subs)
        mode = it.wait(abort)
        if mode == "ts":
            return f"http://127.0.0.1:{port}/{self.n}.ts", it.video
        self.close()
        return (url, True) if mode == "direct" else (None, True)
