r"""YouTube Analytics for one channel's Shorts: what the Data API can't show (watch time, how much of each Short is
watched, where the views come from, which countries), read with the same keys post_api.py posts with.

usage: yt_stats.py <channel> [--days 28]            per Short: views, avg % watched, avg seconds, likes, subs gained
       yt_stats.py <channel> sources [--days 28]     views by traffic source (Shorts feed, search, channel page...)
       yt_stats.py <channel> countries [--days 28]   views by country (campaigns pay $0 for some, e.g. IN/PK/BD)
       yt_stats.py <channel> retention <video id>    audience retention curve of one Short (share still watching)

Needs the "YouTube Analytics API" enabled in the same Google Cloud project as YT_CLIENT_ID (setup\API_POSTING.md);
the youtube.readonly scope post_api.py yt-auth already asks for is enough. Keys are read from .env / the environment
and never printed. Not in this API (YouTube Studio only): "Shown in feed" and "Viewed vs. swiped away".
Analytics data lags 24-72 h behind the public view count.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # scripts here run with python -P
import post_api as P  # noqa: E402

A = "https://youtubeanalytics.googleapis.com/v2/reports"
V = "https://www.googleapis.com/youtube/v3/videos"


def get(url: str, tok: str, **params) -> dict:
    r = P.http("GET", url, params=params, headers={"Authorization": f"Bearer {tok}"})
    return next(x for x in r if isinstance(x, dict)) if isinstance(r, tuple) else r


def report(tok: str, days: int, metrics: str, **extra) -> list[list]:
    end = date.today()
    j = get(A, tok, ids="channel==MINE", startDate=str(end - timedelta(days=days)), endDate=str(end), metrics=metrics, **extra)
    return j.get("rows") or []


def titles(tok: str, ids: list[str]) -> dict:
    out = {}
    for i in range(0, len(ids), 50):
        for it in get(V, tok, part="snippet,contentDetails", id=",".join(ids[i:i + 50])).get("items", []):
            out[it["id"]] = (it["snippet"]["title"], it["snippet"]["publishedAt"][:16], it["contentDetails"]["duration"])
    return out


def main() -> int:
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if not a:
        sys.exit(__doc__)
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 28
    if "--days" in sys.argv:
        a = [x for x in a if x != sys.argv[sys.argv.index("--days") + 1]]
    P.read_env()
    tok = P.yt_access(a[0])
    what = a[1] if len(a) > 1 else "videos"
    if what == "videos":
        rows = report(tok, days, "views,averageViewPercentage,averageViewDuration,likes,subscribersGained,estimatedMinutesWatched",
                      dimensions="video", sort="-views", maxResults="200")
        t = titles(tok, [r[0] for r in rows])
        print(f"{'published':16}  {'views':>6} {'avg %':>6} {'avg s':>6} {'likes':>5} {'subs':>4}  title")
        for vid, views, pct, dur, likes, subs, _ in sorted(rows, key=lambda r: t.get(r[0], ("", ""))[1]):
            ti, pub, _ = t.get(vid, ("?", "?", ""))
            print(f"{pub:16}  {views:6} {pct:6.1f} {dur:6} {likes:5} {subs:4}  {ti[:60]}  ({vid})")
        if not rows:
            print("no rows yet (analytics lags 24-72 h, or nothing was watched in the period)")
    elif what == "sources":
        for src, views, mins in report(tok, days, "views,estimatedMinutesWatched", dimensions="insightTrafficSourceType",
                                       sort="-views"):
            print(f"{src:28} {views:6} views  {mins:6} min")
    elif what == "countries":
        rows = report(tok, days, "views", dimensions="country", sort="-views", maxResults="25")
        total = sum(r[1] for r in rows) or 1
        for c, views in rows:
            print(f"{c:4} {views:6}  {100 * views / total:5.1f}%")
    elif what == "retention":
        vid = a[2]
        rows = report(tok, 365, "audienceWatchRatio,relativeRetentionPerformance", dimensions="elapsedVideoTimeRatio",
                      filters=f"video=={vid}")
        print("time %   still watching   vs similar Shorts")
        for x, watch, rel in rows[::5]:
            print(f"{100 * x:5.0f}%   {100 * watch:6.1f}%          {rel:.2f}")
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
