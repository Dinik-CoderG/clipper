r"""Follow the play in wide sports footage: a 9:16 crop that pans with the action, for briefs that forbid bars,
blurred fills and static centre crops (e.g. "re-crop from the horizontal master by keyframing the frame to follow
the ball, not by locking a centre crop").

usage: track_crop.py <campaign> <source name> [...] [--sheet]
Reads   <campaign>\source\<name>.mp4               the official wide footage (static camera; cuts are handled)
Writes  <campaign>\source\<name>_v.mp4             the 9:16 crop that follows the action (lossless, source fps)
        <campaign>\analysis\track\<name>.json      crop centre per frame (0-1 of the width)
        <campaign>\analysis\track\<name>.jpg       with --sheet: 2 fps strip of the crop, to check it by eye

How it finds the action: the ball (small, moving, yellow-green; kept only while its path is continuous) and,
when the ball is lost, frame differencing on the court band (the crowd's top rows are left out), a column
histogram of the motion, and the crop-wide window holding the most of it. The centre is then smoothed, held
still when the motion is weak (dead time between points) and limited in pan speed, so the frame never whips.
A hard cut in the footage (big change in the whole picture) restarts the smoothing at the new shot.
Use the _v file as a beat "src" with "layout": "full" and the default focus [0.5, 0.5].
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BAND = (0.44, 0.97)      # rows used for motion (0-1 of the height): the court floor where the players move; the stands sit above it
MAX_PAN = 1.6            # max pan speed, in crop widths per second
SMOOTH_S = 0.30          # smoothing time constant, seconds


def centres(src: Path) -> tuple[list[float], float, int, int]:
    cap = cv2.VideoCapture(str(src))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cw = min(w, round(h * 9 / 16))
    aw = 960                                     # analysis width (the ball is a few pixels: keep it big enough)
    ah = round(h * aw / w)
    y0, y1 = int(BAND[0] * ah), int(BAND[1] * ah)
    win = max(1, round(cw * aw / w))
    prev, motion, strength, cuts, balls = None, [], [], [], []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        small = cv2.resize(fr, (aw, ah), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if prev is None:
            motion.append(None); strength.append(0.0); cuts.append(True); balls.append([])
        else:
            d = cv2.absdiff(cv2.GaussianBlur(g, (5, 5), 0), cv2.GaussianBlur(prev, (5, 5), 0))
            cuts.append(float(d.mean()) > 28)    # a hard cut: most of the picture changed at once
            m = (d[y0:y1] > 18).astype(np.float32)
            sc = np.convolve(m.sum(axis=0), np.ones(win), mode="valid")   # motion inside each crop-wide window
            k = int(sc.argmax())
            motion.append((k + win / 2) / aw)
            strength.append(float(sc[k]) / (win * (y1 - y0)))
            # the ball: small, moving, pickleball yellow-green
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            bm = (cv2.inRange(hsv, (25, 90, 140), (45, 255, 255)) > 0) & (cv2.absdiff(g, prev) > 12)
            n, _, st, cen = cv2.connectedComponentsWithStats(bm.astype(np.uint8))
            balls.append([cen[j][0] / aw for j in range(1, n)
                          if 2 <= st[j, 4] <= 120 and 0.12 * ah < cen[j][1] < 0.95 * ah])
        prev = g
    cap.release()
    # the ball track: keep a candidate only when it continues the last one (or sits in the action after a gap)
    track, last, last_i = [], None, -999
    for i, cands in enumerate(balls):
        pick = None
        if cands:
            if last is not None and i - last_i <= fps * 0.3:
                near = min(cands, key=lambda x: abs(x - last))
                if abs(near - last) <= 0.04 * (i - last_i) + 0.03:
                    pick = near
            elif motion[i] is not None:
                near = min(cands, key=lambda x: abs(x - motion[i]))
                if abs(near - motion[i]) < 0.25:
                    pick = near
        if cuts[i]:
            last, last_i = None, -999
        if pick is not None:
            last, last_i = pick, i
        track.append(last if last is not None and i - last_i <= fps * 0.35 else None)
    # target: the ball while it is tracked, else the court motion; then smoothing with a speed limit
    a = 1 - np.exp(-1 / (fps * SMOOTH_S))
    vmax = MAX_PAN * (cw / w) / fps
    out, c = [], None
    first = next((x for x in motion if x is not None), 0.5)
    for i in range(len(motion)):
        tgt = track[i] if track[i] is not None else (motion[i] if strength[i] > 0.004 else None)
        if c is None or (cuts[i] and i > 0):
            nxt = next((x for x in (track[i:i + int(fps * 0.4)] + motion[i:i + int(fps * 0.4)]) if x is not None), first)
            c = nxt
        elif tgt is not None:
            step = a * (tgt - c) * (1.0 if track[i] is not None else min(1.0, strength[i] / 0.02))
            c += max(-vmax, min(vmax, step))
        out.append(c)
    half = cw / w / 2
    out = [min(1 - half, max(half, x)) for x in out]
    return out, fps, w, h


def write(src: Path, dst: Path, cx: list[float], fps: float, w: int, h: int) -> None:
    cw = min(w, round(h * 9 / 16)) // 2 * 2
    cap = cv2.VideoCapture(str(src))
    # frames are piped raw to ffmpeg (lossless x264), the source audio copied untouched
    p = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{cw}x{h}",
                          "-r", f"{fps:.5f}", "-i", "-", "-i", str(src), "-map", "0:v", "-map", "1:a?",
                          "-c:v", "libx264", "-preset", "veryfast", "-qp", "0", "-pix_fmt", "yuv444p",
                          "-c:a", "copy", "-shortest", str(dst)], stdin=subprocess.PIPE)
    i = 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        x = round(cx[min(i, len(cx) - 1)] * w - cw / 2)
        x = max(0, min(w - cw, x))
        p.stdin.write(np.ascontiguousarray(fr[:, x:x + cw]).tobytes())
        i += 1
    cap.release()
    p.stdin.close()
    if p.wait():
        sys.exit(f"ffmpeg failed on {dst}")


def main() -> int:
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(a) < 2:
        sys.exit(__doc__)
    camp = ROOT / "campaigns" / a[0]
    outdir = camp / "analysis" / "track"
    outdir.mkdir(parents=True, exist_ok=True)
    for name in a[1:]:
        src = camp / "source" / f"{name}.mp4"
        cx, fps, w, h = centres(src)
        (outdir / f"{name}.json").write_text(json.dumps({"fps": fps, "width": w, "height": h,
                                                          "centre": [round(x, 4) for x in cx]}), encoding="utf-8")
        dst = camp / "source" / f"{name}_v.mp4"
        write(src, dst, cx, fps, w, h)
        if "--sheet" in sys.argv:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(dst), "-vf",
                            "fps=2,scale=135:-1,drawtext=text='%{pts\\:flt}':fontsize=14:fontcolor=yellow:box=1:boxcolor=black,"
                            "tile=16x3", "-frames:v", "1", str(outdir / f"{name}.jpg")], check=True)
        print(f"{name}: {len(cx)} frames, crop centre {min(cx):.2f}-{max(cx):.2f} -> {dst.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
