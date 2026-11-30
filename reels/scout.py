r"""Watch the channel's reference accounts: find their outliers, bank the hooks, and map what we haven't made yet.

usage: scout.py add <channel> <pulled_watch.json>    merge freshly read reels of the watchlist accounts
       scout.py build <channel> [--x 5]              write hook_bank and content_map in learn\<channel>\

The watchlist is "watchlist" in channels.json: 3-6 accounts in the channel's niche that post the kind of content
we make (never accounts whose content we couldn't make with allowed footage).

pulled_watch.json, one row per reel/Short read from a watchlist account (numbers only as shown, unknown = null):
[{"account": "example_gaming_page", "platform": "instagram", "url": "https://www.instagram.com/reel/...",
  "posted_at": "2026-11-13", "views": 1580000, "likes": 72200, "comments": 210, "duration_s": 19,
  "caption": "first line of the caption", "pinned": false,
  "hook": "the text on screen in the first 2 seconds, or the first spoken line",     # for outliers: watch it
  "opening": "what the first second shows, in a few words",
  "topic": "example game cinematic", "game": "Example Game", "format": "setup-frame cinematic"}]

An outlier is a reel with at least --x times that account's own median views (default 5; 10+ is marked strong).
Pinned reels are left out of the median, because accounts pin their biggest hits. Accounts with fewer than 5
reels read are skipped: no median to trust.

Writes  learn\<channel>\watch.json         everything read so far (by url; a re-read updates the numbers)
        learn\<channel>\hook_bank.md/.json   how each outlier opens: hook, hook shape, x normal, link. Newest first.
        learn\<channel>\content_map.md/.json per game / topic / format: what worked for them, and whether we made it
The hook bank is for the SHAPE of a hook and the kind of opening shot. Write our own words; never copy a line.
"""
from __future__ import annotations

import json
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from learn import clip_features, hook_pattern, load  # noqa: E402


