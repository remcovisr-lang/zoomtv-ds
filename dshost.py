"""Speler-proces van ZoomTV DS (wordt door ZoomTV DS zelf gestart, niet met de hand)."""
import sys

import dsengine

if __name__ == "__main__":
    import os
    if sys.argv[1:2] == ["--controle"]:                # bouwcontrole (bouw_installer.ps1)
        code = 0
        try:
            text = "\n".join(dsengine.check())
            code = 0 if "FilterGraph: goed" in text and "LAV Splitter: goed" in text else 4
        except BaseException:
            import traceback
            text, code = traceback.format_exc(), 3
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write(text)
        os._exit(code)
    try:
        dsengine.host_main(int(sys.argv[1]))
    finally:
        sys.stdout.flush()
        os._exit(0)        # niet wachten op de lees-thread (gaf 'Fatal Python error' bij afsluiten)
