#!/usr/bin/env bash
# ZoomTV-tests (Linux, met xvfb): nep-server starten en alle knoppen/menu's + muisbediening doorlopen.
# Nodig: python3 met PySide6 + python-mpv, libmpv, ffmpeg, xvfb, openbox, xdotool, imagemagick, pillow.
set -e
cd "$(dirname "$0")"
python3 maak_testmedia.py
python3 nepserver.py >/dev/null 2>&1 &
SRV=$!
trap "kill $SRV 2>/dev/null" EXIT
sleep 2
for t in sweep.py muistest.py; do
  echo "== $t"
  QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1920x1080x24" timeout 480 \
    bash -c "openbox >/dev/null 2>&1 & sleep 1; python3 -u $t" 2>&1 | grep -E "STAPPEN|###|^[0-9]+ |Trace|Error" || true
done
