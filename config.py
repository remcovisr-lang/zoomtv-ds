"""ZoomTV - instellingen, vaste lijsten en standaardwaarden (gedeeld door alle onderdelen)."""
import json
import os
import sys

from PySide6.QtCore import Qt, QSize

DS_VERSION = "1.4.0"      # versie van ZoomTV DS (los van ZoomTV); de installer leest deze regel
APP_NAME = "ZoomTV DS"   # ZoomTV DS: eigen instellingenmap (%APPDATA%\ZoomTV DS)
APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)

SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
MAIN_DIR = SETTINGS_DIR                      # zenderlijsten, gids en logo's: samen voor beide schermen
if os.environ.get("ZOOMTVDS_SCHERM2"):       # de tweede ZoomTV (scherm2.py) heeft eigen instellingen en logboeken
    SETTINGS_DIR = os.path.join(SETTINGS_DIR, "Scherm 2")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
LOG_FILE = os.path.join(SETTINGS_DIR, "mpv.log")
ERROR_LOG = os.path.join(SETTINGS_DIR, "fouten.log")
LOGO_DIR = os.path.join(MAIN_DIR, "logos")
LOGO_SIZE = QSize(56, 32)
HAS_LOGO = Qt.UserRole + 1

SETTINGS_VERSION = 7

AUDIO_OUT = [("auto-safe", "Zoals Windows (aanbevolen)"), ("stereo", "Stereo (5.1 terugmixen)"),
             ("auto", "Alles wat het apparaat meldt (receiver)")]

DEFAULTS = dict(
    settings_version=SETTINGS_VERSION,
    source="m3u", xt_server="", xt_user="", xt_pass="", xt_format="auto",
    playlist="", epg="", epg_extra="", user_agent="", buffer=10, hwdec=True, passthrough=False,
    interpolation=False, zoom_default=1, superzoom_strength=50, superzoom_crop=8, zoom_per_channel={}, favorites=[], last_url="",
    volume=80, geometry=None, splitter=None, show_logos=True,
    guide_screen="", guide_fullscreen=False,
    recordings=[], series_rules=[], rec_dir="", pad_before=2, pad_after=5,
    win_geometry="", win_state="normal", start_mode="window",
    history=[], vod_pos={}, vod_watched=[],
    hwdec_mode="", quality="hoog", mpv_extra="",
    oled_protect=True, blank_after_min=5, win_hdr_auto=False, hdr_profile="", hdr_follow_msi=True, media_dirs=[], tmdb_key="", hdr_passthrough=False, audio_norm=False, audio_night=False,
    osd_opaque=False, clean_names=True, update_check=True, lists=[], epg_map={}, remote_on=False, remote_token="", live_layout="gids", start_tv_first=False, ui_scale=1.0, mouse_cm=3, os_key="", os_user="", os_pass="", os_lang="nl", sub_size=1, sub_style=0, sub_pos=0, sub_auto_nl=True, bar_bottom=True, bar_zone_cm=3, list_zone_cm=3, audio_out="auto-safe", alang="", resume_last=False, accounts=[], account=0, guide_scale=1.3, guide_scale_fs=1.75, group_sort="az", group_first="NL",
    osd_layout={}, bar_order=[], bar_hidden=[], vsplit=None, overlay_w=0, preview_controls=True, banner_desc=True, auto_4k=True, hdr_flip=False, render_cap=True, audio_device="auto", audio_dev_mode={}, audio_recent=[],
    overlay_opacity=0.96,
    hdr_mode="auto", tone_mapping="auto", sdr_peak=0, hdr_peak=0, theme="indigo",
    sleep_screen_off=True, search_recent=[], home_rows=True, prebuffer=2,
    reminders=[], hidden_groups=[],
)

ZOOM_STEP = 0.1  # per druk op +/-: ca. 7% in- of uitzoomen

# Superzoom-standen (Z schakelt door)
ZOOM_MODES = [
    "Normaal",
    "Superzoom (midden normaal, randen uitgerekt)",
    "Beeld vullen (randen afsnijden)",
    "Zoom 14:9",
    "Uitrekken (scherm vullen)",
    "Zwarte balken verwijderen (automatisch)",
]

HDR_MODES = [("auto", "Automatisch: HDR doorgeven als het beeld HDR is (aanbevolen)"),
             ("aan", "Altijd doorgeven aan het scherm"),
             ("uit", "Uit: HDR omzetten naar normaal beeld (SDR)")]
