r"""The nine-part content score: would a stranger stop, understand, feel something and pass this moment on?

find_moments.py shortlists from signals (picture, sound, words). predict.py checks the finished edit. Neither
knows whether the moment is any good to a person. This is that judgement, made by the agent that looks at the
footage (or by you), written down per moment so it can be checked, sorted and later compared with real results.

usage: judge.py sheet <campaign>            write analysis\judge_sheet.md (what to look at) and a blank judge.json
       judge.py apply <campaign> [--min 60] read the filled judge.json, score, re-rank and trim the shortlist

The nine parts, each 0-10 (5 = ordinary for this kind of footage, 8+ needs a reason you can point at):
  hook          the first second stops the scroll: something is already happening
  emotion       it makes the viewer feel something: tension, joy, awe, second-hand embarrassment
  surprise      something unexpected happens
  humor         it is funny (give 5, not 0, to footage that isn't trying to be: trailers, cinematics)
  clarity       a stranger understands it with no context and the sound off
  payoff        it lands: the moment completes inside the clip
  talkability   people would comment, argue or answer a question about it
  shareability  a viewer would send it to a friend
  rewatch       a viewer would watch it a second time
Total out of 100 uses the weights below (a channel can set its own as "judge_weights" in channels.json).
Moments under the minimum (--min, or the channel's "min_judge", default 60) are dropped from the shortlist.
The final rank mixes the two views: 60% signals, 40% this judgement.

Rules for whoever fills it in: score what is in the footage, not what the brief hopes for; look at the strip
and read the lines first; write the one-line reason before the numbers; never raise a score to get a moment
over the minimum. The total is a guide for sorting, not a forecast of views: the learning loop records it next to
each clip's real results (put the total's band in the clip's tags as "judge", and the weakest part as
"judge_weak") so the playbook shows whether high scores do better on this channel.

The nine parts follow the list used by theoperatorlogs/operator-clipper (GPL-3.0); the wording, weights and code
here are our own.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import campaign  # noqa: E402

DIMS = ("hook", "emotion", "surprise", "humor", "clarity", "payoff", "talkability", "shareability", "rewatch")
WEIGHTS = {"hook": 20, "clarity": 15, "payoff": 15, "shareability": 15, "emotion": 10, "surprise": 10,
           "humor": 5, "talkability": 5, "rewatch": 5}
DEFAULT_MIN = 60


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return default


def channel_cfg(root: Path) -> dict:
    ch = load(root / "rules.json", {}).get("channel")
    for c in load(campaign.TOOL.parent / "channels.json", []):
        if c.get("id") == ch:
            return c
    return {}


def key(m: dict) -> str:
    return f"{m['source']}@{m['start']:.2f}-{m['end']:.2f}"


def band(total: float) -> str:
    return "80+" if total >= 80 else "70-79" if total >= 70 else "60-69" if total >= 60 else "under 60"


def cmd_sheet(root: Path) -> None:
    an = root / "analysis"
    moments = load(an / "moments.json", [])
    if not moments:
        sys.exit("no analysis\\moments.json: run find_moments.py first")
    old = {j.get("key"): j for j in load(an / "judge.json", [])}
    L = ["# Judge sheet", "", "For each moment: open its strip, read its lines, then fill `judge.json` (reason first, "
         "then the nine scores 0-10). 5 = ordinary for this footage; 8+ needs a reason you can point at.", ""]
    blank = []
    for i, m in enumerate(moments, 1):
        strip = an / "moments" / f"{i:02d}_{m['source'][:40]}.jpg"
        L += [f"## {i}. {m['source']} {m['start']:.1f}-{m['end']:.1f} s ({m['end'] - m['start']:.0f} s), signals {m.get('score_signals', m['score']):.2f}",
              f"- strip: {strip}"]
        if m.get("hook_line"):
            L.append(f"- opens: \"{m['hook_line'][:140]}\"")
        if m.get("last_line"):
            L.append(f"- ends: \"{m['last_line'][-140:]}\"")
        L += [f"- signals say: {'; '.join(m.get('reasons', []))[:300]}", ""]
        k = key(m)
        blank.append(old.get(k) or {"key": k, "n": i, "why": "", "scores": dict.fromkeys(DIMS), "hook_text": "", "risk": ""})
    (an / "judge_sheet.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    (an / "judge.json").write_text(json.dumps(blank, indent=1, ensure_ascii=False), encoding="utf-8")
    todo = sum(any(v is None for v in b["scores"].values()) for b in blank)
    print(f"{len(moments)} moments -> {an / 'judge_sheet.md'}; {todo} to judge in {an / 'judge.json'}")


def cmd_apply(root: Path, minimum: float | None) -> None:
    an = root / "analysis"
    moments = load(an / "moments.json", [])
    judged = {j.get("key"): j for j in load(an / "judge.json", [])}
    cfg = channel_cfg(root)
    w = {**WEIGHTS, **(cfg.get("judge_weights") or {})}
    wsum = sum(w[d] for d in DIMS)
    minimum = minimum if minimum is not None else float(cfg.get("min_judge", DEFAULT_MIN))
    bad = []
    for m in moments:
        j = judged.get(key(m))
        s = (j or {}).get("scores") or {}
        if not j or any(not isinstance(s.get(d), (int, float)) or not 0 <= s[d] <= 10 for d in DIMS):
            bad.append(f"{key(m)}: all nine scores must be numbers 0-10")
            continue
        if not (j.get("why") or "").strip():
            bad.append(f"{key(m)}: write the one-line reason (\"why\")")
            continue
        total = round(sum(w[d] * s[d] for d in DIMS) / wsum * 10, 1)
        m.setdefault("score_signals", m["score"])
        m["judge"] = {"total": total, "band": band(total), "weak": min(DIMS, key=lambda d: s[d]), "scores": s,
                      "why": j["why"].strip(), "hook_text": (j.get("hook_text") or "").strip(), "risk": (j.get("risk") or "").strip()}
    if bad:
        sys.exit("judge.json isn't complete:\n  " + "\n  ".join(bad[:20]))
    top = max(m["score_signals"] for m in moments) or 1.0
    for m in moments:
        m["score"] = round(0.6 * m["score_signals"] / top + 0.4 * m["judge"]["total"] / 100, 3)
    keep = sorted([m for m in moments if m["judge"]["total"] >= minimum], key=lambda m: -m["score"])
    cut = [m for m in moments if m["judge"]["total"] < minimum]
    (an / "moments_judged.json").write_text(json.dumps(keep + cut, indent=1, ensure_ascii=False), encoding="utf-8")
    L = [f"Minimum {minimum:g}. Rank = 60% signals + 40% judge. {len(keep)} kept, {len(cut)} dropped.", "",
         "| # | rank | judge | weakest | source | start-end | why | hook text | risk |", "|---|---|---|---|---|---|---|---|---|"]
    for i, m in enumerate(keep, 1):
        j = m["judge"]
        L.append(f"| {i} | {m['score']:.2f} | {j['total']:g} | {j['weak']} {j['scores'][j['weak']]:g} | {m['source']} | "
                 f"{m['start']:.1f}-{m['end']:.1f} | {j['why']} | {j['hook_text']} | {j['risk']} |")
    L += ["", "Dropped (under the minimum):"] + [f"- {m['judge']['total']:g}: {m['source']} {m['start']:.1f}-{m['end']:.1f}: {m['judge']['why']}"
                                                 for m in cut] or ["- none"]
    (an / "moments_judged.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    draft = []
    for i, m in enumerate(keep, 1):
        d = {"id": f"{i:02d}_{re.sub(r'[^a-z0-9]+', '_', m['source'].lower())[:30].strip('_')}", "source": m["source"],
             "start": m["start"], "end": m["end"], "hook": m["judge"]["hook_text"] or "TODO write the hook",
             "cover": round(m.get("peak", (m["start"] + m["end"]) / 2), 2),
             "tags": {"judge": m["judge"]["band"], "judge_weak": m["judge"]["weak"]}}
        if (an / m["source"] / "transcript.json").exists():
            d["captions"] = "whisper"
        draft.append(d)
    (an / "clips_draft.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n".join(L[:14]))
    print(f"\n-> {an / 'moments_judged.md'}, clips_draft.json rewritten with {len(draft)} moments")


def main() -> None:
    a = sys.argv[1:]
    if len(a) < 2 or a[0] not in ("sheet", "apply"):
        sys.exit(__doc__)
    root = campaign.resolve(a[1])
    if a[0] == "sheet":
        cmd_sheet(root)
    else:
        cmd_apply(root, float(a[a.index("--min") + 1]) if "--min" in a else None)


if __name__ == "__main__":
    main()
