r"""Letterbox a rendered 9:16 clip the way talking-head Shorts that travel often look: the picture as a 4:5 window
between black bars, a fixed headline in the top bar for the whole clip, the brief's logo above it, and an optional
quiet music bed under the original sound.

usage: letterbox.py <campaign> <clip id> "<headline with one *word* highlighted>" [--music <file>] [--music-db -18]
                    [--logo <path in campaign>] [--logo-width 300] [--logo-y 50] [--headline-y 150] [--headline-size 58]
Reads/writes <campaign>\clips\<id>.mp4 in place (the un-letterboxed render is kept as analysis\raw\<id>.raw.mp4).

Layout (1080x1920): logo at y 50, headline from y 150 (max 2 lines, inside the top bar), picture = the render's
y 285-1635 band (where speaker.py puts faces and edit_viral.py puts captions) placed at y 300-1650, black below.
Captions stay where edit_viral.py drew them, so they end above y 1497 like every other clip. Music: the bed is
looped/cut to the clip, set the given dB below its own level (the original voices stay clearly on top), faded out
over the last 0.6 s; run finish.py afterwards to set the final loudness.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))  # scripts here run with python -P
from edit_viral import FONT, WHITE, YELLOW  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
W, H, TOP, BAND = 1080, 1920, 300, (285, 1635)


def headline_png(text: str, out: Path, y0: int = 150, max_w: int = 980, size: int = 58) -> None:
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, size)
    words = [(w.strip("*"), w.startswith("*") or w.endswith("*")) for w in text.split()]
    lines, cur = [], []
    for w in words:
        trial = " ".join(x for x, _ in cur + [w])
        if cur and d.textlength(trial, font=f) > max_w:
            lines.append(cur)
            cur = [w]
        else:
            cur.append(w)
    lines.append(cur)
    y = y0
    for ln in lines[:2]:
        total = d.textlength(" ".join(x for x, _ in ln), font=f)
        x = (W - total) / 2
        for w, hi in ln:
            d.text((x, y), w, font=f, fill=YELLOW if hi else WHITE)
            x += d.textlength(w + " ", font=f)
        y += int(size * 1.18)
    im.save(out)


def main() -> int:
    a = [x for x in sys.argv[1:]]
    if len(a) < 3:
        sys.exit(__doc__)

    def opt(k, default=None):
        return a[a.index(k) + 1] if k in a else default
    camp = ROOT / "campaigns" / a[0]
    clip = camp / "clips" / f"{a[1]}.mp4"
    raw = camp / "analysis" / "raw" / f"{a[1]}.raw.mp4"
    raw.parent.mkdir(parents=True, exist_ok=True)
    if not raw.exists():
        clip.rename(raw)
    tmp = camp / "clips" / f"{a[1]}.headline.png"
    headline_png(a[2], tmp, y0=int(opt("--headline-y", 150)), size=int(opt("--headline-size", 58)))
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(raw)],
                               capture_output=True, text=True, check=True).stdout)
    inputs = ["-i", str(raw), "-loop", "1", "-i", str(tmp)]
    fc = (f"[0:v]crop={W}:{BAND[1] - BAND[0]}:0:{BAND[0]},pad={W}:{H}:0:{TOP}:black[p];"
          f"[p][1:v]overlay=0:0:shortest=1[v0]")
    last, k = "v0", 2
    logo = opt("--logo")
    if logo:
        lw = int(opt("--logo-width", 300))
        inputs += ["-i", str(camp / logo)]
        fc += f";[{k}:v]scale={lw}:-1[lg];[{last}][lg]overlay=({W}-{lw})/2:{int(opt("--logo-y", 50))}[v1]"
        last, k = "v1", k + 1
    music = opt("--music")
    if music:
        db = float(opt("--music-db", -18))
        inputs += ["-stream_loop", "-1", "-i", str(camp / music)]
        fc += (f";[{k}:a]atrim=0:{dur:.3f},volume={db}dB,afade=t=out:st={max(0, dur - 0.6):.3f}:d=0.6[m];"
               f"[0:a][m]amix=inputs=2:duration=first:normalize=0[a]")
        amap = "[a]"
    else:
        amap = "0:a"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", fc, "-map", f"[{last}]", "-map", amap,
                    "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
                    "-r", "30", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(clip)], check=True)
    tmp.unlink(missing_ok=True)
    print(f"letterboxed {clip.name}: {dur:.1f}s, headline {a[2]!r}" + (f", music {music} at {opt('--music-db', -18)} dB" if music else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
