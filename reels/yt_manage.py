r"""Manage a channel's not-yet-public YouTube uploads: list what is scheduled, take an upload off the schedule
(private, no publish time), or move its publish time. Never touches a video that is already public.

usage: yt_manage.py <channel> list
       yt_manage.py <channel> private <video id> [...]              off the schedule; stays private, nothing deleted
       yt_manage.py <channel> reschedule <video id> "2026-12-07 21:45"   new publish time, IST
Needs the youtube.force-ssl scope: run `post_api.py yt-auth <channel>` once after updating (it now asks for it), and
put the new YT_REFRESH_TOKEN__<CHANNEL> where the scripts read it. Run only for changes the owner said yes to.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))  # scripts here run with python -P
import post_api as P  # noqa: E402

V = "https://www.googleapis.com/youtube/v3/videos"
IST = ZoneInfo("Asia/Kolkata")


def call(method: str, url: str, tok: str, params: dict, body: dict | None = None) -> dict:
    r = P.http(method, url, params=params, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
               body=json.dumps(body).encode() if body is not None else None)
    return next(x for x in r if isinstance(x, dict)) if isinstance(r, tuple) else r


def status_of(tok: str, vid: str) -> dict:
    items = call("GET", V, tok, {"part": "status,snippet", "id": vid}).get("items") or []
    if not items:
        sys.exit(f"{vid}: not found on this channel")
    return items[0]


def main() -> int:
    a = sys.argv[1:]
    if len(a) < 2:
        sys.exit(__doc__)
    P.read_env()
    tok = P.yt_access(a[0])
    if a[1] == "list":
        ch = call("GET", "https://www.googleapis.com/youtube/v3/channels", tok, {"part": "contentDetails", "mine": "true"})
        up = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        ids = [i["contentDetails"]["videoId"] for i in
               call("GET", "https://www.googleapis.com/youtube/v3/playlistItems", tok,
                    {"part": "contentDetails", "playlistId": up, "maxResults": 50}).get("items", [])]
        for it in call("GET", V, tok, {"part": "status,snippet", "id": ",".join(ids)}).get("items", []):
            st = it["status"]
            if st["privacyStatus"] != "public":
                at = st.get("publishAt")
                when = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(IST).strftime("%a %d %b %H:%M IST") if at else "no schedule"
                print(f"{it['id']}  {st['privacyStatus']:8} {when:22} {it['snippet']['title']}")
        return 0
    for vid in a[2:3] if a[1] == "reschedule" else a[2:]:
        it = status_of(tok, vid)
        st = it["status"]
        if st["privacyStatus"] == "public":
            print(f"{vid}: already public, left alone")
            continue
        new = {"privacyStatus": "private", "selfDeclaredMadeForKids": bool(st.get("selfDeclaredMadeForKids", False))}
        if a[1] == "reschedule":
            when = datetime.strptime(a[3], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
            if when <= datetime.now(IST):
                sys.exit("the new time is in the past")
            new["publishAt"] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        elif a[1] != "private":
            sys.exit(__doc__)
        out = call("PUT", V, tok, {"part": "status"}, {"id": vid, "status": new})
        print(f"{vid}: {out['status']['privacyStatus']}, publish {out['status'].get('publishAt') or 'not scheduled'}  "
              f"({it['snippet']['title']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
