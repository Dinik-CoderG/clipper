r"""The learning loop: join each post's results with how the clip was made, and write the channel's playbook.

usage: learn.py add <channel> <pulled.json>     merge freshly pulled metrics into learn\<channel>\posts.json
       learn.py build <channel>                 write learn\<channel>\playbook.md and playbook.json
       learn.py lesson <channel> <post url> "<one lesson>"    record the one lesson from a hit or a flop

Hits and flops: a post at least 3 days old is a HIT at 3x the channel's usual views or more (and at least 300
views, so a lucky 30-view post on a tiny channel doesn't count), and a FLOP at 0.4x or less. A hit gets three
new versions with different hooks and openings in the next batch; a flop gets one written lesson. Lessons live
in learn\<channel>\lessons.json and are printed in the playbook; the next batch must follow them.

pulled.json (what Claude reads from Instagram Insights / YouTube Studio / Content Rewards), one row per post:
[{"platform": "instagram", "url": "https://www.instagram.com/reel/...", "posted_at": "2026-11-16 20:30",
  "caption": "first line...", "duration_s": 12.3,
  "views": 1840, "reach": 1500, "avg_watch_s": 6.1, "watch_pct": 49, "likes": 60, "comments": 4,
  "shares": 12, "saves": 3, "follows": 2, "skip_rate": null,          # YouTube: "swiped away" %
  "cr_views": 1800, "cr_status": "pending" | "paid" | "rejected" | null, "cr_earned": 0}]
Unknown = null. Rows are matched by url, so pulling again updates the numbers (keep the latest).

How a post is matched to its clip: campaigns\*\plan\posts.json of the same channel, by scheduled.json url if
present, else by date (+-1 day) and the start of the caption. The clip's edit.json entry gives the features:
length, beats, cuts per 10 s, layout, frame, hook pattern and length, labels, captions, plus any "tags" the
skills wrote on the clip (game, format, footage type, what was being tested).

A flat plan file campaigns\*.csv (columns date or date_ist, time or time_ist, clip, caption) is read too, for
batches planned across several folders. A clip with no beats in edit.json gets its length from clips\<id>.mp4.
Posts that still match nothing are listed in the playbook: fix them (caption or date in the plan), because an
unmatched post teaches nothing about the edit.

Wording audit: the exact words of each post's hook and first caption line, winners (2x usual or more, 300+
views) against the rest. Words and word pairs that keep turning up in winners, and ones that only turn up in
posts that stayed flat, go into the playbook. The stronger ones (4+ posts for a winning word, 8+ for a flat
one) also go into learn\<channel>\priors.json, which find_moments.py reads to nudge its ranking. 3 posts is
the minimum to list a word; under 4 it is marked as a test, not a rule.

The playbook never treats a handful of posts as proof: groups with fewer than 4 posts are listed as "too few
to tell", 4-7 as "early signal", 8+ as "solid".
"""
from __future__ import annotations

import csv
import json
import re
import statistics as st
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return default


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower())[:40].strip()


def hook_pattern(text: str) -> str:
    t = (text or "").lower().replace("*", "")
    if not t.strip():
        return "none"
    if t.startswith("pov"):
        return "pov"
    if re.search(r"\bvs\.?\b", t):
        return "x vs y"
    if re.search(r"\d+ (years?|hours?|days?) (later|ago|of)", t) or "years later" in t or "still" in t:
        return "years later / still"
    if "?" in t:
        return "question"
    if re.search(r"[$\u20b9\u00a3\u20ac]\s?\d|\b\d[\d,.]*\s?(%|k\b|m\b|x\b)", t):
        return "number"
    if re.search(r"^(this is the new|the new|new)\b", t):
        return "reveal"
    if re.search(r"\b(forgot|can't believe|didn't expect|wait for it|watch till)\b", t):
        return "disbelief / wait for it"
    if re.search(r"\b(best|smoothest|most|peak|greatest|craziest)\b", t):
        return "superlative"
    if re.search(r"^(this|that|the|when|how)\b", t):
        return "statement"
    return "other"


