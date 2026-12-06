r"""Post approved clips through the platforms' official APIs: Instagram Reels (Meta Graph API) and YouTube Shorts
(YouTube Data API). No browser, no 10 MB limit, and the video goes straight from this PC to the platform.

usage: post_api.py check [channel]          are the keys there, do they work, how much posting quota is left
       post_api.py yt-auth <channel>        one-time Google sign-in for a YouTube channel (you approve in the browser)
       post_api.py approve <campaign> [post id ...]   record the user's yes: the named posts, or the whole plan
                                            (ONLY after they said yes to exactly those)
       post_api.py status                   every approved post: waiting, due, posted, missed, blocked
       post_api.py run [--dry] [--grace 45] post what is due now; upload YouTube posts with their scheduled time
       post_api.py post <campaign> <post id> <instagram|youtube>    one approved post right now

How it posts
  YouTube   uploaded as soon as it is approved, private with publishAt = the plan's time, so YouTube itself
            publishes it on time and this PC doesn't have to be on then. A time already past posts as public.
  Instagram the API has no "schedule for later", so `run` publishes a reel when its time has come (within
            --grace minutes after it; older ones are reported as missed, never posted late). Something has to
            call `run` every few minutes around post times: setup\register_poster.ps1 does that on this PC.
What it will not post: anything not approved, anything changed since approval (caption, file, time), a clip
that is missing, a clip not scored or under the channel's pass mark, a clip that hasn't passed finish.py, or a
post already logged in scheduled.json.

Keys (environment variables, or lines in C:\Clipper\.env which this script reads itself; they are never printed).
<CH> = the channel id from channels.json in capitals with _ for other characters (my.channel -> MY_CHANNEL):
  IG_TOKEN__<CH>            Instagram: access token from your own Meta app (Facebook login, with a linked Page).
                            In a cloud environment set it to the word proxy and store the token as a network secret
                            (setup\CLOUD_POSTING.md); IG_TOKEN_EXPIRES__<CH>=YYYY-MM-DD then notes when it ends
  IG_USER_ID__<CH>          the account's Instagram ID (not a secret): skips looking it up through the Page
  YT_CLIENT_ID, YT_CLIENT_SECRET   YouTube: your own Google Cloud OAuth client (Desktop app)
  YT_REFRESH_TOKEN__<CH>    written by `yt-auth`
Setup steps: setup\API_POSTING.md.

Every posted or scheduled post is logged in <campaign>\scheduled.json with its link, which the learning loop
uses to match results. Only these hosts are ever contacted: graph.facebook.com, rupload.facebook.com,
oauth2.googleapis.com, accounts.google.com (in your browser), www.googleapis.com.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))
VER = os.environ.get("CLIPPER_GRAPH_VERSION", "v25.0")
GRAPH, RUPLOAD = "https://graph.facebook.com", "https://rupload.facebook.com"
G_TOKEN, G_AUTH, G_API = "https://oauth2.googleapis.com/token", "https://accounts.google.com/o/oauth2/v2/auth", "https://www.googleapis.com"
_test = os.environ.get("CLIPPER_API_TEST_BASE", "")
if _test:                                  # tests only, and only ever a server on this machine
    if urllib.parse.urlparse(_test).hostname not in ("127.0.0.1", "localhost"):
        sys.exit("CLIPPER_API_TEST_BASE must be a local address")
    GRAPH = RUPLOAD = G_API = _test.rstrip("/")
    G_TOKEN = GRAPH + "/token"


class ApiError(Exception):
    pass


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return default


def read_env() -> None:
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$", line)
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")


def ch_key(channel: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", channel.upper())


def secret(name: str, channel: str | None = None) -> str | None:
    return os.environ.get(f"{name}__{ch_key(channel)}" if channel else name) or None


def http(method: str, url: str, *, params=None, form=None, body=None, headers=None, timeout=120):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    data = urllib.parse.urlencode(form).encode() if form is not None else body
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, hdr = r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw)
            msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error_description") or j.get("error")
        except Exception:  # noqa: BLE001
            msg = raw[:200].decode("utf-8", "replace")
        raise ApiError(f"{e.code} from {urllib.parse.urlparse(url).hostname}: {msg}") from None
    except (urllib.error.URLError, OSError) as e:
        raise ApiError(f"can't reach {urllib.parse.urlparse(url).hostname}: {e}") from None
    try:
        return json.loads(raw) if raw else {}, hdr
    except Exception:  # noqa: BLE001
        return {"raw": raw[:200].decode("utf-8", "replace")}, hdr


# ---------------- plan, approval, log

def channels() -> dict:
    return {c["id"]: c for c in load(ROOT / "channels.json", [])}


def campaigns():
    for d in sorted((ROOT / "campaigns").iterdir()):
        if d.is_dir() and not d.name.startswith("_") and (d / "plan" / "posts.json").exists():
            yield d


def post_hash(p: dict, platform: str) -> str:
    s = json.dumps([p.get("file"), p.get("caption"), p.get("yt_title"), p.get("date"), p.get("time"), platform], ensure_ascii=False)
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def when(p: dict) -> datetime:
    return datetime.fromisoformat(f"{p['date']}T{p['time']}").replace(tzinfo=IST)


def log_rows(folder: Path) -> list:
    return load(folder / "scheduled.json", [])


def log_set(folder: Path, pid: str, platform: str, **fields) -> None:
    rows = log_rows(folder)
    row = next((r for r in rows if r.get("id") == pid and r.get("platform") == platform and r.get("via") == "api"), None)
    if row is None:
        row = {"id": pid, "platform": platform, "via": "api"}
        rows.append(row)
    row.update(fields)
    (folder / "scheduled.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


def plan(folder: Path) -> list[dict]:
    """Every (post, platform) of a campaign with its state."""
    rules = load(folder / "rules.json", {})
    chan = channels().get(rules.get("channel"), {})
    approved = load(folder / "plan" / "approved.json", {}).get("posts", {})
    scores = load(folder / "clips" / "scores.json", {})
    finish = load(folder / "clips" / "finish.json", {})
    logged = {(r.get("id"), r.get("platform")): r for r in log_rows(folder)}
    out = []
    for p in load(folder / "plan" / "posts.json", []):
        for pl in p.get("platforms", ["instagram"]):
            if pl not in ("instagram", "youtube"):
                continue
            it = {"folder": folder, "post": p, "platform": pl, "channel": rules.get("channel"), "chan": chan,
                  "key": f"{p['id']}|{pl}", "when": when(p), "clip": folder / p["file"], "block": None, "state": "waiting"}
            done = logged.get((p["id"], pl))
            sc = (scores.get(Path(p["file"]).stem) or {}).get("score")
            if done and done.get("status") in ("posted", "scheduled"):
                it["state"] = done["status"]
            elif done and done.get("status") == "publishing":
                it["state"], it["block"] = "blocked", "a publish was started and not confirmed: check the account before retrying"
            elif it["key"] not in approved:
                it["state"], it["block"] = "blocked", "not approved"
            elif approved[it["key"]] != post_hash(p, pl):
                it["state"], it["block"] = "blocked", "changed since it was approved: approve again"
            elif not it["clip"].exists():
                it["state"], it["block"] = "blocked", f"clip missing: {p['file']}"
            elif sc is None:
                it["state"], it["block"] = "blocked", "clip has no pre-publish score: run predict.py"
            elif sc < chan.get("min_score", 80):
                it["state"], it["block"] = "blocked", f"score {sc} is under the pass mark {chan.get('min_score', 80)}"
            elif (finish.get(Path(p["file"]).stem) or {}).get("status") is None:
                it["state"], it["block"] = "blocked", "clip hasn't been through finish.py (sound level, file and safe-zone check)"
            elif finish[Path(p["file"]).stem]["status"] == "FAIL":
                it["state"], it["block"] = "blocked", "finish.py: " + "; ".join(finish[Path(p["file"]).stem].get("fail", []))[:160]
            elif not rules.get("channel"):
                it["state"], it["block"] = "blocked", "rules.json names no channel"
            out.append(it)
    return out


# ---------------- Instagram

PROXY = "proxy"     # IG_TOKEN__<CH>=proxy: the token is a network secret of the cloud environment. The agent proxy adds
                    # it to requests for graph.facebook.com (Bearer) and rupload.facebook.com (OAuth); this script never has it.


def tk(tok: str, **kw) -> dict:
    """Request fields plus the token, or without it when the proxy adds it."""
    return kw if tok == PROXY else {**kw, "access_token": tok}

def ig_account(channel: str, chan: dict) -> tuple[str, str]:
    tok = secret("IG_TOKEN", channel)
    if not tok:
        raise ApiError(f"no IG_TOKEN__{ch_key(channel)} set (setup\\API_POSTING.md)")
    want = (chan.get("instagram") or "").lower()
    fixed = secret("IG_USER_ID", channel)
    if fixed:                       # the account's Instagram ID given directly (Business Suite shows it): no Page lookup
        j, _ = http("GET", f"{GRAPH}/{VER}/{fixed}", params=tk(tok, fields="username"))
        if (j.get("username") or "").lower() != want:
            raise ApiError(f"IG_USER_ID__{ch_key(channel)} is @{j.get('username')}, not @{want}")
        return tok, fixed
    j, _ = http("GET", f"{GRAPH}/{VER}/me/accounts", params=tk(tok, fields="name,instagram_business_account{id,username}"))
    pages = j.get("data", [])
    found = [(a["instagram_business_account"]["id"], a["instagram_business_account"].get("username", "")) for a in pages
             if a.get("instagram_business_account")]
    for uid, name in found:
        if name.lower() == want:
            return tok, uid
    if not pages:
        why = ("it sees no Facebook Page at all. Either the Page wasn't ticked in the Facebook window when the token was made, or "
               "the Page belongs to a business portfolio and the token lacks the business_management permission. Make a new "
               "token with business_management added and tick the Page and the Instagram account; or add the line "
               f"IG_USER_ID__{ch_key(channel)}=<the account's ID shown in Business Suite > Settings > Instagram accounts> to .env")
    elif not found:
        why = ("it sees the Page(s) " + ", ".join(p.get("name", "?") for p in pages) + " but no Instagram account on them: link "
               "the Instagram account to the Page, and tick the Instagram account when making the token")
    else:
        why = "it sees " + ", ".join("@" + n for _, n in found)
    raise ApiError(f"this token doesn't reach @{want}: {why}")


def ig_post(it: dict) -> dict:
    p, clip = it["post"], it["clip"]
    tok, uid = ig_account(it["channel"], it["chan"])
    form = tk(tok, media_type="REELS", upload_type="resumable", caption=p.get("caption", ""))
    if p.get("ai_voice") or p.get("ai_generated"):
        form["is_ai_generated"] = "true"
    c, _ = http("POST", f"{GRAPH}/{VER}/{uid}/media", form=form)
    cid = c["id"]
    size = clip.stat().st_size
    up, _ = http("POST", c.get("uri") or f"{RUPLOAD}/ig-api-upload/{VER}/{cid}", body=clip.read_bytes(), timeout=1800,
                 headers={**({} if tok == PROXY else {"Authorization": f"OAuth {tok}"}), "offset": "0", "file_size": str(size),
                          "Content-Type": "application/octet-stream"})
    if not up.get("success"):
        raise ApiError(f"upload not accepted: {str(up)[:200]}")
    for _ in range(40):                                     # Meta: check about once a minute, 5 minutes at most
        s, _ = http("GET", f"{GRAPH}/{VER}/{cid}", params=tk(tok, fields="status_code,status"))
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise ApiError(f"Instagram couldn't process the video: {s.get('status')}")
        time.sleep(0 if _test else 15)
    else:
        raise ApiError("Instagram was still processing the video after 10 minutes; nothing was published")
    log_set(it["folder"], p["id"], "instagram", status="publishing", date=p["date"], time_ist=p["time"], file=p["file"])
    m, _ = http("POST", f"{GRAPH}/{VER}/{uid}/media_publish", form=tk(tok, creation_id=cid))
    link, _ = http("GET", f"{GRAPH}/{VER}/{m['id']}", params=tk(tok, fields="permalink"))
    return {"status": "posted", "media_id": m["id"], "url": link.get("permalink"), "at": datetime.now(IST).isoformat(timespec="minutes")}


# ---------------- YouTube

def yt_access(channel: str) -> str:
    cid, cs, rt = secret("YT_CLIENT_ID"), secret("YT_CLIENT_SECRET"), secret("YT_REFRESH_TOKEN", channel)
    if not (cid and cs):
        raise ApiError("no YT_CLIENT_ID / YT_CLIENT_SECRET set (setup\\API_POSTING.md)")
    if not rt:
        raise ApiError(f"no YT_REFRESH_TOKEN__{ch_key(channel)}: run  post_api.py yt-auth {channel}")
    j, _ = http("POST", G_TOKEN, form={"client_id": cid, "client_secret": cs, "refresh_token": rt, "grant_type": "refresh_token"})
    return j["access_token"]


def yt_post(it: dict) -> dict:
    p, clip = it["post"], it["clip"]
    tok = yt_access(it["channel"])
    title = (p.get("yt_title") or p.get("hook") or p.get("caption", "").split("\n")[0]).replace("*", "").strip()[:100]
    ahead = it["when"] - datetime.now(IST) > timedelta(minutes=15)
    status = {"privacyStatus": "private" if ahead else "public", "selfDeclaredMadeForKids": False}
    if ahead:
        status["publishAt"] = it["when"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if p.get("ai_voice") or p.get("ai_generated"):
        status["containsSyntheticMedia"] = True
    lang = it["chan"].get("yt_language", "en")    # the spoken language: YouTube uses it to pick who sees the Short first
    meta = {"snippet": {"title": title, "description": p.get("caption", ""), "categoryId": str(it["chan"].get("yt_category", "20")),
                        "defaultLanguage": lang, "defaultAudioLanguage": lang},
            "status": status}
    size = clip.stat().st_size
    _, hdr = http("POST", f"{G_API}/upload/youtube/v3/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                  body=json.dumps(meta).encode(), headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                                                           "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
    loc = hdr.get("Location") or hdr.get("location")
    if not loc:
        raise ApiError("YouTube didn't open an upload session")
    log_set(it["folder"], p["id"], "youtube", status="publishing", date=p["date"], time_ist=p["time"], file=p["file"])
    v, _ = http("PUT", loc, body=clip.read_bytes(), timeout=3600, headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"})
    if not v.get("id"):
        raise ApiError(f"upload finished without a video id: {str(v)[:200]}")
    return {"status": "scheduled" if ahead else "posted", "media_id": v["id"], "url": f"https://www.youtube.com/shorts/{v['id']}",
            "privacy": (v.get("status") or {}).get("privacyStatus"), "at": datetime.now(IST).isoformat(timespec="minutes")}


def yt_auth(channel: str) -> None:
    from http.server import BaseHTTPRequestHandler, HTTPServer    # not 'import http.server': that hides http() above
    import secrets as pysecrets
    import webbrowser
    cid, cs = secret("YT_CLIENT_ID"), secret("YT_CLIENT_SECRET")
    if not (cid and cs):
        sys.exit("set YT_CLIENT_ID and YT_CLIENT_SECRET first (setup\\API_POSTING.md)")
    got, state = {}, pysecrets.token_urlsafe(16)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update(code=q.get("code", [""])[0], error=q.get("error", [""])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<p>Done. You can close this tab and go back to Clipper.</p>")
    srv = HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = G_AUTH + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "access_type": "offline", "prompt": "consent",
        "state": state, "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly "
                 "https://www.googleapis.com/auth/youtube.force-ssl"})
    print(f"Sign in with the Google account that owns the channel for {channel}, pick that channel, and allow:\n{url}\n")
    webbrowser.open(url)
    srv.timeout = 300
    while not got:
        srv.handle_request()
    if not got.get("code"):
        sys.exit(f"Google sign-in was not completed ({got.get('error') or 'no code'})")
    j, _ = http("POST", G_TOKEN, form={"client_id": cid, "client_secret": cs, "code": got["code"], "grant_type": "authorization_code",
                                       "redirect_uri": redirect})
    if not j.get("refresh_token"):
        sys.exit("Google returned no refresh token: remove Clipper's access at myaccount.google.com/permissions and try again")
    name = f"YT_REFRESH_TOKEN__{ch_key(channel)}"
    env = ROOT / ".env"
    lines = [ln for ln in (env.read_text(encoding="utf-8-sig").splitlines() if env.exists() else []) if not ln.startswith(name + "=")]
    env.write_text("\n".join(lines + [f"{name}={j['refresh_token']}"]) + "\n", encoding="utf-8")
    print(f"saved {name} in .env (not shown). Check it with:  post_api.py check {channel}")


# ---------------- commands

def cmd_check(only: str | None) -> int:
    bad = 0
    for cid, chan in channels().items():
        if only and cid != only:
            continue
        print(f"== {cid}")
        if chan.get("instagram"):
            try:
                tok, uid = ig_account(cid, chan)
                q, _ = http("GET", f"{GRAPH}/{VER}/{uid}/content_publishing_limit", params=tk(tok, fields="quota_usage,config"))
                d = (q.get("data") or [{}])[0]
                if tok == PROXY:        # the token isn't here to inspect: the end date is a plain note in the environment
                    note = secret("IG_TOKEN_EXPIRES", cid)
                    try:
                        exp = datetime.strptime(note, "%Y-%m-%d").timestamp() if note else None
                    except ValueError:
                        exp = None
                    left = "kept as a network secret" + (f", ends {note}" if exp else f" (no IG_TOKEN_EXPIRES__{ch_key(cid)} date set)")
                else:
                    dbg, _ = http("GET", f"{GRAPH}/{VER}/debug_token", params={"input_token": tok, "access_token": tok})
                    exp = (dbg.get("data") or {}).get("expires_at")
                    left = "never expires" if not exp else f"expires in {max(0, int((exp - time.time()) / 86400))} days"
                print(f"   instagram @{chan['instagram']}: OK · API posts used in the last 24 h: {d.get('quota_usage', '?')} of "
                      f"{(d.get('config') or {}).get('quota_total', '?')} · token {left}")
                if exp and exp - time.time() < 7 * 86400:
                    print("   WARNING: the Instagram token ends within 7 days: make a new one (setup\\API_POSTING.md)")
            except ApiError as e:
                bad += 1
                print(f"   instagram @{chan['instagram']}: NOT READY · {e}")
        if chan.get("youtube"):
            try:
                tok = yt_access(cid)
                j, _ = http("GET", f"{G_API}/youtube/v3/channels", params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {tok}"})
                names = [(i["snippet"].get("customUrl") or i["snippet"]["title"]) for i in j.get("items", [])]
                ok = any(n.lower().lstrip("@") == chan["youtube"].lower().lstrip("@") for n in names)
                print(f"   youtube {chan['youtube']}: " + ("OK" if ok else f"SIGNED IN TO ANOTHER CHANNEL ({', '.join(names) or 'none'}): run yt-auth again and pick the right one"))
                bad += not ok
            except ApiError as e:
                bad += 1
                print(f"   youtube {chan['youtube']}: NOT READY · {e}")
    return 1 if bad else 0


def cmd_approve(folder: Path, only: list[str] | None = None) -> None:
    """Record the yes. With post ids, only those posts are approved (earlier approvals stay); without, the whole plan."""
    items = [it for it in plan(folder) if it["state"] not in ("posted", "scheduled")]
    f = folder / "plan" / "approved.json"
    posts = {}
    if only:
        known = {it["post"]["id"] for it in items}
        missing = [i for i in only if i not in known]
        if missing:
            sys.exit(f"no unposted post with id {', '.join(missing)} in {folder.name}: nothing approved")
        posts = dict(load(f, {}).get("posts", {}))
        items = [it for it in items if it["post"]["id"] in only]
    posts.update({it["key"]: post_hash(it["post"], it["platform"]) for it in items})
    f.write_text(json.dumps({"approved_at": datetime.now(IST).isoformat(timespec="minutes"), "posts": posts}, indent=1), encoding="utf-8")
    print(f"approved {len(items)} post(s) of {folder.name} ({', '.join(sorted(it['key'] for it in items))}) exactly as planned now; "
          "any change to a caption, file or time needs a new yes")


def show(it: dict) -> str:
    p = it["post"]
    return (f"{it['when']:%d %b %H:%M} IST  {it['platform']:9}  {it['folder'].name}/{p['id']}  {it['state']}"
            + (f"  ({it['block']})" if it["block"] else ""))


def due_state(it: dict, grace: int) -> str:
    if it["state"] != "waiting":
        return it["state"]
    now = datetime.now(IST)
    if it["platform"] == "youtube":
        return "due" if now <= it["when"] + timedelta(minutes=grace) else "missed"
    return "waiting" if now < it["when"] else "due" if now <= it["when"] + timedelta(minutes=grace) else "missed"


def do_post(it: dict) -> bool:
    p = it["post"]
    try:
        res = (ig_post if it["platform"] == "instagram" else yt_post)(it)
    except ApiError as e:
        print(f"FAILED  {show(it)}\n        {e}")
        return False
    log_set(it["folder"], p["id"], it["platform"], date=p["date"], time_ist=p["time"], file=p["file"], **res)
    print(f"{res['status'].upper():9} {it['folder'].name}/{p['id']} on {it['platform']}: {res.get('url')}")
    return True


def cmd_run(dry: bool, grace: int, status_only: bool = False) -> int:
    failed, stopped = 0, set()
    for folder in campaigns():
        for it in plan(folder):
            st = due_state(it, grace)
            if status_only or dry or st != "due":
                if st != "blocked" or it["block"] != "not approved":
                    print(show({**it, "state": st}))
                continue
            if (it["channel"], it["platform"]) in stopped:
                print(f"SKIPPED {show(it)} (an earlier post on this account failed in this run)")
                continue
            if not do_post(it):
                failed += 1
                stopped.add((it["channel"], it["platform"]))
    return 1 if failed else 0


def main() -> int:
    read_env()
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    if a[0] == "check":
        return cmd_check(a[1] if len(a) > 1 else None)
    if a[0] == "yt-auth" and len(a) > 1:
        yt_auth(a[1])
        return 0
    if a[0] == "approve" and len(a) > 1:
        cmd_approve(ROOT / "campaigns" / a[1], a[2:] or None)
        return 0
    if a[0] == "status":
        return cmd_run(True, 45, status_only=True)
    if a[0] == "run":
        return cmd_run("--dry" in a, int(a[a.index("--grace") + 1]) if "--grace" in a else 45)
    if a[0] == "post" and len(a) > 3:
        it = next((x for x in plan(ROOT / "campaigns" / a[1]) if x["post"]["id"] == a[2] and x["platform"] == a[3]), None)
        if not it:
            sys.exit("no such post in that plan")
        if it["state"] != "waiting":
            sys.exit(f"not posting: {it['state']}" + (f" ({it['block']})" if it["block"] else ""))
        return 0 if do_post(it) else 1
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
