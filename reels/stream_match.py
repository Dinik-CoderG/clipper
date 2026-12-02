r"""Find where each official clip sits inside the brand's own long stream, so the stream's sound for that exact
moment can go under the clip (for asset packs whose clips came without sound).

usage: stream_match.py index <stream.mp4> [--fps 4]
           -> <stream>.idx.npz next to it (tiny greyscale frames; build once per stream, a low-res copy is enough)
       stream_match.py find <campaign> <stream.idx.npz> [...] [--clips a,b,c]
           -> <campaign>\analysis\stream_match.json: per clip the stream, the time the clip starts at, and a score
       stream_match.py refine <campaign> <clip> <stream.mp4> <coarse start s>
           -> frame-accurate start (searches +-1.5 s at the stream's full frame rate)

How: every frame is shrunk to 48x27 grey, its own blur is removed (so lighting and the court's flat colours count
less than people and lines), and it is normalised. A clip is slid along the stream; the score at each start time is
the mean correlation of the clip's frames with the stream's frames at the same moments. Overlays (score bug,
lower thirds) only lower the score a little because the whole picture is compared. A score is trusted when it is
clearly above the stream's typical best (the script prints both); check doubtful ones by eye.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SW, SH = 48, 27


def frames(path: Path, fps: float, start: float | None = None, dur: float | None = None) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{max(0, start):.3f}"]
    cmd += ["-i", str(path)]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vf", f"fps={fps},scale={SW}:{SH}:flags=area,format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SH, SW).astype(np.float32)


def feat(f: np.ndarray) -> np.ndarray:
    import cv2
    out = np.empty((len(f), SH * SW), np.float32)
    for i, im in enumerate(f):
        d = im - cv2.GaussianBlur(im, (0, 0), 3)          # keep people and lines, drop flat colour and light level
        d = d - d.mean()
        out[i] = (d / (np.linalg.norm(d) + 1e-6)).ravel()
    return out


def cmd_index(stream: Path, fps: float) -> None:
    f = feat(frames(stream, fps))
    out = stream.with_suffix(".idx.npz")
    np.savez_compressed(out, feat=f.astype(np.float16), fps=fps, name=stream.stem)
    print(f"{stream.name}: {len(f)} frames at {fps} fps ({len(f) / fps / 3600:.2f} h) -> {out.name}")


def best_offsets(clip: np.ndarray, stream: np.ndarray, top: int = 3):
    # corr[i, j] = clip frame i vs stream frame j; score(s) = mean_i corr[i, s + i]
    c = clip @ stream.T
    n, m = c.shape
    if m < n:
        return []
    acc = np.zeros(m - n + 1, np.float32)
    for i in range(n):
        acc += c[i, i:i + m - n + 1]
    acc /= n
    order = np.argsort(acc)[::-1]
    picks = []
    for k in order:
        if all(abs(int(k) - p) > n for p, _ in picks):
            picks.append((int(k), float(acc[k])))
        if len(picks) >= top:
            break
    return picks, float(np.median(acc)), float(np.percentile(acc, 99.9))


def cmd_find(camp: str, idx: list[Path], only: list[str] | None) -> None:
    root = ROOT / "campaigns" / camp
    streams = []
    for p in idx:
        z = np.load(p)
        streams.append((str(z["name"]), float(z["fps"]), z["feat"].astype(np.float32)))
    fps = streams[0][1]
    out_p = root / "analysis" / "stream_match.json"
    res = json.loads(out_p.read_text(encoding="utf-8")) if out_p.exists() else {}
    for src in sorted((root / "source").glob("*.mp4")):
        if src.stem.endswith("_v") or (only and src.stem not in only):
            continue
        cf = feat(frames(src, fps))
        rows = []
        for name, sfps, sf in streams:
            r = best_offsets(cf, sf)
            if not r:
                continue
            picks, med, p999 = r
            for k, s in picks:
                rows.append({"stream": name, "start": round(k / sfps, 2), "score": round(s, 3),
                             "stream_median": round(med, 3), "stream_p999": round(p999, 3)})
        rows.sort(key=lambda x: -x["score"])
        best = rows[0] if rows else None
        second = rows[1]["score"] if len(rows) > 1 else 0
        if best:
            best["margin"] = round(best["score"] - second, 3)
        res[src.stem] = {"best": best, "others": rows[1:4]}
        print(f"{src.stem:34} " + (f"{best['stream']} @ {best['start']:8.2f}s  score {best['score']:.3f} "
                                    f"(next {second:.3f}, stream median {best['stream_median']:.3f})" if best else "no match"))
        out_p.write_text(json.dumps(res, indent=1), encoding="utf-8")


def cmd_refine(camp: str, clip: str, stream: Path, coarse: float) -> None:
    root = ROOT / "campaigns" / camp
    src = root / "source" / f"{clip}.mp4"
    fps = 30.0
    cf = feat(frames(src, fps, 0, 4.0))
    sf = feat(frames(stream, fps, coarse - 1.5, 7.0))
    picks, _, _ = best_offsets(cf, sf, top=1)
    k, s = picks[0]
    start = max(0, coarse - 1.5) + k / fps
    print(json.dumps({"clip": clip, "stream": stream.stem, "start": round(start, 3), "score": round(s, 3)}))


def main() -> int:
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if not a:
        sys.exit(__doc__)
    fps = float(sys.argv[sys.argv.index("--fps") + 1]) if "--fps" in sys.argv else 4.0
    if a[0] == "index":
        cmd_index(Path(a[1]), fps)
    elif a[0] == "find":
        only = sys.argv[sys.argv.index("--clips") + 1].split(",") if "--clips" in sys.argv else None
        cmd_find(a[1], [Path(x) for x in a[2:] if x.endswith(".npz")], only)
    elif a[0] == "refine":
        cmd_refine(a[1], a[2], Path(a[3]), float(a[4]))
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
