r"""Read Content Rewards' public pages (no login) and write discover\<channel>\found.json for rank_campaigns.py.

usage: cr_public.py <channel> [--max 120]

What the public pages show: name, community, category, each platform's rate / min / max payout, budget and what
is left, how many creators are in, whether clips are accepted, and that rules and files exist. What they don't
show without joining: the rules themselves and the footage link. Joining, reading the rules and submitting links
need the owner's own login, so those stay with the owner. Needs playwright (Chromium).
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://contentrewards.com"
LISTS = ["/c/discover", "/c/campaigns"]
PLATS = {"TikTok": "tiktok", "Instagram": "instagram", "YouTube": "youtube", "X": "x", "Facebook": "facebook"}
CATS = {"gaming": "gaming", "roblox": "gaming", "gta": "gaming", "minecraft": "gaming", "fortnite": "gaming", "esports": "gaming", "entertainment": "other", "music": "music", "technology": "app", "software": "app", "gambling": "gambling",
        "crypto": "crypto", "streamer": "streamer", "streaming": "streamer", "adult": "adult"}


def money(s: str) -> float | None:
    m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)\s*([KkMm])?", s or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return v * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1)


def ids() -> list[str]:
    out: list[str] = []
    for path in LISTS:
        try:
            req = urllib.request.Request(BASE + path, headers={"User-Agent": "Mozilla/5.0"})
            html = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")
        except Exception as e:
            print(f"  could not read {path}: {e}")
            continue
        for i in re.findall(r"/c/campaigns/([0-9a-f]{8}-[0-9a-f-]{27})", html):
            if i not in out:
                out.append(i)
    return out


def parse(text: str, url: str) -> dict | None:
    L = [x.strip() for x in text.splitlines() if x.strip()]
    if "All campaigns" not in L:
        return None
    i = L.index("All campaigns")
    c = {"url": url, "community": L[i + 1] if len(L) > i + 1 else None, "name": L[i + 2] if len(L) > i + 2 else None,
         "platforms": {}, "joined": False, "requires": {}, "footage": None, "local": None}
    desc = []
    for x in L[i + 3:]:
        if x in ("Show more", "Accepting clips") or x.startswith("Launched") or x in PLATS:
            break
        desc.append(x)
    c["description"] = " ".join(desc)[:600]
    c["accepting"] = "Accepting clips" in L
    for j, x in enumerate(L):
        if x.startswith("Launched") and j + 1 < len(L):
            c["launched"] = x.replace("Launched ", "")
            c["category_shown"] = L[j + 1]
            if j + 2 < len(L) and re.fullmatch(r"[\d,.]+[KkMm]?", L[j + 2]):
                c["clippers"] = int(money("$" + L[j + 2]) or 0)
        if x in PLATS and j + 2 < len(L) and L[j + 1] == "Per 1K views":
            blk = L[j + 1:j + 7]
            d = {}
            for k, key in (("Per 1K views", "per_1k"), ("Min payout", "min_payout"), ("Max payout", "max_payout")):
                if k in blk and blk.index(k) + 1 < len(blk):
                    d[key] = money(blk[blk.index(k) + 1])
            c["platforms"][PLATS[x]] = d
        if x == "Budget" and j + 1 < len(L):
            m = re.match(r"(\$[\d,.]+[KkMm]?)\s*/\s*(\$[\d,.]+[KkMm]?)", L[j + 1])
            if m:
                paid, total = money(m.group(1)), money(m.group(2))
                c["budget_total"], c["budget_left"] = total, (total - paid if total is not None and paid is not None else None)
        m = re.match(r"([\d,]+) creators are earning here", x)
        if m:
            c["clippers"] = int(m.group(1).replace(",", ""))
        m = re.match(r"Join to unlock (\d+) rules? and (\d+) files?", x)
        if m:
            c["rules_hidden"], c["files_hidden"] = int(m.group(1)), int(m.group(2))
    words = (c.get("category_shown") or "").lower()
    c["category"] = next((v for k, v in CATS.items() if k in words), "other")
    blob = f"{c['name']} {c['description']} {words}".lower()
    c["tags"] = sorted({w for w in ("gaming", "game", "vr", "fps", "trailer", "streamer", "stream", "podcast", "music", "app", "ai",
                                    "casino", "betting", "crypto", "gta", "roblox", "minecraft", "fortnite", "horror", "anime", "sports",
                                    "ugc", "faceless") if re.search(rf"\b{w}\b", blob)})
    if re.search(r"official (sound|audio)|sound campaign|audio campaign|song (clip )?must|with (this|the) song|album sounds?|using .{0,40} by ", blob) \
            or "sound campaign" in words or words == "music":
        c["requires"]["app_sound"] = True      # the post must carry the platform's own sound: not possible through the API
    if c.get("files_hidden") == 0:
        c["footage"] = "none"
    return c


def main() -> int:
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    channel = a[0]
    cap = int(a[a.index("--max") + 1]) if "--max" in a else 120
    from playwright.sync_api import sync_playwright
    found, bad = [], 0
    todo = ids()[:cap]
    print(f"{len(todo)} campaigns listed publicly")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        for n, i in enumerate(todo, 1):
            url = f"{BASE}/c/campaigns/{i}"
            try:
                pg.goto(url, wait_until="domcontentloaded", timeout=45000)
                pg.wait_for_selector("text=All campaigns", timeout=15000)
                pg.wait_for_timeout(700)
                c = parse(pg.inner_text("body"), url)
            except Exception:
                c = None
            if c and c.get("name"):
                found.append(c)
            else:
                bad += 1
            if n % 20 == 0:
                print(f"  read {n}/{len(todo)}")
        b.close()
    out = ROOT / "discover" / channel
    out.mkdir(parents=True, exist_ok=True)
    (out / "found.json").write_text(json.dumps(found, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(found)} campaigns to discover/{channel}/found.json" + (f" ({bad} pages could not be read)" if bad else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
