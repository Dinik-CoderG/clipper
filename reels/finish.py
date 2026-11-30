r"""Last step before a clip may be approved: make its sound the level the apps expect, and check the file and the
text placement against what each app accepts and covers.

usage: finish.py <campaign> [clip id ...] [--check-only]
For every clips\<id>.mp4 (all of them when none is named):
  LOUDNESS  measures the sound (EBU R128). Outside -14 LUFS +/- 2, or peaking above -1 dBTP, it is normalised to
            -14 LUFS / -1 dBTP in two passes. Only the audio is re-encoded (AAC 256k); the picture is copied
            bit for bit, so quality doesn't change. A silent clip, or one whose campaign asks for the app's own
            sound to be attached ("audio": "platform" on the post or "mute": true on the clip), is left alone.
  FILE      1080x1920, H.264 + AAC in mp4, 60 fps or less, SDR, within the length each planned platform takes
            (Reels 90 s, Shorts 180 s, TikTok 600 s); FAIL when a platform would reject or downgrade it.
  SAFE ZONE where the text sits (clips\layout.json, written by edit_viral.py) against what the apps draw on top:
            the caption block along the bottom and the button column on the lower right are FAIL, the header
            along the top and the left edge are WARN. Fix in edit.json or re-render; never post text under a button.
Writes clips\finish.json and exits 1 when any clip has a FAIL. post_api.py refuses a clip with a FAIL.

The loudness targets, platform limits and safe zones follow the tables in kajisho5/ffmpeg-skill (MIT licence,
(c) kajisho5); the code here is our own.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import campaign  # noqa: E402

W, H = 1080, 1920
LUFS, LUFS_TOL, TP, LRA = -14.0, 2.0, -1.0, 11.0
MAX_S = {"instagram": 90, "youtube": 180, "tiktok": 600}
TOP = {"instagram": 0.13, "youtube": 0.15, "tiktok": 0.125}     # the app header, as a share of the height
SAFE_BOTTOM, SAFE_RIGHT, SAFE_LEFT = int(H * 0.78), int(W * 0.83), int(W * 0.06)
QUIET = -35.0                   # quieter than this is treated as "meant to be near-silent": boosting it adds hiss
COLUMN_FROM = H // 2            # the button column sits on the right of the lower half


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return default


def probe(p: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
                         capture_output=True, text=True).stdout
    return json.loads(out or "{}")


def measure(p: Path, extra: list[str] | None = None) -> dict | None:
    """One loudnorm analysis pass; None when the clip has no measurable sound."""
    af = f"loudnorm=I={LUFS}:TP={TP}:LRA={LRA}:print_format=json"
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-vn", "-af", af, "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        return None
    d = json.loads(m.group(0))
    try:
        return {k: float(d[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (ValueError, KeyError):          # "-inf": silence
        return None


def normalise(p: Path, m: dict) -> None:
    af = (f"loudnorm=I={LUFS}:TP={TP}:LRA={LRA}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    tmp = p.with_name(p.stem + ".loud.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(p), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", af,
                    "-ar", "48000", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(tmp)], check=True)
    os.replace(tmp, p)


def check_file(info: dict, platforms: list[str]) -> tuple[list[str], list[str]]:
    fail, warn = [], []
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        return ["no video stream"], warn
    if (v.get("width"), v.get("height")) != (W, H):
        fail.append(f"picture is {v.get('width')}x{v.get('height')}, not {W}x{H}")
    if v.get("codec_name") != "h264":
        fail.append(f"video codec is {v.get('codec_name')}, not H.264")
    if v.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        fail.append(f"pixel format {v.get('pix_fmt')}: apps expect 8-bit 4:2:0")
    if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        fail.append("HDR video: Reels and TikTok take SDR only")
    try:
        n, d = (v.get("avg_frame_rate") or "0/1").split("/")
        fps = float(n) / float(d or 1)
    except Exception:  # noqa: BLE001
        fps = 0
    if fps > 60.5:
        fail.append(f"{fps:.0f} fps is above 60")
    if a and a.get("codec_name") != "aac":
        warn.append(f"audio codec is {a.get('codec_name')}, not AAC")
    dur = float(info.get("format", {}).get("duration") or 0)
    if dur < 3:
        fail.append(f"{dur:.1f} s is under the 3 s the apps accept")
    for pl in platforms:
        if pl in MAX_S and dur > MAX_S[pl]:
            fail.append(f"{dur:.0f} s is over {pl}'s {MAX_S[pl]} s for a short")
    return fail, warn


def check_layout(cards: list[dict], platforms: list[str]) -> tuple[list[str], list[str]]:
    fail, warn = set(), set()
    safe_top = int(H * max(TOP.get(p, 0.13) for p in platforms))
    for c in cards:
        x0, y0, x1, y1 = c["box"]
        name = re.sub(r"_\d+(_\d+)?$", "", c["card"])
        panel = name in ("cta", "blank")                       # full-width cards: the box is the card, not its words
        if y1 > SAFE_BOTTOM and not panel:
            fail.add(f"{name} text reaches y={y1}: the apps' caption block covers everything below {SAFE_BOTTOM}")
        if x1 > SAFE_RIGHT and y1 > COLUMN_FROM and not panel:
            fail.add(f"{name} text reaches x={x1} in the lower half: the button column covers x>{SAFE_RIGHT}")
        if y0 < safe_top - 40 and not panel:
            warn.add(f"{name} starts at y={y0}: the app header can cover the top {safe_top} px")
        if x0 < SAFE_LEFT - 24 and not panel:
            warn.add(f"{name} starts at x={x0}: keep text {SAFE_LEFT} px from the left edge")
    return sorted(fail), sorted(warn)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    root = campaign.resolve(args[0])
    only = set(args[1:])
    check_only = "--check-only" in sys.argv
    posts = load(root / "plan" / "posts.json", [])
    edits = {c.get("id"): c for c in load(root / "edit.json", []) if isinstance(c, dict)}
    layout = load(root / "clips" / "layout.json", {})
    out = load(root / "clips" / "finish.json", {})
    bad = 0
    for clip in sorted((root / "clips").glob("*.mp4")):
        cid = clip.stem
        if cid.endswith(".loud") or (only and cid not in only):
            continue
        mine = [p for p in posts if Path(p.get("file", "")).stem == cid]
        platforms = sorted({pl for p in mine for pl in p.get("platforms", [])}) or ["instagram"]
        app_sound = any(p.get("audio") == "platform" for p in mine) or bool(edits.get(cid, {}).get("mute"))
        res = {"fail": [], "warn": [], "loudness": None}
        m = None if app_sound else measure(clip)
        if app_sound:
            res["loudness"] = "left alone: the app's own sound is attached when posting"
        elif m is None:
            res["loudness"] = "no sound to measure"
        elif m["input_i"] < QUIET:
            res["loudness"] = f"left alone: nearly silent ({m['input_i']:.1f} LUFS)"
            res["warn"].append("the clip's sound is nearly silent: check that this is intended")
        else:
            sig = f"{clip.stat().st_size}"
            done = (out.get(cid) or {}).get("normalised") == sig      # already normalised: never re-encode it twice
            off = abs(m["input_i"] - LUFS) > LUFS_TOL or m["input_tp"] > TP + 0.1
            if done:
                res["normalised"] = sig
                res["loudness"] = f"normalised earlier: {m['input_i']:.1f} LUFS, peak {m['input_tp']:.1f} dBTP"
            elif off and not check_only:
                normalise(clip, m)
                m2 = measure(clip) or m
                res["normalised"] = f"{clip.stat().st_size}"
                res["loudness"] = f"normalised: {m['input_i']:.1f} -> {m2['input_i']:.1f} LUFS, peak {m2['input_tp']:.1f} dBTP"
                if abs(m2["input_i"] - LUFS) > LUFS_TOL + 1:
                    res["warn"].append(f"still {m2['input_i']:.1f} LUFS after normalising (very short or very dynamic sound)")
            elif off:
                res["fail"].append(f"sound is {m['input_i']:.1f} LUFS, peak {m['input_tp']:.1f} dBTP: run finish.py without --check-only")
                res["loudness"] = f"{m['input_i']:.1f} LUFS"
            else:
                res["loudness"] = f"ok: {m['input_i']:.1f} LUFS, peak {m['input_tp']:.1f} dBTP"
        f1, w1 = check_file(probe(clip), platforms)
        if cid in layout:
            f2, w2 = check_layout(layout[cid], platforms)
        else:
            f2, w2 = [], ["no layout recorded for this clip (rendered before the safe-zone check): re-render to check text placement"]
        res["fail"] += f1 + f2
        res["warn"] += w1 + w2
        res["status"] = "FAIL" if res["fail"] else "WARN" if res["warn"] else "PASS"
        out[cid] = res
        bad += bool(res["fail"])
        print(f"{res['status']:4} {cid} · sound {res['loudness']}")
        for line in res["fail"]:
            print(f"     FAIL {line}")
        for line in res["warn"]:
            print(f"     warn {line}")
    (root / "clips" / "finish.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
