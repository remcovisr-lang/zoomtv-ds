"""ZoomTV - je telefoon als afstandsbediening.

Een kleine webserver in je thuisnetwerk. Open op je telefoon (zelfde wifi) het adres dat ZoomTV toont
(Instellingen > Bediening), bijvoorbeeld http://192.168.1.20:8771/?k=ab12cd34 — dan krijg je een pagina met
knoppen (zappen, volume, pauze, volledig beeld, zoom) en de zenderlijst met zoeken.

Veilig: alleen bereikbaar in je eigen netwerk, en alleen met de geheime code (k=…) uit het adres.
Staat standaard uit. Windows vraagt de eerste keer of ZoomTV het netwerk mag gebruiken: kies 'Privé netwerk'.
"""
import vangnet
import hmac
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = 8771

# toetsen die de telefoon mag sturen (zelfde namen als het toetsenbord in ZoomTV)
KEYS = {"UP", "DOWN", "LEFT", "RIGHT", "ENTER", "ESC", "SPACE", "f", "m", "z", "r", "g", "l", "i", "t", "a", "s",
        "BS", "END", "n", "o", "WHEEL_UP", "WHEEL_DOWN", "PGUP", "PGDWN"} | {str(i) for i in range(10)}


def _private(ip):
    return ip.startswith(("192.168.", "10.")) or (ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31)