# HDR-standen (alleen bij HDR-beeld dat echt als HDR naar het scherm gaat): hoe fel ZoomTV het beeld
# maximaal maakt. Namen gelijk aan de HDR-standen van de MSI QD-OLED (kies op de monitor dezelfde stand).
# (sleutel, naam, max. nits; 0 = de eigen instelling 'Helderheid scherm (HDR)')
HDR_PROFILES = [("", "Eigen instelling (Instellingen > Beeld)", 0),
                ("tb500", "True Black 500", 500),
                ("peak1300", "Peak 1300", 1300),
                ("eotf", "EOTF Boost", 1000),
                ("rustig", "Rustig (avond)", 300)]
TONE_MAPS = [("auto", "Automatisch"), ("bt.2446a", "Natuurlijk (BT.2446a)"),
             ("spline", "Helder en levendig (spline)"), ("bt.2390", "Klassiek (BT.2390)")]

# AI-opschaling (ArtCNN, MIT-licentie, meegeleverd in de map 'shaders'): verdubbelt de helderheid (luma)
# alleen als er minstens 1,3x opgeschaald moet worden (bij RTX VSR of 4K-beeld doet hij dus niets).
AI_SHADERS = [("", "Uit"), ("ArtCNN_C4F16.glsl", "AI licht (ArtCNN C4F16)"),
              ("ArtCNN_C4F16_DS.glsl", "AI licht + ontruisen/verscherpen (goed voor IPTV)"),
              ("ArtCNN_C4F16_DN.glsl", "AI licht + ontruisen/zachter")]
# ArtCNN_C4F32 ('AI sterk') is uit de lijst: met Direct3D 11 kost het voorbereiden van die shader
# 3× ~25 seconden (mpv.log: 'Spent 25000 ms translating HLSL to DXBC'), al die tijd zonder beeld.
QUALITY_PROFILES = {
    "max": ("Maximale kwaliteit", dict(quality="hoog", interpolation=True, rtx_vsr=True,
                                         ai_shader="ArtCNN_C4F16_DS.glsl", deint="auto", hwdec_mode="auto-safe",
                                         hw_codecs="h264,hevc,mpeg2video,vc1,vp9,av1", output_levels="auto",
                                         audio_norm=False, audio_night=False, hdr_mode="auto")),
    "balans": ("Gebalanceerd", dict(quality="gebalanceerd", interpolation=False, rtx_vsr=False, ai_shader="",
                                    deint="auto", hwdec_mode="auto-safe")),
    "snel": ("Snel / zuinig (laptop)", dict(quality="snel", interpolation=False, rtx_vsr=False, ai_shader="",
                                            deint="auto", hwdec_mode="auto-safe")),
}

HW_CODECS = [("h264", "H.264 / AVC"), ("hevc", "HEVC / H.265"), ("mpeg2video", "MPEG-2"),
             ("vc1", "VC-1"), ("vp9", "VP9"), ("av1", "AV1")]
OUTPUT_LEVELS = [("auto", "Automatisch"), ("full", "Volledig 0-255 (pc-monitor)"),
                 ("limited", "Beperkt 16-235 (tv)")]
DECODERS = [("auto-safe", "Automatisch (aanbevolen)"), ("nvdec", "NVIDIA NVDEC (RTX, via CUDA)"),
            ("d3d11va", "Direct3D 11 (D3D11VA)"), ("dxva2", "DXVA2 (ouder)"), ("no", "Software (CPU, geen GPU)")]
QUALITY = {
    "hoog": ("Hoogste kwaliteit (aanbevolen voor RTX)",
             {"scale": "ewa_lanczossharp", "cscale": "ewa_lanczossharp", "dscale": "mitchell", "deband": "yes"}),
    "gebalanceerd": ("Gebalanceerd",
                     {"scale": "spline36", "cscale": "spline36", "dscale": "mitchell", "deband": "yes"}),
    "snel": ("Snel (zwakke pc / laptop)",
             {"scale": "bilinear", "cscale": "bilinear", "dscale": "bilinear", "deband": "no"}),
}