def cmd_add(channel: str, pulled: Path) -> None:
    store = ROOT / "learn" / channel / "watch.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    rows = {r["url"]: r for r in load(store, []) if r.get("url")}
    new = 0
    for r in load(pulled, []):
        if not r.get("url") or not r.get("account"):
            continue
        new += r["url"] not in rows
        r["read_at"] = datetime.now().strftime("%Y-%m-%d")
        rows[r["url"]] = {**rows.get(r["url"], {}), **{k: v for k, v in r.items() if v is not None}}
    store.write_text(json.dumps(list(rows.values()), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} watched reels stored for {channel} ({new} new)")


def key(s):
    return " ".join(str(s or "").lower().split())


def cmd_build(channel: str, x: float) -> None:
    folder = ROOT / "learn" / channel
    rows = [r for r in load(folder / "watch.json", []) if r.get("views") is not None]
    if not rows:
        sys.exit(f"nothing watched for {channel} yet: read the watchlist first (channel-review skill)")
    by_acc: dict[str, list] = {}
    for r in rows:
        by_acc.setdefault(r["account"], []).append(r)
    out, skipped = [], []
    for acc, rs in by_acc.items():
        base = [r["views"] for r in rs if not r.get("pinned")]
        if len(base) < 5:
            skipped.append(f"{acc} ({len(base)} reels)")
            continue
        m = st.median(base)
        for r in rs:
            r["x_normal"] = round(r["views"] / m, 1) if m else None
            r["account_median"] = int(m)
            if r["x_normal"] and r["x_normal"] >= x:
                out.append(r)
    out.sort(key=lambda r: (r.get("posted_at") or "", r["x_normal"]), reverse=True)

    # ---- hook bank
    bank = []
    for r in out:
        hook = r.get("hook") or (r.get("caption") or "").split("\n")[0]
        bank.append({"hook": hook, "shape": hook_pattern(hook), "opening": r.get("opening"), "x_normal": r["x_normal"],
                     "views": r["views"], "account": r["account"], "posted_at": r.get("posted_at"), "url": r["url"],
                     "game": r.get("game"), "format": r.get("format"), "seen_on_screen": bool(r.get("hook"))})
    (folder / "hook_bank.json").write_text(json.dumps(bank, indent=1, ensure_ascii=False), encoding="utf-8")
    shapes: dict[str, list] = {}
    for b in bank:
        shapes.setdefault(b["shape"], []).append(b["x_normal"])
    L = [f"# Hook bank: {channel}", "",
         f"Built {datetime.now():%Y-%m-%d} from {len(rows)} reels of {len(by_acc)} accounts. An outlier = {x:g}x or more of "
         "that account's own median views. Use the hook SHAPE and the kind of opening shot; write our own words.", ""]
    if skipped:
        L += ["Skipped (too few reels read): " + ", ".join(skipped), ""]
    L += ["## Which hook shapes win there"]
    L += [f"- **{s}**: {len(v)} outliers, median {st.median(v):g}x" for s, v in sorted(shapes.items(), key=lambda kv: -len(kv[1]))] or ["- no outliers yet"]
    L += ["", "## The outliers (newest first)"]
    for b in bank:
        L.append(f"- {b['x_normal']:g}x{' STRONG' if b['x_normal'] >= 10 else ''} ({b['views']:,} views, @{b['account']}, {b['posted_at'] or '?'}): "
                 f"\"{b['hook'][:90]}\" · shape: {b['shape']}"
                 f"{'' if b['seen_on_screen'] else ' (from the caption: watch it to get the real on-screen hook)'}"
                 f"{' · opens on: ' + b['opening'] if b['opening'] else ''} · {b['url']}")
    (folder / "hook_bank.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---- content map: what worked for them vs what we've made
    ours = clip_features(channel)
    made: dict[tuple, int] = {}
    for f in ours:
        t = f.get("tags") or {}
        for dim in ("game", "topic", "format"):
            if t.get(dim):
                made[(dim, key(t[dim]))] = made.get((dim, key(t[dim])), 0) + 1
    cmap = []
    for dim in ("game", "topic", "format"):
        groups: dict[str, list] = {}
        for r in rows:
            if r.get(dim) and r.get("x_normal") is not None:
                groups.setdefault(key(r[dim]), []).append(r)
        for k, rs in groups.items():
            hits = [r for r in rs if r["x_normal"] >= x]
            cmap.append({"kind": dim, "name": rs[0][dim], "their_reels": len(rs), "their_outliers": len(hits),
                         "best_x": max(r["x_normal"] for r in rs), "median_x": round(st.median(r["x_normal"] for r in rs), 1),
                         "we_made": made.get((dim, k), 0),
                         "best_url": max(rs, key=lambda r: r["x_normal"])["url"]})
    cmap.sort(key=lambda c: (c["we_made"] > 0, -c["their_outliers"], -c["best_x"]))
    (folder / "content_map.json").write_text(json.dumps(cmap, indent=1, ensure_ascii=False), encoding="utf-8")
    M = [f"# Content map: {channel}", "",
         "What worked for the watchlist, and whether we've made it. \"We made\" counts our clips whose tags name the same "
         "game / topic / format, so tag every clip. Only make what our footage rules allow.", "",
         "## Worked for them, not made by us yet (best candidates first)",
         "| kind | what | their reels | outliers | best | example |", "|---|---|---|---|---|---|"]
    M += [f"| {c['kind']} | {c['name']} | {c['their_reels']} | {c['their_outliers']} | {c['best_x']:g}x | {c['best_url']} |"
          for c in cmap if not c["we_made"] and c["their_outliers"]] or ["| - | nothing yet | | | | |"]
    M += ["", "## Already made by us", "| kind | what | our clips | their outliers | their best |", "|---|---|---|---|---|"]
    M += [f"| {c['kind']} | {c['name']} | {c['we_made']} | {c['their_outliers']} | {c['best_x']:g}x |" for c in cmap if c["we_made"]] or ["| - | nothing matched | | | |"]
    M += ["", "## Tried by them without an outlier (low priority)"]
    M += [f"- {c['kind']}: {c['name']} ({c['their_reels']} reels, best {c['best_x']:g}x)" for c in cmap
          if not c["we_made"] and not c["their_outliers"]][:20] or ["- none"]
    (folder / "content_map.md").write_text("\n".join(M) + "\n", encoding="utf-8")
    print("\n".join(L[:40]))
    print()
    print("\n".join(M[:22]))


def main() -> None:
    a = [v for v in sys.argv[1:] if not v.startswith("--")]
    x = float(sys.argv[sys.argv.index("--x") + 1]) if "--x" in sys.argv else 5.0
    if len(a) >= 3 and a[0] == "add":
        cmd_add(a[1], Path(a[2]))
    elif len(a) >= 2 and a[0] == "build":
        cmd_build(a[1], x)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