def bucket_len(s):
    if s is None:
        return None
    return "under 10 s" if s < 10 else "10-15 s" if s < 15 else "15-25 s" if s < 25 else "25-40 s" if s < 40 else "40 s+"


def probe_len(p: Path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return round(float(out), 1)
    except Exception:  # noqa: BLE001
        return None


STOP = set("""a an the and or but so of to in on at for with from by is are was were be been it its this that these
those he she they we you i his her their our your my me him them as if then than not no yes do does did has have had
will would can could just really very too also all any some out up off over into about after before when while what
who how why where which there here s t re ve ll d m ad gaming watch""".split())


def wording(text: str) -> set[str]:
    """Words, word pairs and the opening two words of a hook or caption line (handles, hashtags, emoji dropped)."""
    line = re.sub(r"https?://\S+|[@#]\w[\w.]*", " ", (text or "").split("\n")[0].lower())
    w = [re.sub(r"'s?$", "", x) for x in re.findall(r"[a-z0-9$][a-z0-9$']*", line.replace("\u2019", "'"))]
    out = {x for x in w if x not in STOP and len(x) >= 3}
    out |= {f"{a} {b}" for a, b in zip(w, w[1:]) if not (a in STOP and b in STOP)}
    if len(w) >= 2:
        out.add(f"opens: {w[0]} {w[1]}")
    return out


def word_audit(posts: list[dict]) -> dict:
    judged = [p for p in posts if p.get("x_usual") is not None and (p.get("age_days") is None or p["age_days"] >= 2)]
    wins = [p for p in judged if p["x_usual"] >= 2 and (p["views"] or 0) >= 300]
    base = len(wins) / len(judged) if judged else 0
    seen: dict[str, list] = {}
    for p in judged:
        for term in wording(p.get("hook", "")) | wording(p.get("caption", "")):
            seen.setdefault(term, []).append(p)
    rows = [{"term": k, "n": len(ps), "wins": sum(p in wins for p in ps),
             "x_usual": med([p["x_usual"] for p in ps])} for k, ps in seen.items() if len(ps) >= 3]
    for r in rows:
        r["rate"] = round(r["wins"] / r["n"], 2)
        r["confidence"] = "solid" if r["n"] >= 8 else "early signal" if r["n"] >= 4 else "test"

    def trim(rs):                         # drop a single word when a pair holding it says the same thing
        keep = []
        for r in rs:
            if any(o is not r and r["term"] in o["term"].split() and (o["n"], o["wins"]) == (r["n"], r["wins"])
                   for o in rs):
                continue
            if r["term"].startswith("opens: ") and any(o["term"] == r["term"][7:] and o["n"] == r["n"] for o in rs):
                continue
            keep.append(r)
        return keep[:15]
    win = trim(sorted([r for r in rows if r["wins"] >= 2 and r["rate"] >= max(2 * base, 0.4)],
                      key=lambda r: (-r["rate"], -r["n"])))
    # a word in a third of all posts is the topic (the game's name), not a wording choice: leave it out
    flat = trim(sorted([r for r in rows if r["wins"] == 0 and 5 <= r["n"] <= len(judged) / 3
                        and not any(x in STOP for x in r["term"].replace("opens: ", "").split())], key=lambda r: -r["n"])) \
        if len(judged) >= 15 and base >= 0.08 else []
    return {"judged": len(judged), "winners": len(wins), "base_rate": round(base, 2), "win": win, "flat": flat}


def clip_features(channel: str) -> list[dict]:
    """Every planned post of this channel with the features of its clip."""
    out, index = [], {}
    for folder in sorted((ROOT / "campaigns").iterdir()):
        if not folder.is_dir() or folder.name.startswith("_"):
            continue
        rules = load(folder / "rules.json", {})
        if rules.get("channel") not in (channel, None):
            continue
        edits = {c["id"]: c for c in load(folder / "edit.json", []) if isinstance(c, dict) and "id" in c}
        sched = {(r.get("id"), r.get("platform")): r for r in load(folder / "scheduled.json", [])}
        need = {}
        for p, v in (rules.get("platforms") or {}).items():
            if v and v.get("per_1k") and v.get("min_payout") is not None:
                need[p] = v["min_payout"] / v["per_1k"] * 1000
        scores = load(folder / "clips" / "scores.json", {})
        for post in load(folder / "plan" / "posts.json", []):
            cid = Path(post.get("file", "")).stem
            e = edits.get(cid, {})
            beats = e.get("beats", [])
            length = sum((b["end"] - b["start"]) / max(0.5, min(2.0, b.get("speed", 1.0))) for b in beats) or None
            if not length and cid and (folder / "clips" / f"{cid}.mp4").exists():
                length = probe_len(folder / "clips" / f"{cid}.mp4")
            f = {"campaign": folder.name, "organic": bool(post.get("organic")) or folder.name.startswith("own_"),
                 "clip": cid, "date": post.get("date"), "time": post.get("time"), "caption": post.get("caption", ""),
                 "hook": e.get("hook") or post.get("hook", ""), "length_s": round(length, 1) if length else None,
                 "beats": len(beats) or None,
                 "cuts_per_10s": round((len(beats) - 1) / length * 10, 1) if length and beats else None,
                 "layout": e.get("layout"), "frame": e.get("frame"),
                 "labels": any(b.get("label") for b in beats), "captions": any(b.get("text") for b in beats),
                 "tags": e.get("tags") or post.get("tags") or {}, "views_to_get_paid": need,
                 "score": (scores.get(cid) or {}).get("score"),
                 "urls": {pl: (sched.get((post.get("id"), pl)) or {}).get("url") for pl in post.get("platforms", [])}}
            out.append(f)
            index[cid] = f
        for cid, e in edits.items():          # clips with no post in this folder's plan: reachable from a flat plan
            if cid not in index:
                beats = e.get("beats", [])
                length = sum((b["end"] - b["start"]) / max(0.5, min(2.0, b.get("speed", 1.0))) for b in beats) or None
                if not length and (folder / "clips" / f"{cid}.mp4").exists():
                    length = probe_len(folder / "clips" / f"{cid}.mp4")
                index[cid] = {"campaign": folder.name, "organic": folder.name.startswith("own_"), "clip": cid,
                              "date": None, "time": None, "caption": "", "hook": e.get("hook", ""),
                              "length_s": round(length, 1) if length else None, "beats": len(beats) or None,
                              "cuts_per_10s": round((len(beats) - 1) / length * 10, 1) if length and beats else None,
                              "layout": e.get("layout"), "frame": e.get("frame"),
                              "labels": any(b.get("label") for b in beats), "captions": any(b.get("text") for b in beats),
                              "tags": e.get("tags") or {}, "views_to_get_paid": need,
                              "score": (scores.get(cid) or {}).get("score"), "urls": {}}
    have = {(f["clip"], f["date"]) for f in out}
    for plan in sorted((ROOT / "campaigns").glob("*.csv")):
        try:
            rows = list(csv.DictReader(plan.open(encoding="utf-8-sig", newline="")))
        except Exception:  # noqa: BLE001
            continue
        for r in rows:
            cid, date = (r.get("clip") or "").strip(), (r.get("date_ist") or r.get("date") or "").strip()
            if cid not in index or (cid, date) in have or not r.get("caption"):
                continue
            f = {**index[cid], "date": date, "time": (r.get("time_ist") or r.get("time") or "").strip(),
                 "caption": r["caption"]}
            if (r.get("type") or "").strip().lower() in ("organic", "campaign"):
                f["organic"] = r["type"].strip().lower() == "organic"
            out.append(f)
            have.add((cid, date))
    return out


def match(row: dict, feats: list[dict]):
    for f in feats:
        if row.get("url") and row["url"] in f["urls"].values():
            return f
    try:
        when = datetime.strptime(row["posted_at"][:10], "%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return None
    cap = norm(row.get("caption", ""))
    for f in feats:
        try:
            d = datetime.strptime(f["date"], "%Y-%m-%d")
        except Exception:  # noqa: BLE001
            continue
        if abs(d - when) <= timedelta(days=1) and cap and (cap[:25] == norm(f["caption"])[:25]):
            return f
    a = set(cap.split()[:7])                  # same day, most of the opening words shared (an emoji or tag moved)
    best, score = None, 0.0
    for f in feats:
        try:
            d = datetime.strptime(f["date"], "%Y-%m-%d")
        except Exception:  # noqa: BLE001
            continue
        b = set(norm(f["caption"]).split()[:7])
        if abs(d - when) <= timedelta(days=1) and len(a) >= 3 and b:
            j = len(a & b) / len(a | b)
            if j > score:
                best, score = f, j
    return best if score >= 0.7 else None


def cmd_add(channel: str, pulled: Path) -> None:
    store = ROOT / "learn" / channel / "posts.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    rows = {r["url"]: r for r in load(store, []) if r.get("url")}
    new = 0
    for r in load(pulled, []):
        if not r.get("url"):
            continue
        new += r["url"] not in rows
        r["pulled_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        rows[r["url"]] = {**rows.get(r["url"], {}), **{k: v for k, v in r.items() if v is not None}}
    store.write_text(json.dumps(list(rows.values()), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} posts stored for {channel} ({new} new)")


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def cmd_build(channel: str) -> None:
    folder = ROOT / "learn" / channel
    rows = load(folder / "posts.json", [])
    if not rows:
        sys.exit(f"no metrics for {channel} yet: pull them first (channel-review skill)")
    feats = clip_features(channel)
    posts = []
    for r in rows:
        f = match(r, feats) or {}
        views = r.get("views")
        hook = f.get("hook") or (r.get("caption") or "").split("\n")[0]
        length = f.get("length_s") or r.get("duration_s")
        hour = None
        try:
            hour = int(r["posted_at"][11:13])
        except Exception:  # noqa: BLE001
            pass
        need = (f.get("views_to_get_paid") or {}).get(r.get("platform"))
        p = {"url": r.get("url"), "platform": r.get("platform"), "posted_at": r.get("posted_at"), "views": views,
             "caption": (r.get("caption") or "").split("\n")[0], "avg_watch_s": r.get("avg_watch_s"),
             "length_s": length,
             "watch_pct": r.get("watch_pct") or (round(100 * r["avg_watch_s"] / length, 1)
                                                 if r.get("avg_watch_s") and length else None),
             "shares_per_1k": round(1000 * r["shares"] / views, 1) if views and r.get("shares") is not None else None,
             "engagement_pct": round(100 * ((r.get("likes") or 0) + (r.get("comments") or 0)) / views, 2) if views else None,
             "follows": r.get("follows"), "paid_line": need,
             "reached_paid_line": (views >= need) if (views is not None and need) else None,
             "cr_status": r.get("cr_status"), "matched": bool(f), "hook": hook,
             "f": {"type": ("organic" if f.get("organic") else "campaign") if f else "unknown",
                   "campaign": f.get("campaign"), "hook pattern": hook_pattern(hook),
                   "hook words": None if not hook else ("up to 6" if len(hook.split()) <= 6 else "7-10" if len(hook.split()) <= 10 else "11+"),
                   "length": bucket_len(length),
                   "cuts": None if f.get("cuts_per_10s") is None else ("static (under 2 per 10 s)" if f["cuts_per_10s"] < 2 else "2-5 per 10 s" if f["cuts_per_10s"] < 5 else "5+ per 10 s"),
                   "layout": f.get("layout"), "frame": f.get("frame"),
                   "labels": f.get("labels") if f else None, "captions on screen": f.get("captions") if f else None,
                   "post hour (IST)": None if hour is None else f"{hour:02d}:00",
                   "pre-publish score": None if f.get("score") is None else ("90+" if f["score"] >= 90 else "80-89" if f["score"] >= 80 else "70-79" if f["score"] >= 70 else "under 70"),
                   "platform": r.get("platform"), **{f"tag: {k}": v for k, v in (f.get("tags") or {}).items()}}}
        posts.append(p)

    base = {pl: med([p["views"] for p in posts if p["platform"] == pl]) for pl in {p["platform"] for p in posts}}
    for p in posts:
        b = base.get(p["platform"])
        p["x_usual"] = round(p["views"] / b, 2) if p["views"] is not None and b else None

    # hits and flops, judged only once a post has had 3 days
    lessons = load(folder / "lessons.json", [])
    learned = {l["url"] for l in lessons}
    hits, flops = [], []
    for p, r in zip(posts, rows):
        age = None
        try:
            t0 = datetime.strptime(r["posted_at"][:16], "%Y-%m-%d %H:%M")
            t1 = datetime.strptime(r.get("pulled_at", "")[:16], "%Y-%m-%d %H:%M")
            age = (t1 - t0).total_seconds() / 86400
        except Exception:  # noqa: BLE001
            pass
        p["age_days"] = None if age is None else round(age, 1)
        p["verdict"] = None
        if age is not None and age >= 3 and p["x_usual"] is not None:
            if p["x_usual"] >= 3 and (p["views"] or 0) >= 300:
                p["verdict"] = "hit"
                hits.append(p)
            elif p["x_usual"] <= 0.4:
                p["verdict"] = "flop"
                flops.append(p)

    status = load(folder / "account_status.json", {})
    limited = {x.get("url") for x in status.get("limited", []) if x.get("url")}
    for p in posts:
        p["limited"] = p["url"] in limited
        if p["limited"]:
            p["verdict"] = "limited"
    hits = [p for p in hits if not p["limited"]]
    flops = [p for p in flops if not p["limited"]]
    audit = word_audit([p for p in posts if not p["limited"]])
    held = sorted([p for p in posts if p["watch_pct"] is not None], key=lambda p: -p["watch_pct"])
    unmatched = [p for p in posts if not p["matched"]]

    groups = {}
    for p in posts:
        for k, v in p["f"].items():
            if v is None:
                continue
            groups.setdefault((k, str(v)), []).append(p)
    table = []
    for (k, v), ps in groups.items():
        n = len(ps)
        table.append({"feature": k, "value": v, "n": n, "x_usual": med([p["x_usual"] for p in ps]),
                      "watch_pct": med([p["watch_pct"] for p in ps]), "shares_per_1k": med([p["shares_per_1k"] for p in ps]),
                      "confidence": "solid" if n >= 8 else "early signal" if n >= 4 else "too few to tell"})
    usable = [t for t in table if t["n"] >= 4 and t["x_usual"] is not None]
    keep = sorted([t for t in usable if t["x_usual"] >= 1.3], key=lambda t: -t["x_usual"])
    drop = sorted([t for t in usable if t["x_usual"] <= 0.6], key=lambda t: t["x_usual"])
    few = sorted([t for t in table if t["n"] < 4], key=lambda t: (t["feature"], t["value"]))
    top = sorted([p for p in posts if p["x_usual"] is not None], key=lambda p: -p["x_usual"])
    paid = [p for p in posts if p["reached_paid_line"] is not None]

    def fmt(x, suffix=""):
        return "-" if x is None else f"{x:g}{suffix}"

    L = [f"# Playbook: {channel}", "",
         f"Built {datetime.now():%Y-%m-%d %H:%M} from {len(posts)} posts ({sum(p['matched'] for p in posts)} matched to their "
         "clip recipe). x usual = views compared with this channel's median on that platform.", ""]
    if len(posts) < 10:
        L += [f"**Only {len(posts)} posts: treat everything below as hints, not rules.**", ""]
    L += ["## Where the channel stands",
          *[f"- {pl}: median {base[pl]:,.0f} views per post" for pl in base if base[pl] is not None],
          f"- median watched: {fmt(med([p['watch_pct'] for p in posts]), '%')} of the clip · "
          f"shares per 1,000 views: {fmt(med([p['shares_per_1k'] for p in posts]))} · "
          f"likes+comments: {fmt(med([p['engagement_pct'] for p in posts]), '%')}"]
    if paid:
        L.append(f"- campaign clips that reached their payout line: {sum(p['reached_paid_line'] for p in paid)} of {len(paid)}")
    if "instagram" in base:
        L += ["", "## Account status (is Instagram recommending this account at all?)"]
    if "instagram" not in base:
        pass
    elif not status:
        L.append("- NOT CHECKED YET. Before reading anything else into flat views, check Account status "
                 "(channel-review skill, step 2a).")
    else:
        rec = status.get("recommendable")
        L.append(f"- checked {status.get('checked', '?')}: "
                 + ("content can be recommended to non-followers" if rec is True else
                    "**CONTENT IS NOT BEING RECOMMENDED to non-followers. Fix this first: no hook or moment "
                    "choice gets past it.**" if rec is False else "could not be read")
                 + (f" (shown as: \"{status['says']}\")" if status.get("says") else ""))
        L += [f"- limited reel: \"{(x.get('caption') or '')[:60]}\": {x.get('reason', '?')} · {x.get('url', '')}"
              for x in status.get("limited", [])]
    L += ["", "## Do more of this (4+ posts, clearly above usual)"]
    L += [f"- **{t['feature']} = {t['value']}**: {t['x_usual']:g}x usual over {t['n']} posts ({t['confidence']}); "
          f"watched {fmt(t['watch_pct'], '%')}, shares/1K {fmt(t['shares_per_1k'])}" for t in keep] or ["- nothing proven yet"]
    L += ["", "## Stop or change (4+ posts, clearly below usual)"]
    L += [f"- **{t['feature']} = {t['value']}**: {t['x_usual']:g}x usual over {t['n']} posts ({t['confidence']})" for t in drop] or ["- nothing proven yet"]
    L += ["", "## Best posts and what they had"]
    for p in top[:5]:
        f = p["f"]
        L.append(f"- {p['x_usual']:g}x ({p['views']:,} views, watched {fmt(p['watch_pct'], '%')}, shares/1K {fmt(p['shares_per_1k'])}): "
                 f"\"{p['hook'][:70]}\" · {f.get('hook pattern')} · {f.get('length') or '?'} · {f.get('cuts') or '?'} · "
                 f"{f.get('post hour (IST)') or '?'} · {p['url']}")
    L += ["", "## Worst posts"]
    for p in top[-3:][::-1] if len(top) > 5 else []:
        f = p["f"]
        L.append(f"- {p['x_usual']:g}x ({p['views']:,} views): \"{p['hook'][:70]}\" · {f.get('hook pattern')} · "
                 f"{f.get('length') or '?'} · {f.get('cuts') or '?'}")
    L += ["", "## Where viewers stay and leave (average play time against clip length)"]
    if len(held) >= 4:
        L += [f"- held longest: {p['watch_pct']:g}% of {fmt(p['length_s'], ' s')} (\"{p['hook'][:60]}\", {p['views']:,} views)" for p in held[:3]]
        L += [f"- lost fastest: {p['watch_pct']:g}% of {fmt(p['length_s'], ' s')} (\"{p['hook'][:60]}\", {p['views']:,} views)" for p in held[-3:][::-1]]
    else:
        L.append(f"- only {len(held)} posts have both a clip length and an average play time: nothing to compare yet")
    L += ["", "## Wording audit (exact words in the hook and first caption line)",
          f"{audit['winners']} winners (2x usual or more, 300+ views) among {audit['judged']} judged posts. "
          "\"test\" = 3 posts only: try it again before believing it.",
          "", "Words that keep turning up in winners:"]
    L += [f"- **{r['term']}**: {r['wins']} of {r['n']} posts won ({r['confidence']})" for r in audit["win"]] or ["- nothing repeats yet"]
    L += ["", "Words that only turn up in posts that stayed flat:"]
    L += [f"- {r['term']}: 0 of {r['n']} posts won ({r['confidence']})" for r in audit["flat"]] or \
         ["- not enough posts or winners to say (needs 15 judged posts)"]
    if unmatched:
        L += ["", f"## Not matched to a clip ({len(unmatched)}): no edit recipe, so nothing learned about the edit",
              *[f"- {p['posted_at']}: \"{p['hook'][:70]}\"" for p in unmatched[:20]]]
    L += ["", "## Hits to remake (3 new hooks each)"]
    L += [f"- {p['x_usual']:g}x ({p['views']:,} views): \"{p['hook'][:70]}\" · {p['url']}"
          f"{'' if p['url'] in learned else ' · LESSON NOT WRITTEN YET'}" for p in hits] or \
         ["- none yet (a hit = 3x usual and 300+ views after 3 days)"]
    L += ["", "## Flops that still need their one lesson"]
    L += [f"- {p['x_usual']:g}x ({p['views']:,} views): \"{p['hook'][:70]}\" · {p['f'].get('hook pattern')} · "
          f"{p['f'].get('length') or '?'} · {p['f'].get('post hour (IST)') or '?'} · {p['url']}"
          for p in flops if p["url"] not in learned] or ["- none waiting"]
    L += ["", "## Lessons so far (the next batch must follow these)"]
    L += [f"- {l['date']} ({l['verdict'] or 'note'}, {l.get('x_usual', '?')}x): {l['lesson']}" for l in lessons[-25:]] or ["- none yet"]
    L += ["", "## Not tested enough (fewer than 4 posts): candidates for the next tests"]
    L += [f"- {t['feature']} = {t['value']} ({t['n']} posts, {fmt(t['x_usual'])}x so far)" for t in few[:25]] or ["- none"]
    L += ["", "## How the skills must use this",
          "- About 70% of the next batch follows \"Do more\"; about 30% are tests that change ONE thing from a proven clip",
          "  (hook pattern, length, cut speed, post hour, frame variant). Write what each test changes in the clip's `tags`.",
          "- Never repeat anything under \"Stop or change\" without changing the thing that failed.",
          "- Watch time and shares outrank raw views when they disagree: Instagram and YouTube rank on them."]
    (folder / "playbook.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    (folder / "playbook.json").write_text(json.dumps({"built": datetime.now().isoformat(timespec="minutes"),
                                                      "posts": posts, "groups": table, "keep": keep, "drop": drop,
                                                      "hits": [p["url"] for p in hits], "flops": [p["url"] for p in flops],
                                                      "lessons": lessons, "wording": audit},
                                                     indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (folder / "priors.json").write_text(json.dumps(
        {"channel": channel, "built": datetime.now().strftime("%Y-%m-%d"), "posts": audit["judged"],
         "win_terms": {r["term"]: r["rate"] for r in audit["win"] if not r["term"].startswith("opens: ") and r["n"] >= 4},
         "lose_terms": {r["term"]: 0 for r in audit["flat"] if not r["term"].startswith("opens: ") and r["n"] >= 8}},
        indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(L))


def cmd_lesson(channel: str, url: str, text: str) -> None:
    folder = ROOT / "learn" / channel
    pb = load(folder / "playbook.json", {})
    post = next((p for p in pb.get("posts", []) if p.get("url") == url), None)
    if not post:
        sys.exit("that url isn't in the playbook: run build first, and copy the url exactly")
    lessons = [l for l in load(folder / "lessons.json", []) if l["url"] != url]
    lessons.append({"url": url, "date": datetime.now().strftime("%Y-%m-%d"), "verdict": post.get("verdict"),
                    "x_usual": post.get("x_usual"), "hook": post.get("hook"), "lesson": " ".join(text.split())})
    (folder / "lessons.json").write_text(json.dumps(lessons, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(lessons)} lessons recorded for {channel}")


def main() -> None:
    a = sys.argv[1:]
    if len(a) >= 3 and a[0] == "add":
        cmd_add(a[1], Path(a[2]))
    elif len(a) >= 2 and a[0] == "build":
        cmd_build(a[1])
    elif len(a) >= 4 and a[0] == "lesson":
        cmd_lesson(a[1], a[2], a[3])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
