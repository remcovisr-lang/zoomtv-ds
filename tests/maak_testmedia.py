"""Maakt het testmateriaal voor de nep-server (eenmalig, ~100 MB): testbeeld, logo's en posters.
Nodig: ffmpeg en Pillow (pip install pillow)."""
import os
import subprocess

WERK = os.environ.get("ZOOMTV_TESTWERK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "werk"))
MEDIA, IMG = os.path.join(WERK, "media"), os.path.join(WERK, "img")
os.makedirs(MEDIA, exist_ok=True)
os.makedirs(IMG, exist_ok=True)


def ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True)


if not os.path.exists(os.path.join(MEDIA, "live.ts")):
    ff("-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=25", "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000",
       "-t", "20", "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-b:v", "1500k", "-c:a", "aac",
       "-f", "mpegts", os.path.join(MEDIA, "live.ts"))
for name, secs in (("movie.mp4", 240), ("ep.mkv", 240)):
    if not os.path.exists(os.path.join(MEDIA, name)):
        ff("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=f=330:sample_rate=48000",
           "-t", str(secs), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "38", "-g", "50", "-c:a", "aac",
           os.path.join(MEDIA, name))

from PIL import Image, ImageDraw  # noqa: E402

colors = ["#d62839", "#1971c2", "#2b9348", "#d17a00", "#7b2cbf", "#0aa1a1", "#555555", "#c2185b"]
for i, c in enumerate(colors):
    im = Image.new("RGBA", (112, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 8, 108, 56), radius=10, fill=c)
    d.text((40, 24), f"TV{i}", fill="white")
    im.save(os.path.join(IMG, f"l{i}.png"))
for i in range(60):
    im = Image.new("RGB", (300, 450), colors[i % 8])
    d = ImageDraw.Draw(im)
    d.ellipse((90, 120, 210, 240), outline="white", width=4)
    d.text((30, 380), f"TITEL {i}", fill="white")
    im.save(os.path.join(IMG, f"p{i}.jpg"), quality=80)
print("testmateriaal klaar in", WERK)