def all_ips():
    """Alle IPv4-adressen van deze pc in een thuisnetwerk (wifi/kabel; ook virtuele adapters)."""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if _private(ip) and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def lan_ip():
    """IP-adres van deze pc in het thuisnetwerk: het adres van de verbinding naar internet
    (er wordt niets verstuurd). Virtuele adapters (Hyper-V, VirtualBox, VPN) vallen zo af."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        ip = s.getsockname()[0]
        if _private(ip):
            return ip
    except OSError:
        pass
    finally:
        s.close()
    ips = all_ips()
    return next((i for i in ips if i.startswith("192.168.")), ips[0] if ips else "127.0.0.1")


FW_RULE = "ZoomTV afstandsbediening"


def open_firewall():
    """Windows Firewall: binnenkomende verbindingen op poort PORT toestaan (vraagt om beheerdersrechten).
    -> True als de opdracht gestart is (de gebruiker moet 'Ja' kiezen bij Windows)."""
    import sys
    if sys.platform != "win32":
        return False
    import ctypes
    args = (f'advfirewall firewall add rule name="{FW_RULE}" dir=in action=allow protocol=TCP '
            f'localport={PORT} profile=private,domain,public')
    # eerst een eventuele oude regel weghalen en dan opnieuw toevoegen: via cmd in één keer (één UAC-vraag)
    cmd = f'/c netsh advfirewall firewall delete rule name="{FW_RULE}" >nul 2>&1 & netsh {args}'
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0)
    return int(r) > 32


def self_test(token, timeout=3):
    """Reageert de afstandsbediening op het netwerkadres? -> (True, '') of (False, uitleg)."""
    import urllib.request
    url = f"http://{lan_ip()}:{PORT}/api/state?k={token}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return (r.status == 200), ""
    except Exception as e:
        return False, str(e)


PAGE = r"""<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#14152b"><title>ZoomTV afstandsbediening</title>
<style>
:root{--bg:#14152b;--card:#20223f;--acc:#ff9f1a;--txt:#f2f3fa;--mut:#9aa0c3}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font-family:Segoe UI,Roboto,system-ui,sans-serif;background:var(--bg);color:var(--txt)}
header{padding:14px 16px 6px;display:flex;align-items:center;gap:10px}
.logo{border:2px solid #fff;border-radius:9px;padding:1px 8px;font-weight:700}
#now{padding:4px 16px 10px;min-height:46px}#now b{font-size:18px}#now div{color:var(--mut);font-size:14px}
.pad{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;padding:6px 16px}
button{border:0;border-radius:14px;background:var(--card);color:var(--txt);font-size:17px;padding:16px 0;font-weight:600}
button:active{background:var(--acc);color:#111}
.acc{background:var(--acc);color:#111}
.tabs{display:flex;gap:8px;padding:14px 16px 6px}.tabs button{flex:1;padding:10px 0;font-size:15px}
.tabs .on{background:#fff;color:#1b1d3a}
#list{padding:0 16px 30px}input{width:100%;padding:12px 14px;border-radius:12px;border:0;background:var(--card);
color:var(--txt);font-size:16px;margin:6px 0 10px}
.ch{display:flex;gap:12px;align-items:center;padding:10px 6px;border-bottom:1px solid #2c2f55}
.ch .n{color:var(--acc);width:42px;font-weight:700}.ch .t{flex:1}.ch .p{color:var(--mut);font-size:13px}
.off{opacity:.5}
</style></head><body>
<header><span class="logo">zoomTV</span><span style="color:var(--mut)">afstandsbediening</span></header>
<div id="now"><b>…</b><div></div></div>
<div class="pad">
 <button onclick="k('PGUP')">▲ Zender</button><button onclick="k('UP')">↑</button><button onclick="k('WHEEL_UP')">🔊 +</button>
 <button onclick="k('LEFT')">⟲ 10 s</button><button class="acc" onclick="k('SPACE')">⏯</button><button onclick="k('RIGHT')">10 s ⟳</button>
 <button onclick="k('PGDWN')">▼ Zender</button><button onclick="k('DOWN')">↓</button><button onclick="k('WHEEL_DOWN')">🔉 −</button>
 <button onclick="k('BS')">↩ Vorige</button><button onclick="k('m')">🔇</button><button onclick="k('f')">⛶ Volledig</button>
 <button onclick="k('z')">Zoom</button><button onclick="k('i')">Info</button><button onclick="k('END')">● Live</button>
</div>
<div class="tabs"><button id="tf" class="on" onclick="tab('fav')">Favorieten</button><button id="ta" onclick="tab('all')">Alle zenders</button></div>
<div id="list"><input id="q" placeholder="Zoek zender…" oninput="draw()"><div id="rows"></div></div>
<script>
const K=new URLSearchParams(location.search).get('k')||'';let chans=[],mode='fav';
function api(p,b){return fetch(p+(p.includes('?')?'&':'?')+'k='+encodeURIComponent(K),b?{method:'POST',body:JSON.stringify(b)}:{}).then(r=>r.json())}
function k(x){api('/api/key',{key:x}).then(st)}
function play(i){api('/api/play',{i:i}).then(st)}
function tab(m){mode=m;tf.className=m=='fav'?'on':'';ta.className=m=='all'?'on':'';draw()}
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function draw(){const q=document.getElementById('q').value.toLowerCase();let h='',n=0;
 for(const c of chans){if(mode=='fav'&&!c.fav)continue;if(q&&!c.name.toLowerCase().includes(q)&&String(c.num)!=q)continue;
  if(++n>300)break;h+=`<div class="ch" onclick="play(${c.i})"><span class="n">${c.num}</span><span class="t">${esc(c.name)}<div class="p">${esc(c.now)}</div></span></div>`}
 rows.innerHTML=h||'<p style="color:var(--mut)">Geen zenders</p>'}
function st(s){if(!s||!s.ok)return;now.querySelector('b').textContent=s.title||'Er speelt niets';
 now.querySelector('div').textContent=s.sub||''}
function load(){api('/api/channels').then(d=>{if(d.ok){chans=d.channels;draw()}})}
setInterval(()=>api('/api/state').then(st),4000);api('/api/state').then(st);load();setInterval(load,120000);
</script></body></html>"""


class RemoteServer:
    def __init__(self, main, token):
        self.main, self.token = main, token
        self.httpd = None
        self.thread = None
        self.error = ""

    @property
    def url(self):
        return f"http://{lan_ip()}:{PORT}/?k={self.token}"

    def start(self):
        if self.httpd is not None:
            return True
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _ok(self, k):
                return bool(srv.token) and hmac.compare_digest(str(k or ""), srv.token)

            def _send(self, code, body, ctype="application/json; charset=utf-8"):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _key(self):
                return (parse_qs(urlparse(self.path).query).get("k") or [""])[0]

            def do_GET(self):
                path = urlparse(self.path).path
                if not self._ok(self._key()):
                    time.sleep(0.5)                      # raden van de code onaantrekkelijk maken
                    return self._send(403, "<h3>ZoomTV: open het adres met de code uit Instellingen &gt; "
                                           "Bediening.</h3>", "text/html; charset=utf-8")
                if path == "/":
                    return self._send(200, PAGE, "text/html; charset=utf-8")
                if path == "/api/state":
                    return self._send(200, json.dumps(srv.state()))
                if path == "/api/channels":
                    return self._send(200, json.dumps(srv.channels()))
                return self._send(404, json.dumps({"ok": False}))

            def do_POST(self):
                path = urlparse(self.path).path
                if not self._ok(self._key()):
                    time.sleep(0.5)
                    return self._send(403, json.dumps({"ok": False}))
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 4096)
                    body = json.loads(self.rfile.read(n) or b"{}")
                except (ValueError, OSError):
                    body = {}
                if path == "/api/key" and body.get("key") in KEYS:
                    key = body["key"]
                    srv.main.bridge.call.emit(lambda: srv.main.handle_key(key))
                elif path == "/api/play":
                    try:
                        i = int(body.get("i"))
                    except (TypeError, ValueError):
                        return self._send(400, json.dumps({"ok": False}))
                    m = srv.main
                    if 0 <= i < len(m.channels):
                        m.bridge.call.emit(lambda: m.play(i))
                else:
                    return self._send(404, json.dumps({"ok": False}))
                time.sleep(0.35)                         # even wachten: dan klopt de status die terugkomt
                return self._send(200, json.dumps(srv.state()))

        try:
            self.httpd = ThreadingHTTPServer(("0.0.0.0", PORT), H)
        except OSError as e:
            self.error = str(e)
            self.httpd = None
            return False
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="afstandsbediening")
        self.thread.start()
        return True

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                vangnet.quiet()
        self.httpd = None

    # ---------------------------------------------------------------- gegevens (alleen lezen)
    def state(self):
        m = self.main
        try:
            if m.vod is not None:
                return {"ok": True, "title": m.vod.get("title", ""), "sub": "Film / serie"}
            if m.current is not None and m.current < len(m.channels) and m.want_play:
                c = m.channels[m.current]
                cur, nxt = m.now_next(c, fetch=False)
                sub = (cur[2] or "") if cur else ""
                if nxt:
                    sub += f"  ·  straks {nxt[0].astimezone():%H:%M} {nxt[2]}"
                return {"ok": True, "title": f"{c.number}  {c.name}", "sub": sub}
        except Exception:
            vangnet.quiet()
        return {"ok": True, "title": "", "sub": ""}

    def channels(self):
        m = self.main
        favs = set(m.s.get("favorites", []))
        try:
            idx = m.channels_in_group(0)
        except Exception:
            idx = range(len(m.channels))
        out = []
        for i in idx:
            c = m.channels[i]
            try:
                cur = m.now_next(c, fetch=False)[0]
            except Exception:
                cur = None
            out.append({"i": i, "num": c.number, "name": c.name, "fav": c.url in favs, "now": (cur[2] if cur else "")})
        fav_order = {u: k for k, u in enumerate(m.s.get("favorites", []))}
        out.sort(key=lambda d: (0, fav_order.get(m.channels[d["i"]].url, 0)) if d["fav"] else (1, 0))
        return {"ok": True, "channels": out}