HQ_OPTIONS = [
    ("profile", "high-quality"),
    ("scale", "ewa_lanczossharp"),
    ("cscale", "ewa_lanczossharp"),
    ("dscale", "mitchell"),
    ("deband", "yes"),
    ("video-sync", "display-resample"),
    ("tscale", "oversample"),
    ("hdr-compute-peak", "yes"),
    ("deinterlace", "auto"),
    ("volume-max", "150"),
    ("cache", "yes"),
    ("demuxer-max-bytes", "200MiB"),
    ("demuxer-max-back-bytes", "100MiB"),
    ("force-seekable", "yes"),
    ("network-timeout", "15"),
    ("stream-lavf-o", "reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_delay_max=5"),
    ("osd-font", "Segoe UI"),
    ("osd-font-size", "38"),
    ("osd-border-size", "2"),
    ("cursor-autohide", "no"),        # ZoomTV regelt het verbergen zelf (na 3 s stilstand)
    ("ytdl", "no"),
    # Gecompileerde shaders bewaren: met Direct3D 11 kost het vertalen van grote shaders (AI-opschaling)
    # anders bij elke wijziging (bijv. naar volledig beeld) vele seconden, met stilstaand/zwart beeld.
    ("gpu-shader-cache", "yes"),
    ("gpu-shader-cache-dir", os.path.join(SETTINGS_DIR, "shadercache")),
]

# Toetsen die mpv doorgeeft als het videovenster de focus heeft
MPV_KEYS = ["f", "F11", "ESC", "z", "+", "=", "-", "r", "m", "SPACE",
            "PGUP", "PGDWN", "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "KP_ENTER", "i", "a", "s", "d",
            "BS", "Ctrl+d", "Ctrl+a", "Ctrl+UP", "Ctrl+DOWN", "Ctrl+LEFT", "Ctrl+RIGHT",
            "MBTN_LEFT_DBL", "WHEEL_UP", "WHEEL_DOWN", "[", "]", "g", "l", "o", "p", "t", "h", "MBTN_RIGHT", "Alt+UP", "Alt+DOWN"] + [str(i) for i in range(10)] + [f"KP{i}" for i in range(10)]
# Numpad: 4/6 = Superzoom zwakker/sterker, Ctrl + 8/2 = meer/minder bijsnijden (ook met NumLock uit)
# Ctrl + numpad 4/6 = Superzoom zwakker/sterker, Ctrl + numpad 8/2 = meer/minder bijsnijden
# (ook met NumLock uit). Numpad zonder Ctrl = gewone cijfers / pijltjes.
NUMPAD_SZ = {"Ctrl+KP4": "SZ-", "Ctrl+KP6": "SZ+", "Ctrl+KP8": "CROP+", "Ctrl+KP2": "CROP-",
             "Ctrl+KP_LEFT": "SZ-", "Ctrl+KP_RIGHT": "SZ+", "Ctrl+KP_UP": "CROP+", "Ctrl+KP_DOWN": "CROP-",
             "KP_LEFT": "LEFT", "KP_RIGHT": "RIGHT", "KP_UP": "UP", "KP_DOWN": "DOWN"}
MPV_KEYS += list(NUMPAD_SZ)
MPV_KEYS += ["n", "HOME", "e", "MBTN_LEFT", "MBTN_MID", "Shift+LEFT", "Shift+RIGHT", "END"]
MPV_ALIAS = {"=": "+", "KP_ENTER": "ENTER",
             **{f"KP{i}": str(i) for i in range(10)}, **NUMPAD_SZ}


SUPERZOOM_SHADER = """//!HOOK SCALED
//!BIND HOOKED
//!DESC ZoomTV Superzoom (niet-lineaire stretch)

// Horizontaal: x_bron = A*x + (1-A)*x^3  (x van -1 tot 1).
// Helling A in het midden herstelt (deels) de juiste beeldverhouding,
// naar de randen toe wordt het beeld geleidelijk breder getrokken.
// Verticaal: C = deel van de hoogte dat boven+onder wordt weggesneden.
#define A %(a).5f
#define C %(c).5f

vec4 cr_weights(float t) {
    float t2 = t * t, t3 = t2 * t;
    return vec4(-0.5*t3 + t2 - 0.5*t,
                 1.5*t3 - 2.5*t2 + 1.0,
                -1.5*t3 + 2.0*t2 + 0.5*t,
                 0.5*t3 - 0.5*t2);
}

vec4 hook() {
    vec2 pos = HOOKED_pos;
    float x = pos.x * 2.0 - 1.0;
    float xs = A * x + (1.0 - A) * x * x * x;
    vec2 src = vec2(xs * 0.5 + 0.5, 0.5 + (pos.y - 0.5) * (1.0 - C));
    vec2 p = src * HOOKED_size - 0.5;
    vec2 f = floor(p);
    vec4 wx = cr_weights(p.x - f.x);
    vec4 wy = cr_weights(p.y - f.y);
    vec2 maxp = HOOKED_size - 1.0;
    vec4 c = vec4(0.0);
    for (int j = 0; j < 4; j++) {
        float sy = clamp(f.y + float(j - 1), 0.0, maxp.y);
        vec4 row = vec4(0.0);
        for (int i = 0; i < 4; i++) {
            float sx = clamp(f.x + float(i - 1), 0.0, maxp.x);
            row += wx[i] * HOOKED_tex((vec2(sx, sy) + 0.5) * HOOKED_pt);
        }
        c += wy[j] * row;
    }
    return c;
}
"""


