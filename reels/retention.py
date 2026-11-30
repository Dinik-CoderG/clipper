r"""Where viewers leave a clip: read its audience-retention curve and name what was on screen at each drop.

usage: retention.py <campaign> <clip id> --csv <retention.csv>
       retention.py <campaign> <clip id> --points "0:100,1:74,2:66,5:58,10:44,15:39"
       add --channel <channel> to also save the result in learn\<channel>\retention\<clip id>.json

The curve comes from YouTube Studio (Analytics -> the Short -> Engagement -> audience retention) or from a
reel's own insights on Instagram (the retention chart under "Views"; it is in the Instagram app, and on
instagram.com when the web shows it; the Business Suite content table does not have it). Either the downloaded
export (two columns: position in seconds or percent, and percent still watching; ask the user before downloading
it), or --points typed from the chart: "seconds:percent" pairs read off by hovering or from a screenshot the user
sends, 8 or more. When no curve can be read, use average play time against length (learn.py).

Reports three different problems, each with its own fix:
  OPENING   percent lost in the first 3 seconds (the hook and first frame)
  DROPS     the steepest single falls, with the beat from edit.json that was on screen: its number, label
            and caption words. That beat, or the cut into it, is what to change in a remake.
  BLEED     the steady loss per second through the rest (pace: beats too long, or nothing new to look at)

The opening / drops / bleed split follows retention.py in jakeschincariol/youtube-agent-skill (MIT licence,
(c) 2026 Jake Schincariol). This version is rewritten for short clips and reads our edit.json.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import campaign  # noqa: E402

OPEN_S = 3.0


def load_csv(path: Path) -> list[tuple[float, float]]:
    rows = []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for r in csv.reader(fh):
            vals = []
            for c in r:
                try:
                    vals.append(float(c.strip().replace("%", "").replace(",", "")))
                except ValueError:
                    pass
            if len(vals) >= 2:
                rows.append((vals[0], vals[1]))
    return rows


def beats_timeline(root: Path, clip: str) -> tuple[list[dict], float | None]:
    """Each beat's place in the finished clip (seconds), from edit.json."""
    try:
        edits = json.loads((root / "edit.json").read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return [], None
    e = next((c for c in edits if isinstance(c, dict) and c.get("id") == clip), None)
    if not e:
        return [], None
    out, t = [], 0.0
    for i, b in enumerate(e.get("beats", []), 1):
        d = (b["end"] - b["start"]) / max(0.5, min(2.0, b.get("speed", 1.0)))
        out.append({"beat": i, "from": round(t, 2), "to": round(t + d, 2), "label": b.get("label") or "",
                    "text": (b.get("text") or "")[:80], "len": round(d, 2)})
        t += d
    return out, (round(t, 2) if out else None)


def main() -> int:
    a = sys.argv[1:]

    def opt(name):
        return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else None
    pos = [x for i, x in enumerate(a) if not x.startswith("--") and (i == 0 or a[i - 1] not in ("--csv", "--points", "--channel", "--duration"))]
    if len(pos) < 2 or not (opt("--csv") or opt("--points")):
        sys.exit(__doc__)
    root, clip = campaign.resolve(pos[0]), pos[1]
    if opt("--csv"):
        rows = load_csv(Path(opt("--csv")))
    else:
        rows = [tuple(float(v) for v in p.split(":")) for p in opt("--points").replace(" ", "").split(",") if ":" in p]
    rows.sort()
    if len(rows) < 8:
        sys.exit("need at least 8 points of the curve")
    beats, length = beats_timeline(root, clip)
    length = float(opt("--duration")) if opt("--duration") else length
    xs, ys = [r[0] for r in rows], [r[1] for r in rows]
    if max(xs) <= 100.5 and (length is None or max(xs) > length * 1.5):     # position given in percent
        if not length:
            sys.exit("the curve is in percent of the clip: add --duration <seconds> (clip not found in edit.json)")
        xs = [x / 100 * length for x in xs]
    start = ys[0] or 100.0
    opening = start - min(y for x, y in zip(xs, ys) if x <= OPEN_S)
    falls = sorted(((ys[i - 1] - ys[i]) / max(xs[i] - xs[i - 1], 0.25), xs[i - 1], xs[i], ys[i - 1] - ys[i])
                   for i in range(1, len(xs)) if xs[i - 1] >= OPEN_S)
    drops = []
    for rate, x0, x1, lost in reversed(falls[-4:]):
        if lost < 1.5:
            continue
        b = next((b for b in beats if b["from"] <= x0 < b["to"]), None)
        drops.append({"from_s": round(x0, 1), "to_s": round(x1, 1), "lost_pct": round(lost, 1), "beat": b})
    rest = [(x, y) for x, y in zip(xs, ys) if x >= OPEN_S]
    bleed = (rest[0][1] - rest[-1][1]) / max(rest[-1][0] - rest[0][0], 1) if len(rest) >= 2 else 0.0
    out = {"clip": clip, "campaign": root.name, "length_s": length, "points": len(rows),
           "opening_lost_pct": round(opening, 1), "still_watching_at_end_pct": round(ys[-1], 1),
           "bleed_pct_per_s": round(bleed, 2), "drops": drops}

    print(f"{clip}: {len(rows)} points" + (f", {length:g} s clip" if length else ""))
    print(f"OPENING  lost {opening:.0f}% in the first {OPEN_S:g} s"
          + ("  <- the hook or first frame is the problem" if opening >= 35 else ""))
    for d in drops:
        b = d["beat"]
        where = (f"beat {b['beat']} ({b['len']:g} s long" + (f", label \"{b['label']}\"" if b["label"] else "")
                 + (f", says \"{b['text']}\"" if b["text"] else "") + ")") if b else "no beat found in edit.json"
        print(f"DROP     {d['lost_pct']:g}% left between {d['from_s']:g} s and {d['to_s']:g} s: {where}")
    if not drops:
        print("DROP     no single steep fall after the opening")
    print(f"BLEED    {bleed:.1f}% a second after the opening"
          + ("  <- pace: shorten the long beats" if bleed >= 2.5 else ""))
    print(f"END      {ys[-1]:.0f}% still watching")
    if opt("--channel"):
        dst = campaign.TOOL.parent / "learn" / opt("--channel") / "retention"
        dst.mkdir(parents=True, exist_ok=True)
        (dst / f"{clip}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"saved {dst / (clip + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
