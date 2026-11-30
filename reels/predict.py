r"""Pre-publish check: score every finished clip out of 100 and say exactly what to fix. Clips below the channel's
pass mark are not shipped: the skills fix them and render again.

usage: predict.py <campaign> [clip ids] [--min 80] [--json]
Reads   <campaign>\clips\<id>.mp4, <campaign>\edit.json (beats, hook, captions), rules.json (length, channel),
        channels.json ("min_score" per channel, default 80), learn\<channel>\playbook.json (lengths that failed)
Writes  <campaign>\clips\scores.json   {"<id>": {"score", "parts", "weak", "fixes"}}
Exit code 1 when any checked clip is below the pass mark (so a run can't quietly continue).

What the score measures (all from the file itself; nothing here knows the future):
  opening  30  the first second: bright and sharp, something moving or a cut within 1.5 s, hook on screen from
               frame 1, sound from the start. Instagram and YouTube both say viewers decide in the first seconds.
  pacing   25  how long the picture goes without a change (cut, clear movement). Talking clips are allowed
               longer, because the speech carries them. Every stretch that's too long is listed with its seconds.
  hold     15  dead air: seconds with neither movement nor sound; a middle that sags. For clips of 10 s or
               more, 40% of this part is the story arc: open high (not below the clip's own average), a spike
               within the first 10 s, a new peak at least every 8 s, no flat stretch longer than 6 s.
  payoff   15  the strongest moment sits in the second half; no trailing nothing at the end; the end can loop.
  craft    15  captions over speech, readable brightness, a length the brief allows and that hasn't failed on
               this channel before.
It is a rule-based check, not a forecast of views. The learning loop records each clip's score next to its real
results, so after enough posts the playbook shows whether high scores actually do better on this channel.
Honest use: fix the edit (opening shot, cuts, trims, captions). Never add flashes, shakes or noise just to move
the number: that is exactly the low-quality editing the platforms down-rank.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FPS = 6
SW, SH = 90, 160
SR = 8000
WEIGHTS = {"opening": 30, "pacing": 25, "hold": 15, "payoff": 15, "craft": 15}
DEFAULT_MIN = 80


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return default


def clamp(x, lo=0.0, hi=1.0):
    return float(max(lo, min(hi, x)))


def features(path: Path) -> dict:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps={FPS},scale={SW}:{SH}", "-pix_fmt", "rgb24",
                          "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (SW * SH * 3)
    if n < FPS:
        sys.exit(f"can't read {path}")
    v = np.frombuffer(raw[:n * SW * SH * 3], np.uint8).reshape(n, SH, SW, 3).astype(np.float32)
    g = v @ np.array([0.299, 0.587, 0.114], np.float32)
    # the part of the picture that carries the video (a desk frame or bars never change): work inside it
    active = g.std(axis=0) > 6.0
    if active.mean() < 0.04:
        active[:] = True
    d = np.abs(np.diff(g, axis=0))
    motion = np.concatenate([[0.0], d[:, active].mean(axis=1)])
    # what share of the live picture moved clearly: a caption changing is a few percent, a real move is a lot
    moved = np.concatenate([[0.0], (d[:, active] > 14).mean(axis=1)])
    hist = np.stack([np.histogram(f[active], bins=24, range=(0, 255))[0] / max(1, active.sum()) for f in g])
    cut = np.concatenate([[0.0], 0.5 * np.abs(np.diff(hist, axis=0)).sum(axis=1)])
    luma = np.array([f[active].mean() for f in g])
    contrast = np.array([f[active].std() for f in g])
    a = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                       capture_output=True).stdout
    au = np.frombuffer(a, np.int16).astype(np.float32) / 32768.0
    hop = SR // FPS
    k = min(n, len(au) // hop)
    rms = np.sqrt(np.maximum(1e-12, (au[:k * hop].reshape(k, hop) ** 2).mean(axis=1))) if k else np.zeros(0)
    db = np.full(n, -90.0)
    db[:k] = 20 * np.log10(np.maximum(rms, 1e-5))
    return {"n": n, "dur": n / FPS, "motion": motion, "moved": moved, "cut": cut, "luma": luma, "contrast": contrast,
            "db": db, "first": g[0], "last": g[-1], "active": active}


def beat_times(clip: dict) -> list[tuple[float, float]]:
    out, t = [], 0.0
    for b in clip.get("beats", []):
        d = (float(b["end"]) - float(b["start"])) / max(0.5, min(2.0, float(b.get("speed", 1.0))))
        out.append((t, t + d))
        t += d
    return out


def which_beat(bt, t):
    for i, (a, b) in enumerate(bt):
        if a - 0.05 <= t < b:
            return i
    return len(bt) - 1 if bt else None


def score_clip(path: Path, clip: dict, rules: dict, playbook: dict) -> dict:
    f = features(path)
    n, dur = f["n"], f["dur"]
    beats = clip.get("beats", [])
    bt = beat_times(clip)
    talking = any(b.get("words") for b in beats) or clip.get("layout") in ("speaker", "stack")
    cta = float(clip.get("cta_secs", 0) or 0) if clip.get("cta") else 0.0
    body = max(FPS, int((dur - cta) * FPS))            # the end card isn't judged as content
    sec = lambda i: round(i / FPS, 1)                  # noqa: E731
    weak, fixes, parts = [], [], {}

    # a "change" = a cut to a new shot, or a sudden burst of movement. A slow pan or a caption swapping is not
    # one: a single long shot with a drifting camera is exactly what viewers swipe.
    is_cut = f["cut"] > 0.30
    mv = f["moved"]
    base = np.array([np.median(mv[max(0, i - FPS):i]) if i else 0.0 for i in range(n)])
    is_move = (mv > 0.30) & (mv > 2.5 * base + 0.05)
    change = is_cut | is_move
    for a, _ in bt[1:]:                 # the edit's own cuts are certain (a jump cut on one speaker barely
        i = int(round(a * FPS))         # changes the picture, so pixels alone would miss it)
        if 0 < i < n:
            change[i] = True

    # ---- opening (first second, and the first change)
    o = slice(0, FPS)
    bright = clamp(f["luma"][o].mean() / 70) * clamp(f["contrast"][o].mean() / 32)
    first_change = next((i for i in range(1, min(n, 4 * FPS)) if change[i]), None)
    moving = clamp(mv[1:FPS + 1].mean() / 0.10)
    early = 1.0 if (first_change is not None and first_change <= 1.5 * FPS) else (0.55 if first_change is not None and first_change <= 2.5 * FPS else 0.2)
    live = max(moving, early) if not talking else max(moving, early, 0.85)
    hook = clip.get("hook") or ""
    hook_ok = 1.0 if hook and len(hook.replace("*", "").split()) <= 12 else (0.6 if hook else 0.0)
    sound = 1.0 if f["db"][:max(1, FPS // 2)].max() > -42 else 0.3
    parts["opening"] = round(100 * (0.30 * bright + 0.30 * live + 0.25 * hook_ok + 0.15 * sound))
    if bright < 0.7:
        weak.append({"from": 0.0, "to": 1.0, "why": "the first second is dark or flat"})
        fixes.append({"beat": 0, "do": "open on a brighter, clearer shot, or set \"bright\" on beat 1"})
    if live < 0.6:
        weak.append({"from": 0.0, "to": sec(first_change or 2 * FPS), "why": "nothing moves or cuts at the start"})
        fixes.append({"beat": 0, "do": "start on the shot with the most movement or the payoff itself, and keep beat 1 under 1.5 s"})
    if hook_ok < 1:
        fixes.append({"beat": 0, "do": "add a hook of 12 words or fewer, on screen from frame 1" if not hook else "shorten the hook to 12 words or fewer"})
    if sound < 1:
        fixes.append({"beat": 0, "do": "the clip starts silent: start on sound or speech"})

    # ---- pacing: stretches with no change
    limit = 4.5 if talking else 2.8
    idx = [0] + [i for i in range(1, body) if change[i]] + [body]
    gaps = [(a, b) for a, b in zip(idx, idx[1:]) if (b - a) / FPS > limit]
    over = sum((b - a) / FPS - limit for a, b in gaps)
    worst = max([(b - a) / FPS for a, b in zip(idx, idx[1:])] or [0])
    parts["pacing"] = round(100 * clamp(1 - over / max(2.0, 0.30 * dur)) * clamp(1.15 - max(0.0, worst - limit) / (3 * limit)))
    for a, b in gaps:
        i = which_beat(bt, a / FPS + 0.2)
        weak.append({"from": sec(a), "to": sec(b), "why": f"{(b - a) / FPS:.1f} s with no cut and no clear movement"})
        fixes.append({"beat": i, "do": f"split or shorten this beat (limit {limit:g} s without a change): cut to another shot, "
                                       "or trim it"})

    # ---- hold: dead air and a sagging middle
    quiet = f["db"] < -45
    still = f["moved"] < 0.02
    dead = (quiet & still)[:body]
    dead_s = dead.sum() / FPS
    third = max(1, body // 3)
    e = f["moved"][:body] + 0.02 * (f["db"][:body] > -40)
    sag = clamp(e[third:2 * third].mean() / max(1e-6, 0.5 * (e[:third].mean() + e[2 * third:].mean())), 0, 1.2)
    parts["hold"] = round(100 * clamp(1 - dead_s / max(1.5, 0.2 * dur)) * (0.6 + 0.4 * clamp(sag)))
    if dur - cta >= 10:
        # story arc: per-second energy as a percentile of this clip's own seconds
        ns = body // FPS
        mv_s = f["moved"][:ns * FPS].reshape(ns, FPS).mean(axis=1)
        db_s = f["db"][:ns * FPS].reshape(ns, FPS).mean(axis=1)
        ch_s = change[:ns * FPS].reshape(ns, FPS).max(axis=1)
        rk = lambda x: np.argsort(np.argsort(x, kind="stable"), kind="stable") / max(1, len(x) - 1)  # noqa: E731
        en = 0.45 * rk(mv_s) + 0.35 * rk(db_s) + 0.20 * ch_s
        en = rk(en)
        start, spike = float(en[:2].mean()), float(en[2:10].max())
        blocks = [en[i:i + 8] for i in range(10, ns, 8) if len(en[i:i + 8]) >= 3]
        repeak = float(np.mean([b.max() >= 0.8 for b in blocks])) if blocks else 1.0
        flat = run = flat_at = 0
        for i, x in enumerate(en):
            run = run + 1 if x < 0.5 else 0
            if run > flat:
                flat, flat_at = run, i - run + 1
        arc = (0.30 * clamp(start / 0.6) + 0.30 * clamp(spike / 0.9) + 0.25 * repeak
               + 0.15 * clamp(1 - max(0, flat - 6) / 10))
        parts["arc"] = round(100 * arc)
        parts["hold"] = round(0.6 * parts["hold"] + 0.4 * 100 * arc)
        if start < 0.4:
            weak.append({"from": 0.0, "to": 2.0, "why": "opens below the clip's own average energy"})
            fixes.append({"beat": 0, "do": "open on a stronger moment: start mid-action, at the point you'd normally reach a few seconds in"})
        if flat > 6:
            weak.append({"from": float(flat_at), "to": float(flat_at + flat), "why": f"flat for {flat} s: no peak"})
            fixes.append({"beat": which_beat(bt, flat_at + 1.0), "do": "cut this stretch down or bring a peak forward into it"})
    if dead_s > 1.0:
        runs, s0 = [], None
        for i, x in enumerate(dead):
            if x and s0 is None:
                s0 = i
            if (not x or i == len(dead) - 1) and s0 is not None:
                if i - s0 >= FPS:
                    runs.append((s0, i))
                s0 = None
        for a, b in runs[:4]:
            weak.append({"from": sec(a), "to": sec(b), "why": "silent and still"})
            fixes.append({"beat": which_beat(bt, a / FPS + 0.1), "do": "trim the silent, still part of this beat"})

    # ---- payoff and ending
    w = max(1, FPS)
    energy = np.convolve(f["moved"][:body] + 0.5 * f["cut"][:body], np.ones(w) / w, mode="same")
    peak = int(np.argmax(energy)) / max(1, body)
    late = max(0.45, clamp((peak - 0.15) / 0.40)) if not talking else 0.85
    tail = f["moved"][max(0, body - FPS):body].mean() < 0.01 and f["db"][max(0, body - FPS):body].max() < -45
    h0 = np.histogram(f["first"][f["active"]], bins=24, range=(0, 255))[0]
    h1 = np.histogram(f["last"][f["active"]], bins=24, range=(0, 255))[0]
    loop = 1 - 0.5 * np.abs(h0 / max(1, h0.sum()) - h1 / max(1, h1.sum())).sum()
    parts["payoff"] = round(100 * (0.6 * late + 0.25 * (0.0 if tail else 1.0) + 0.15 * clamp(loop / 0.7)))
    if late <= 0.45:
        weak.append({"from": 0.0, "to": sec(body), "why": "the strongest moment comes early and the rest fades"})
        fixes.append({"beat": None, "do": "reorder so the clip builds: tease the payoff in beat 1, then deliver it in the last third"})
    if tail:
        weak.append({"from": sec(body - FPS), "to": sec(body), "why": "ends on a still, silent second"})
        fixes.append({"beat": len(bt) - 1 if bt else None, "do": "trim the dead second at the end (before the end card)"})

    # ---- craft: captions on speech, brightness overall, length
    spoken = [b for b in beats if b.get("words")]
    cap = 1.0
    if talking and beats:
        cap = sum(1 for b in spoken if not b.get("text_only")) / max(1, len([b for b in beats if not b.get("mute")]))
    elif beats:
        cap = clamp(0.6 + 0.4 * sum(1 for b in beats if b.get("text") or b.get("label")) / len(beats))
    vis = clamp(np.percentile(f["luma"][:body], 25) / 55)
    length_ok, why_len = 1.0, None
    L = rules.get("length") or {}
    if L.get("min") and dur < L["min"]:
        length_ok, why_len = 0.0, f"shorter than the brief's minimum ({L['min']} s)"
    if L.get("max") and dur > L["max"]:
        length_ok, why_len = 0.0, f"longer than the brief's maximum ({L['max']} s)"
    bucket = "under 10 s" if dur < 10 else "10-15 s" if dur < 15 else "15-25 s" if dur < 25 else "25-40 s" if dur < 40 else "40 s+"
    for grp in playbook.get("groups", []):
        if grp.get("feature") == "length" and grp.get("value") == bucket and grp.get("n", 0) >= 4 and (grp.get("x_usual") or 1) <= 0.6 and length_ok:
            length_ok, why_len = 0.5, f"{bucket} clips have done badly on this channel ({grp['x_usual']}x usual over {grp['n']} posts)"
    parts["craft"] = round(100 * (0.40 * clamp(cap) + 0.25 * vis + 0.35 * length_ok))
    if cap < 0.8:
        fixes.append({"beat": None, "do": "add captions: speech needs word captions, silent beats a 2-5 word line or label"})
    if vis < 0.7:
        fixes.append({"beat": None, "do": "parts of the clip are too dark for a phone: brighten those beats or swap the shots"})
    if why_len:
        weak.append({"from": 0.0, "to": sec(n), "why": why_len})
        fixes.append({"beat": None, "do": "change the clip's length: " + why_len})

    total = round(sum(parts[k] * WEIGHTS[k] for k in WEIGHTS) / 100)
    return {"score": int(total), "parts": parts, "seconds": round(dur, 1), "talking": bool(talking),
            "first_change_s": None if first_change is None else sec(first_change), "longest_static_s": round(worst, 1),
            "weak": weak, "fixes": fixes}


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    root = Path(args[0])
    if not root.exists():
        root = ROOT / "campaigns" / args[0]
    rules = load(root / "rules.json", {})
    channel = rules.get("channel")
    ch = next((c for c in load(ROOT / "channels.json", []) if c.get("id") == channel), {})
    minimum = DEFAULT_MIN
    if "--min" in sys.argv:
        minimum = int(sys.argv[sys.argv.index("--min") + 1])
        args = [a for a in args if a != str(minimum)]
    elif ch.get("min_score") is not None:
        minimum = int(ch["min_score"])
    playbook = load(ROOT / "learn" / str(channel) / "playbook.json", {}) if channel else {}
    clips = {c["id"]: c for c in load(root / "edit.json", []) if isinstance(c, dict) and "id" in c}
    want = args[1:]
    store = load(root / "clips" / "scores.json", {})
    rows = []
    for p in sorted((root / "clips").glob("*.mp4")):
        if want and not any(p.stem.startswith(w) for w in want):
            continue
        r = score_clip(p, clips.get(p.stem, {}), rules, playbook)
        r["passed"] = r["score"] >= minimum
        r["attempts"] = int(store.get(p.stem, {}).get("attempts", 0)) + 1
        store[p.stem] = r
        rows.append((p.stem, r))
    (root / "clips" / "scores.json").write_text(json.dumps(store, indent=1, ensure_ascii=False), encoding="utf-8")
    if "--json" in sys.argv:
        print(json.dumps(dict(rows), indent=1, ensure_ascii=False))
    else:
        print(f"pass mark {minimum}")
        for cid, r in rows:
            print(f"{'PASS' if r['passed'] else 'FIX '} {r['score']:3d}  {cid}  ({r['seconds']} s)  " +
                  "  ".join(f"{k} {v}" for k, v in r["parts"].items()))
            if not r["passed"]:
                for w in r["weak"]:
                    print(f"        {w['from']:5.1f}-{w['to']:5.1f} s  {w['why']}")
                for x in r["fixes"]:
                    where = "clip" if x["beat"] is None else f"beat {x['beat'] + 1}"
                    print(f"        -> {where}: {x['do']}")
    sys.exit(0 if all(r["passed"] for _, r in rows) else 1)


if __name__ == "__main__":
    main()