def superzoom_slope(screen_aspect, video_aspect, strength=1.0):
    """Helling A in het midden. k = hoeveel breder het scherm is dan de video."""
    k = screen_aspect / video_aspect
    a = 1.0 + (k - 1.0) * max(0.0, min(1.0, strength))
    return min(a, 1.45)  # boven 1.5 wordt de afbeelding niet meer monotoon


ACCOUNT_KEYS = ("source", "xt_server", "xt_user", "xt_pass", "xt_format", "playlist", "epg", "epg_extra", "user_agent")
# Wat per account apart onthouden wordt (zenders van het ene account bestaan niet bij het andere)
ACCOUNT_STATE = ("favorites", "hidden_groups", "zoom_per_channel", "last_url", "history", "vod_pos", "vod_watched",
                 "lists", "epg_map")


def guess_account_name(a):
    if a.get("source") == "xtream" and a.get("xt_server"):
        host = a["xt_server"].split("://")[-1].split("/")[0].split(":")[0]
        return f"{a.get('xt_user') or '?'} @ {host}"
    if a.get("playlist"):
        return os.path.basename(a["playlist"].split("?")[0].rstrip("/")) or "Playlist"
    return "Account"


def account_from(s, name=None):
    a = {k: s.get(k, DEFAULTS[k]) for k in ACCOUNT_KEYS}
    a["name"] = name or guess_account_name(a)
    return a


GROUP_SORTS = [("az", "Op naam (A–Z), gelijke groepen bij elkaar"), ("provider", "Volgorde van de provider")]


# Afkortingen en merknamen die in groepnamen in hoofdletters horen te blijven
_KEEP_UPPER = {"NL", "BE", "UK", "USA", "US", "DE", "FR", "ES", "IT", "PT", "TR", "PL", "AR", "EXYU", "HD", "FHD", "UHD",
               "4K", "8K", "HEVC", "VIP", "PPV", "TV", "HBO", "ESPN", "NBA", "NFL", "MLB", "NHL", "UFC", "WWE", "F1",
               "DAZN", "BBC", "ITV", "RTL", "SBS", "NPO", "VTM", "VRT", "TNT", "ABC", "CBS", "NBC", "FOX", "CW",
               "MXGP", "PSV", "PDC", "MTV", "AMC", "SD", "24/7", "VOD", "NOS", "XXX", "WRC", "WRC+", "MMA", "UEFA"}
_SMALL = {"en", "of", "and", "the", "van", "de", "het", "voor", "met"}


def tidy_group(name):
    """'NL KANALEN Terugkijken + Overig' -> 'NL Kanalen Terugkijken + Overig',
    'INTERNATIONAL NEWS CHANNELS' -> 'International News Channels'. Alleen voor de weergave:
    intern blijft de naam van de provider (verborgen groepen en sortering werken daarmee)."""
    import re
    if not name:
        return name

    def fix(m):
        w = m.group(0)
        if not w.isupper() or w in _KEEP_UPPER or len(w) <= 2 or any(ch.isdigit() for ch in w):
            return w
        low = w.lower()
        return low if (low in _SMALL and m.start() > 0) else low.capitalize()
    return re.sub(r"[A-Za-zÀ-ÿ0-9']+", fix, name)


def _group_prefix(g):
    """'NL | Sport', '|NL| Sport', '[NL] Sport', 'NL: Sport' -> 'NL'"""
    import re
    m = re.match(r"^[\W_]*([A-Za-z]{2,4})\b", g or "")
    return m.group(1).upper() if m else ""


def _group_rest(g):
    import re
    m = re.match(r"^[\W_]*[A-Za-z]{2,4}\b[\W_]*", g or "")
    return (g[m.end():] if m else g or "").strip()


