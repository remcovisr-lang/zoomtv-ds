"""ZoomTV - HDR-stand van een MSI-monitor volgen via MSI Gaming Intelligence (alleen LEZEN).

Gaming Intelligence bewaart per monitor een profielbestand (JSON) in
%LOCALAPPDATA%\\MSI\\GamingIntelligence\\Profile\\<model>\\Standard\\<model>_Standard.txt.
Daarin staat bij Image.DisplayHDR.CmdValue de gekozen HDR-stand:
0 = True Black 500, 1 = Peak 1300, 2 = EOTF Boost (gemeten op de MPG 341CQR QD-OLED X36, dec 2026).
"""
import glob
import json
import os

MODES = {0: "tb500", 1: "peak1300", 2: "eotf"}


def profile_files():
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "MSI", "GamingIntelligence", "Profile")
    return glob.glob(os.path.join(base, "*", "Standard", "*_Standard.txt"))


def newest_mtime():
    """Laatste wijzigtijd van de profielbestanden (0 als er geen zijn)."""
    t = 0.0
    for f in profile_files():
        try:
            t = max(t, os.path.getmtime(f))
        except OSError:
            pass
    return t


def current_mode():
    """('tb500' | 'peak1300' | 'eotf' | None, uitleg). Neemt het meest recent gewijzigde profielbestand."""
    files = sorted(profile_files(), key=lambda f: os.path.getmtime(f) if os.path.exists(f) else 0)
    if not files:
        return None, "geen MSI Gaming Intelligence-profiel gevonden"
    f = files[-1]
    try:
        with open(f, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        vals = [p.get("Image", {}).get("DisplayHDR", {}).get("CmdValue") for p in data if isinstance(p, dict)]
        vals = [v for v in vals if v is not None]
        if not vals:
            return None, "geen HDR-stand in het profiel"
        v = max(set(vals), key=vals.count)          # alle profielen hebben dezelfde stand; neem de meest voorkomende
        return MODES.get(v), f"{os.path.basename(f)}: DisplayHDR={v}"
    except (OSError, ValueError) as e:
        return None, f"profiel niet te lezen: {e}"