def sort_groups(groups, mode, first=""):
    if mode == "provider":
        return list(groups)
    import re
    pref = [p.strip().upper() for p in (first or "").replace(";", ",").split(",") if p.strip()]

    def key(g):
        px = _group_prefix(g)
        rank = pref.index(px) if px in pref else len(pref)
        nat = lambda t: [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", t.lower()) if x]
        if px:
            return (rank, nat(px), nat(_group_rest(g)))
        return (rank, nat(re.sub(r"^[\W_]+", "", g or "")), [])
    return sorted(groups, key=key)


# ---------------------------------------------------------------- wachtwoorden versleutelen
# Op Windows met DPAPI: alleen jouw Windows-account op deze pc kan ze weer lezen.
_SECRET_PREFIX = "dpapi:"


def _dpapi(data, encrypt):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    entropy_raw = b"ZoomTV-wachtwoord"
    ebuf = ctypes.create_string_buffer(entropy_raw, len(entropy_raw))
    ent = BLOB(len(entropy_raw), ctypes.cast(ebuf, ctypes.POINTER(ctypes.c_char)))
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x01, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI mislukt")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect_secret(text):
    if not text or sys.platform != "win32" or str(text).startswith(_SECRET_PREFIX):
        return text
    import base64
    try:
        return _SECRET_PREFIX + base64.b64encode(_dpapi(str(text).encode("utf-8"), True)).decode("ascii")
    except Exception:
        return text            # liever werkend dan helemaal geen wachtwoord


def unprotect_secret(text):
    if not text or not str(text).startswith(_SECRET_PREFIX):
        return text
    import base64
    try:
        return _dpapi(base64.b64decode(text[len(_SECRET_PREFIX):]), False).decode("utf-8")
    except Exception:
        return ""             # andere pc of ander Windows-account: wachtwoord opnieuw invullen


def _map_secrets(s, fn):
    s = dict(s)
    for k in ("xt_pass", "os_pass", "os_key"):        # wachtwoorden en API-sleutel versleuteld (Windows)
        if s.get(k):
            s[k] = fn(s[k])
    if s.get("accounts"):
        s["accounts"] = [dict(a, xt_pass=fn(a.get("xt_pass", ""))) if a.get("xt_pass") else a for a in s["accounts"]]
    return s


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, ValueError):
        return s
    s.update(_map_secrets(loaded, unprotect_secret))
    if int(loaded.get("settings_version", 1)) < 2:
        # Oude versies: zoomstanden zijn hernummerd en Superzoom moet standaard aan
        s["zoom_default"] = 1
        s["zoom_per_channel"] = {}
        s["superzoom_strength"] = DEFAULTS["superzoom_strength"]
        s["superzoom_crop"] = DEFAULTS["superzoom_crop"]
    if int(loaded.get("settings_version", 1)) < 3 and s.get("start_mode") == "last":
        s["start_mode"] = "window"           # voortaan standaard een gewoon venster
    if int(loaded.get("settings_version", 1)) < 4:
        s["hdr_flip"] = False       # 6.2/6.2.1 zette dit standaard aan; dat gaf vastlopers bij films
    if int(loaded.get("settings_version", 1)) < 6:
        # Passthrough is nu per geluidsapparaat ('soort aansluiting'); het oude vinkje werkte bij deze
        # gebruiker niet (ZoomTV had het al uitgezet), dus begin schoon.
        s.pop("pt_bad_device", None)
        s["passthrough"] = False
    if int(loaded.get("settings_version", 1)) < 7:
        # 'OSD dekkend' was een noodoplossing voor een onzichtbare tijdbalk bij HDR. Dat is in 6.4.3 echt
        # opgelost (pixelrij), dus terug naar de zachte, doorzichtige menu's.
        s["osd_opaque"] = False
    if s.get("ai_shader") == "ArtCNN_C4F32.glsl":
        s["ai_shader"] = "ArtCNN_C4F16_DS.glsl"
    s["settings_version"] = SETTINGS_VERSION
    if "hdr_mode" not in loaded or not s.get("hdr_mode"):
        s["hdr_mode"] = "aan" if loaded.get("hdr_passthrough") else "auto"
    if not s.get("hwdec_mode"):
        s["hwdec_mode"] = "auto-safe" if s.get("hwdec", True) else "no"
    if "osd_opacity" not in s and s.get("overlay_opacity"):
        s["osd_opacity"] = s["overlay_opacity"]
    if not s.get("accounts"):                 # oude instellingen: huidige bron wordt account 1
        s["accounts"] = [account_from(s)]
        s["account"] = 0
    s["account"] = max(0, min(int(s.get("account") or 0), len(s["accounts"]) - 1))
    return s


def save_settings(s):
    os.makedirs(SETTINGS_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_map_secrets(s, protect_secret), f, indent=2, ensure_ascii=False)
    os.replace(tmp, SETTINGS_FILE)
