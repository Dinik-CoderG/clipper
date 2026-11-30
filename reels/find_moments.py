"""Find the moments in a campaign's footage most likely to hold viewers and get rewatched and shared.

usage: find_moments.py <campaign> [options]
  --sources a,b        only these source files (names without .mp4); default: all in source/
  --min 7 --max 15     clip length range in seconds (default 7-15)
  --top 15             how many moments to output (default 15)
  --per-source 3       max moments from one source file (default 3; talking sources use the length-based cap below)
  --heatmap URL[@offset]  YouTube upload of the same footage: use its "Most replayed" data.
                       offset = seconds to add to the YouTube time to get the source time (default 0).
                       Only applies with --sources naming exactly one file, or when there is one source.
  --keep-violence      keep windows with blood-like red flashes (default: drop any window that contains a sudden
                       red flash, because Instagram doesn't recommend violent content to non-followers; steady red
                       scenery like lava or sunsets is not dropped. Every pick is still checked by eye)
  --claude             have Claude review the top candidates' frame strips (needs ANTHROPIC_API_KEY)
  --talk / --no-talk   force or forbid transcript-first ranking. Default: automatic, per source, when its
                       transcript.json has 20+ words per minute of source (streams, shows, podcasts, interviews).
  --floor 0.8          talking sources only: drop moments scoring under this share of that source's best one.
                       A smaller strong batch beats a padded one (0 = keep everything).

Talking footage (transcript-first): candidates start and end on sentence boundaries, never mid-sentence, and
are ranked on the words as well as the picture:
  line       the opening sentence: short, lands a hook word / question / number, no filler start
  standalone makes sense to a cold viewer: doesn't open on "he / that / and / because..." pointing at earlier talk
  ending     stops on a finished sentence with a breath after it, not on a question whose answer is cut off
  energy     pace of speech and loudness, with the loud part late
Sources longer than 15 minutes yield at most 6 moments, 30 min 10, 60 min 15, and picks from one source are
spread at least 20 s apart and mixed across energy levels, so a batch isn't the same clip eleven times.

Story arc (moments of 10 s or more, talking or not): a feed clip can't build slowly. The best ones open high
(about 70 out of 100 for that source), spike within the first 10 seconds, then keep hitting new peaks with no
flat stretch longer than 6 s. A moment with that shape gains up to 8%; a slow start or a long flat middle loses
up to 8%, and the reason is listed.

Cut points on talking footage are also checked against the sound itself: the moment starts just after a real
pause and ends inside the pause that follows the last word (found with ffmpeg's silence detection, cached in
analysis/<source>/silences.json). Transcript word times can be 100-200 ms off, which is how a cut clips a
syllable. A moment whose last word runs straight into the next sound says so, and ranks a little lower.

Reactions: if sound_events.py has written analysis/<source>/events.json (laughter, screams, cheers, gasps heard
in the audio), a moment with a clear reaction gains up to 10%, most when the reaction comes in the last 40% (the
payoff landed), and the reaction and its second are listed.

What worked before: if the campaign's channel (rules.json) has learn/<channel>/priors.json (written by
learn.py build from real results), words that keep showing up in that channel's winners lift a moment by up
to 12%, and words that only show up in posts that stayed flat lower it. A nudge, never a filter.

Writes into <campaign>/analysis/:
  moments.json         ranked moments with scores, reasons and flags
  moments.md           the same as a readable table
  moments/NN_*.jpg     4-frame strip per moment (start, +1s, middle, end) for a quick visual check
  clips_draft.json     the moments in clips.json format (hooks left for you to write); clips.json is never touched

What it scores, mapped to what the platforms say officially:
  Instagram (Mosseri, 2025): the top ranking signals are watch time, likes and sends; sends matter most for
    reaching non-followers. Instagram for Creators: hook viewers in the first 3 seconds; reuploads, unoriginal
    content, watermarks, blur/low quality, borders, text covering most of the screen, over 3 minutes and violent
    content are not recommended to non-followers.
  YouTube (Shorts product lead, 2023): "the audience is the algorithm"; views count only when people choose to
    watch; no ideal length, so tell a complete moment; viewed-vs-swiped-away shows whether the opening works.
  So: hook = intensity in the first 1.5 s (watch time / viewed-vs-swiped), retention = no dead stretches,
  payoff = a peak near the end (complete moment, worth sending), loop = last frame resembles the first (rewatch),
  change = the end looks different from the start (a visible before -> after), replay = YouTube "Most replayed"
  when available. Dark or low-contrast windows lose up to 60% of their score: what can't be seen on a phone gets
  swiped. Recommendation gates (violence, length, low resolution) are
  checks, not scores. These are proxies built from the footage, not predictions: real results decide.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))  # scripts here run with python -P
import campaign  # noqa: E402

FPS = 4                 # analysis frames per second
SW, SH = 160, 90        # analysis frame size
AUDIO_SR = 8000
HOOK_S = 1.5            # the opening that decides swipe-or-watch
TAG_WORDS = {"wow", "satisfying", "chaotic", "insane", "reveal", "epic", "funny", "charming", "crazy", "boss", "fail"}
HOOK_WORDS = re.compile(
    r"\b(never|nobody|everyone|biggest|worst|best|insane|crazy|secret|wait|look|watch|what|how|why|no way|oh my|"
    r"finally|new|first|last|reveal|wow)\b", re.I)
WEIGHTS = {"hook": 0.27, "retention": 0.22, "payoff": 0.13, "change": 0.13, "loop": 0.05, "replay": 0.20}
TALK_WEIGHTS = {"line": 0.28, "standalone": 0.20, "ending": 0.14, "energy": 0.14, "signals": 0.24}
TALK_WPM = 20           # words per minute of source: above this the words carry the clip (gameplay with a
                        # few shouted lines stays on picture-and-sound ranking)
# opening words that point at something said earlier: a cold viewer has no idea what they refer to
CONTEXT_OPEN = {"he", "she", "it", "they", "that", "those", "these", "him", "her", "them", "and", "but", "so",
                "because", "then", "also", "which", "or", "anyway", "yeah", "yes", "no", "right", "exactly", "though"}
FILLER_OPEN = {"um", "uh", "like", "well", "okay", "ok", "alright", "so", "and", "i", "mean", "you", "know"}
DANGLING_END = {"and", "but", "so", "because", "the", "a", "to", "of", "or", "with", "that", "is", "was", "like"}
REACTIONS = ("laughter", "scream", "cheer", "gasp")
PRIOR_MAX = 0.12        # how far past results may move a moment's score, either way
DARK_LUMA = 60          # mean brightness (0-255) below this reads as a black screen on a phone
FLAT_CONTRAST = 28      # luma std below this = washed-out / foggy / empty picture


# ---------- feature extraction ----------

def probe(src: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", str(src)],
                         capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    s = j["streams"][0]
    return {"w": int(s["width"]), "h": int(s["height"]), "duration": float(j["format"]["duration"])}


def video_features(src: Path) -> dict:
    """Per analysis frame: motion, scene-cut, blood-like red share, plus a colour histogram for loop matching."""
    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(src),
                             "-vf", f"fps={FPS},scale={SW}:{SH}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            stdout=subprocess.PIPE)
    size = SW * SH * 3
    motion, cut, red, hists, luma, contrast, sat = [], [], [], [], [], [], []
    prev_g, prev_h = None, None
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        a = np.frombuffer(buf, np.uint8).reshape(SH, SW, 3).astype(np.int32)  # int32: 255*587 overflows int16
        g = (a[..., 0] * 299 + a[..., 1] * 587 + a[..., 2] * 114) // 1000
        h = np.concatenate([np.histogram(a[..., c], bins=16, range=(0, 256))[0] for c in range(3)]).astype(np.float32)
        h /= h.sum() + 1e-9
        r, gr, b = a[..., 0], a[..., 1], a[..., 2]
        red.append(float(((r > 120) & (r > gr * 2) & (r > b * 2)).mean()))
        luma.append(float(g.mean()))
        contrast.append(float(g.std()))
        sat.append(float((a.max(axis=2) - a.min(axis=2)).mean()))
        if prev_g is None:
            motion.append(0.0)
            cut.append(0.0)
        else:
            motion.append(float(np.abs(g - prev_g).mean()))
            cut.append(float(0.5 * np.abs(h - prev_h).sum()))  # 0 = same picture, 1 = totally different
        prev_g, prev_h = g, h
        hists.append(h)
    proc.wait()
    return {"motion": np.array(motion), "cut": np.array(cut), "red": np.array(red), "hist": np.array(hists),
            "luma": np.array(luma), "contrast": np.array(contrast), "sat": np.array(sat)}


def audio_loudness(src: Path, n: int) -> np.ndarray:
    """RMS loudness (dB) per analysis frame; zeros if the file has no audio."""
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1",
                           "-ar", str(AUDIO_SR), "-f", "s16le", "-"], capture_output=True)
    x = np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0
    hop = AUDIO_SR // FPS
    if len(x) < hop:
        return np.zeros(n)
    m = len(x) // hop
    rms = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(axis=1) + 1e-9)
    db = 20 * np.log10(rms)
    out = np.full(n, db.min() if len(db) else 0.0)
    out[: min(n, m)] = db[:n]
    return out


def rank01(x: np.ndarray) -> np.ndarray:
    """Percentile rank in 0..1, so every feature is on the same scale whatever the footage."""
    if len(x) == 0:
        return x
    order = x.argsort(kind="stable")
    r = np.empty(len(x))
    r[order] = np.arange(len(x))
    return r / max(len(x) - 1, 1)


def transcript_words(analysis: Path, name: str) -> list[tuple[float, float, str]]:
    p = analysis / name / "transcript.json"
    if not p.exists():
        return []
    rows = json.loads(p.read_text(encoding="utf-8"))
    return [(a, b, w) for r in rows for a, b, w in r.get("words", [])]


def replay_curve(spec: str, n: int, duration: float) -> np.ndarray | None:
    """YouTube 'Most replayed' values per analysis frame, via yt-dlp. None if unavailable."""
    url, _, off = spec.partition("@")
    offset = float(off or 0)
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        print(f"   heatmap: could not read {url}: {e}")
        return None
    hm = info.get("heatmap") or []
    if not hm:
        print("   heatmap: YouTube shows no 'Most replayed' data for this video (too new or too few views)")
        return None
    curve = np.zeros(n)
    t = np.arange(n) / FPS
    for seg in hm:
        a, b = seg["start_time"] + offset, seg["end_time"] + offset
        curve[(t >= a) & (t < b)] = seg["value"]
    print(f"   heatmap: {len(hm)} segments loaded")
    return curve


def transcript_sentences(analysis: Path, name: str) -> list[dict]:
    p = analysis / name / "transcript.json"
    if not p.exists():
        return []
    rows = json.loads(p.read_text(encoding="utf-8"))
    words = [(float(a), float(b), str(w).strip()) for r in rows for a, b, w in r.get("words", []) if str(w).strip()]
    if not words:      # no word times: fall back to the transcriber's own segments
        return [{"start": float(r["start"]), "end": float(r["end"]), "text": (r.get("text") or "").strip(),
                 "n": len((r.get("text") or "").split())} for r in rows if (r.get("text") or "").strip()]
    # Whisper's segments break mid-sentence, so rebuild sentences from the words: a sentence ends on . ? !
    # or where the speaker stops for 0.8 s; very long run-ons are split at a comma or a 0.35 s breath.
    out, cur = [], []
    for k, (a, b, w) in enumerate(words):
        cur.append((a, b, w))
        gap = words[k + 1][0] - b if k + 1 < len(words) else 9.0
        long = b - cur[0][0] > 14
        if re.search(r"[.?!][\"')\]]*$", w) or gap >= 0.8 or (long and (w.endswith(",") or gap >= 0.35)):
            out.append({"start": cur[0][0], "end": cur[-1][1], "text": " ".join(x[2] for x in cur), "n": len(cur)})
            cur = []
    return out


def _toks(text: str) -> list[str]:
    return re.findall(r"[a-z0-9$']+", text.lower())


def line_score(first: str) -> tuple[float, list[str]]:
    """How well the opening sentence works as a hook for someone who has never seen the source."""
    w, notes = _toks(first), []
    if not w:
        return 0.3, notes
    s = 0.45
    if len(w) <= 12:
        s += 0.15
    elif len(w) > 22:
        s -= 0.15
        notes.append("long first sentence: the point lands late")
    if HOOK_WORDS.search(first):
        s += 0.15
    if "?" in first or "!" in first:
        s += 0.10
    if re.search(r"[$]\s?\d|\b\d[\d,.]*\b", first):
        s += 0.10
    if re.search(r"\b(chat|you|your|guys|bro)\b", first, re.I):
        s += 0.05
    if w[0] in FILLER_OPEN and (len(w) < 2 or w[1] in FILLER_OPEN):
        s -= 0.20
        notes.append("opens on filler words")
    return float(min(1.0, max(0.0, s))), notes


def standalone_score(first: str) -> tuple[float, list[str]]:
    w = [x.split("'")[0] for x in _toks(first)]       # it's -> it, that's -> that
    if not w:
        return 0.5, []
    if first.lstrip("\"'( ")[:1].islower():
        return 0.2, ["starts mid-sentence"]
    if w[0] in CONTEXT_OPEN:
        return 0.25, [f'opens on "{w[0]}": needs the sentence before it, or a hook text that names the subject']
    if any(x in CONTEXT_OPEN - {"and", "but", "so", "or", "no", "yes", "yeah", "right"} for x in w[1:4]):
        return 0.7, []
    return 1.0, []


def ending_score(last: str, gap_after: float) -> tuple[float, list[str]]:
    w, notes = _toks(last), []
    s = 0.6 + min(0.3, max(0.0, gap_after) * 0.5)          # a breath after the last word = a clean out
    if re.search(r"(\.\.\.|…|,|-)$", last.rstrip()):
        s -= 0.35
        notes.append("ends mid-thought")
    elif last.rstrip().endswith("?"):
        s -= 0.35
        notes.append("ends on a question: the answer is cut off")
    if w and w[-1] in DANGLING_END and "ends mid-thought" not in notes:
        s -= 0.25
        notes.append("ends mid-thought")
    if last.rstrip().endswith("!"):
        s += 0.10
    return float(min(1.0, max(0.0, s))), notes


def load_priors(root: Path) -> dict:
    """learn\\<channel>\\priors.json of the campaign's channel: words seen in winners and in flat posts."""
    try:
        channel = json.loads((root / "rules.json").read_text(encoding="utf-8-sig")).get("channel")
        return json.loads((campaign.TOOL.parent / "learn" / channel / "priors.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def prior_mult(priors: dict, text: str) -> tuple[float, list[str]]:
    if not priors or not text:
        return 1.0, []
    low = " " + " ".join(_toks(text)) + " "
    up = [t for t in priors.get("win_terms", {}) if f" {t} " in low]
    down = [t for t in priors.get("lose_terms", {}) if f" {t} " in low]
    m = 1 + max(-PRIOR_MAX, min(PRIOR_MAX, 0.04 * len(up) - 0.03 * len(down)))
    return m, up[:4]


def reaction_curve(analysis: Path, name: str, n: int) -> tuple[np.ndarray, np.ndarray] | None:
    """Per analysis frame: the strongest reaction heard (0..1) and which kind (index into REACTIONS)."""
    p = analysis / name / "events.json"
    if not p.exists():
        return None
    try:
        ev = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    hop = float(ev.get("hop", 0.975))
    val, kind = np.zeros(n), np.zeros(n, dtype=int)
    for r in ev.get("rows", []):
        a, b = max(0, int((r["t"] - hop / 2) * FPS)), min(n, int((r["t"] + hop / 2) * FPS) + 1)
        best = max(range(len(REACTIONS)), key=lambda k: r.get(REACTIONS[k], 0.0))
        v = float(r.get(REACTIONS[best], 0.0))
        if b > a and v > val[a:b].max(initial=0.0):
            val[a:b], kind[a:b] = v, best
    return val, kind


def reaction_bonus(react, s: int, e: int) -> tuple[float, float, str]:
    """(multiplier, strength, note) for the window s..e."""
    if react is None or e <= s:
        return 1.0, 0.0, ""
    val, kind = react
    w = val[s:e]
    i = int(np.argmax(w))
    peak = float(w[i])
    if peak < 0.35:
        return 1.0, peak, ""
    late = i >= 0.6 * len(w)
    mult = 1 + min(0.10, 0.06 * peak + (0.04 if late else 0.0))
    return mult, peak, f"{REACTIONS[int(kind[s + i])]} at {(s + i) / FPS:.1f} s" + (" (late: the payoff lands)" if late else "")


def silences(src: Path, analysis: Path, name: str, duration: float) -> list[tuple[float, float]]:
    """Real pauses in the source's sound. Empty when the sound never drops (music or game audio under the talk):
    then cuts stay on the transcript's word times."""
    cache = analysis / name / "silences.json"
    if cache.exists():
        try:
            return [tuple(x) for x in json.loads(cache.read_text(encoding="utf-8"))["spans"]]
        except Exception:  # noqa: BLE001
            pass
    spans, used = [], None
    for thr in (-35, -28):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(src), "-vn", "-af",
                            f"silencedetect=noise={thr}dB:d=0.12", "-f", "null", "-"], capture_output=True, text=True)
        st = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
        en = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", r.stderr)]
        spans = [(max(0.0, a), b) for a, b in zip(st, en) if b > a]
        used = thr
        if sum(b - a for a, b in spans) >= 0.01 * max(duration, 1):
            break
        spans = []
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"threshold_db": used, "spans": spans}), encoding="utf-8")
    return spans


def snap_start(sil: list, word_start: float, start: float, floor: float) -> tuple[float, bool]:
    """Begin 60 ms before the sound resumes, when a pause ends just before the first word. False = no pause there."""
    for a, b in sil:
        if word_start - 0.6 <= b <= word_start + 0.25:
            return max(floor, a, b - 0.06), True
        if a > word_start + 0.25:
            break
    return start, False


def snap_end(sil: list, word_end: float, end: float, ceiling: float) -> tuple[float, bool]:
    """End 180 ms into the pause that follows the last word. False = no pause there: the cut is on the word time."""
    for a, b in sil:
        if word_end - 0.25 <= a <= word_end + 0.8:
            return min(ceiling, b, a + 0.18), True
        if a > word_end + 0.8:
            break
    return end, False


def arc_score(curve: np.ndarray) -> tuple[float, list[str]]:
    """Shape of a window's energy (values are 0..1 percentiles of the source, FPS per second)."""
    if len(curve) < 10 * FPS:
        return 0.5, []
    notes = []
    start = float(curve[:2 * FPS].mean())
    spike = float(curve[2 * FPS:10 * FPS].max())
    rest = curve[10 * FPS:]
    blocks = [rest[i:i + 8 * FPS] for i in range(0, len(rest), 8 * FPS) if len(rest[i:i + 8 * FPS]) >= 3 * FPS]
    repeak = float(np.mean([b.max() >= 0.8 for b in blocks])) if blocks else 1.0
    sec = curve[: (len(curve) // FPS) * FPS].reshape(-1, FPS).mean(axis=1)
    flat = run = 0
    for x in sec:
        run = run + 1 if x < 0.5 else 0
        flat = max(flat, run)
    if start < 0.5:
        notes.append("slow start: opens below the source's usual energy")
    if spike < 0.8:
        notes.append("no spike in the first 10 s")
    if flat > 6:
        notes.append(f"flat for {flat} s in a row")
    s = (0.30 * min(1.0, start / 0.7) + 0.30 * min(1.0, spike / 0.9) + 0.25 * repeak
         + 0.15 * max(0.0, 1 - max(0, flat - 6) / 10))
    return float(s), notes


# ---------- window scoring ----------

def score_source(name: str, src: Path, analysis: Path, args, heatmap_spec: str | None,
                 priors: dict | None = None) -> tuple[list[dict], dict]:
    meta = probe(src)
    vf = video_features(src)
    n = len(vf["motion"])
    if n < args.min * FPS:
        return [], meta
    loud = audio_loudness(src, n)
    onset = np.maximum(np.diff(loud, prepend=loud[0]), 0)
    cutflag = vf["cut"] > 0.35
    # how much is happening on screen and in the sound at each moment
    intensity = (0.40 * rank01(vf["motion"]) + 0.25 * rank01(loud) + 0.15 * rank01(onset)
                 + 0.20 * rank01(np.convolve(vf["cut"], np.ones(FPS) / FPS, mode="same")))
    # blood shows up as a sudden red flash; lava, sunsets and red worlds stay on screen. So compare each frame
    # with the red level around it (+-3 s) and flag only jumps. Still checked by eye before anything is used.
    red = vf["red"]
    k = 3 * FPS
    base = np.array([np.median(red[max(0, i - k):i + k + 1]) for i in range(len(red))])
    violent = (red - base > 0.004) & (red - base < 0.30)
    replay = replay_curve(heatmap_spec, n, meta["duration"]) if heatmap_spec else None
    if replay is not None and replay.max() > 0:
        replay = replay / replay.max()
    words = transcript_words(analysis, name)
    tags = sorted(TAG_WORDS & set(re.split(r"[_\-\s.]+", name.lower())))
    dead_thr = np.percentile(intensity, 25)
    priors = priors or {}
    react = reaction_curve(analysis, name, n)
    sil = []
    meta["reactions"] = react is not None
    sents = transcript_sentences(analysis, name)
    wpm = sum(x["n"] for x in sents) / max(meta["duration"] / 60, 0.1)
    talk = args.talk if args.talk is not None else (wpm >= TALK_WPM and sum(x["n"] for x in sents) >= 100)
    meta["talk"] = bool(talk and sents)
    if meta["talk"]:
        sil = silences(src, analysis, name, meta["duration"])
        meta["pauses"] = len(sil)
        return talk_candidates(name, sents, n, intensity, loud, vf, violent, replay, tags, priors, args, react, sil), meta

    lengths = range(int(args.min), int(args.max) + 1)
    hook_n = int(HOOK_S * FPS)
    cands = []
    for s in range(0, n - int(args.min * FPS), FPS // 2):          # start every 0.5 s
        if violent[s:s + int(args.min * FPS)].any() and not args.keep_violence:
            continue
        hook = float(intensity[s:s + hook_n].mean() * 0.7 + intensity[s:s + 3 * FPS].mean() * 0.3)
        best = None
        for L in lengths:
            e = s + L * FPS
            if e > n:
                break
            win = intensity[s:e]
            blocks = win[: (len(win) // FPS) * FPS].reshape(-1, FPS).mean(axis=1)
            dead = float((blocks < dead_thr).mean())
            retention = float(win.mean() * (1 - dead))
            tail = win[int(len(win) * 0.6):]
            payoff = float(min(1.0, tail.max() / (win.mean() + 1e-6) * 0.5))
            h0, h1 = vf["hist"][s], vf["hist"][e - 1]
            loop = float(1 - 0.5 * np.abs(h0 - h1).sum())
            # visible transformation: the picture at the end differs from the start (before -> after = payoff)
            a0 = vf["hist"][s:s + FPS].mean(axis=0)
            a1 = vf["hist"][e - FPS:e].mean(axis=0)
            change = float(min(1.0, 0.5 * np.abs(a0 - a1).sum() * 1.6))
            parts = {"hook": hook, "retention": retention, "payoff": payoff, "change": change, "loop": loop}
            if replay is not None:
                parts["replay"] = float(replay[s:e].mean())
            w = {k: WEIGHTS[k] for k in parts}
            score = sum(parts[k] * w[k] for k in parts) / sum(w.values())
            score *= 1 + 0.03 * (args.max - L) / max(args.max - args.min, 1)   # slight edge to shorter clips
            # readable on a phone: dark or flat windows lose most of their score (people swipe what they can't see)
            lum, con = float(vf["luma"][s:e].mean()), float(vf["contrast"][s:e].mean())
            vis = min(1.0, lum / DARK_LUMA) * min(1.0, con / FLAT_CONTRAST)
            score *= 0.4 + 0.6 * vis
            parts["visibility"] = round(vis, 3)
            arc_notes = []
            if L >= 10:
                parts["arc"], arc_notes = arc_score(intensity[s:e])
                score *= 0.92 + 0.16 * parts["arc"]
            rm, rpeak, rnote = reaction_bonus(react, s, e)
            score *= rm
            if rnote:
                parts["reaction"] = rpeak
                arc_notes = arc_notes + [rnote]
            if violent[s:e].any() and not args.keep_violence:
                break
            if best is None or score > best["score"]:
                best = {"start": s / FPS, "end": e / FPS, "score": score, "parts": parts, "dead": dead,
                        "arc_notes": arc_notes,
                        "dark": lum < DARK_LUMA, "brightness": round(lum, 1), "colour": round(float(vf["sat"][s:e].mean()), 1),
                        "violent": bool(violent[s:e].any())}
        if not best:
            continue
        # snap the start onto a scene cut within 1 s, so the clip opens on a clean shot
        lo, hi = max(0, s - FPS), min(n, s + FPS)
        cuts_near = np.nonzero(cutflag[lo:hi])[0]
        if len(cuts_near):
            shift = (lo + cuts_near[np.argmin(np.abs(lo + cuts_near - s))] - s) / FPS
            best["start"] = round(max(0.0, best["start"] + shift), 2)
            best["end"] = round(best["end"] + shift, 2)
        spoken = " ".join(w for a, b, w in words if best["start"] <= a < best["start"] + 3)
        if spoken and HOOK_WORDS.search(spoken):
            best["score"] *= 1.05
            best["hook_line"] = spoken
        if tags:
            best["score"] *= 1.05
        said = " ".join(w for a, b, w in words if best["start"] <= a < best["end"])
        pm, why = prior_mult(priors, said + " " + name.replace("_", " ").replace("-", " "))
        best["score"] *= pm
        if why:
            best["prior"] = why
        best.update(source=name, tags=tags, peak=float((s + int(np.argmax(intensity[s:int(best['end'] * FPS)]))) / FPS))
        cands.append(best)
    return cands, meta


def talk_candidates(name, sents, n, intensity, loud, vf, violent, replay, tags, priors, args, react=None,
                    sil=None) -> list[dict]:
    """Transcript-first: every run of whole sentences that fits the length range is a candidate."""
    pace = np.zeros(n)                                   # words per second around each analysis frame
    for x in sents:
        a, b = int(x["start"] * FPS), max(int(x["start"] * FPS) + 1, int(x["end"] * FPS))
        pace[a:b] += x["n"] / max(x["end"] - x["start"], 0.3)
    energy_curve = 0.5 * rank01(pace) + 0.5 * rank01(loud)
    dead_thr = np.percentile(intensity, 25)
    cands = []
    for i, first in enumerate(sents):
        prev_end = sents[i - 1]["end"] if i else 0.0
        start = max(prev_end, first["start"] - 0.15, 0.0)
        if sil:
            start, clean_in = snap_start(sil, first["start"], start, max(0.0, prev_end - 0.05))
            rough_in = not clean_in and i > 0
        else:
            rough_in = False
        ls, lnotes = line_score(first["text"])
        ss, snotes = standalone_score(first["text"])
        if rough_in:
            snotes = snotes + ["no pause before the first word: check the cut doesn't catch the end of the previous one"]
        for j in range(i, len(sents)):
            last = sents[j]
            nxt = sents[j + 1]["start"] if j + 1 < len(sents) else n / FPS
            end = min(last["end"] + 0.25, nxt, n / FPS)
            clean_out = True
            if sil:
                end, clean_out = snap_end(sil, last["end"], end, n / FPS)
            L = end - start
            if L < args.min:
                continue
            if L > args.max:
                break
            s, e = int(start * FPS), min(n, max(int(end * FPS), int(start * FPS) + FPS))
            if violent[s:e].any() and not args.keep_violence:
                break
            if j > i and sents[j]["start"] - sents[j - 1]["end"] > 4.0:
                break                                    # a long silence inside = two different moments
            win = intensity[s:e]
            blocks = win[: (len(win) // FPS) * FPS].reshape(-1, FPS).mean(axis=1)
            dead = float((blocks < dead_thr).mean()) if len(blocks) else 0.0
            hook = float(intensity[s:s + int(HOOK_S * FPS)].mean())
            retention = float(win.mean() * (1 - dead))
            tail = win[int(len(win) * 0.6):]
            payoff = float(min(1.0, tail.max() / (win.mean() + 1e-6) * 0.5))
            loop = float(1 - 0.5 * np.abs(vf["hist"][s] - vf["hist"][e - 1]).sum())
            en = energy_curve[s:e]
            energy = float(0.6 * en.mean() + 0.4 * en[int(len(en) * 0.6):].max())
            es, enotes = ending_score(last["text"], nxt - last["end"])
            if not clean_out:
                es = max(0.0, es - 0.1)
                enotes = enotes + ["no pause after the last word: check the cut doesn't clip the next sound"]
            signals = 0.35 * hook + 0.35 * retention + 0.30 * payoff
            parts = {"hook": hook, "retention": retention, "payoff": payoff, "loop": loop, "line": ls,
                     "standalone": ss, "ending": es, "energy": energy}
            score = (TALK_WEIGHTS["line"] * ls + TALK_WEIGHTS["standalone"] * ss + TALK_WEIGHTS["ending"] * es
                     + TALK_WEIGHTS["energy"] * energy + TALK_WEIGHTS["signals"] * signals)
            if replay is not None:
                parts["replay"] = float(replay[s:e].mean())
                score = 0.8 * score + 0.2 * parts["replay"]
            lum, con = float(vf["luma"][s:e].mean()), float(vf["contrast"][s:e].mean())
            vis = min(1.0, lum / DARK_LUMA) * min(1.0, con / FLAT_CONTRAST)
            score *= 0.4 + 0.6 * vis
            parts["visibility"] = round(vis, 3)
            arc_notes = []
            if L >= 10:
                parts["arc"], arc_notes = arc_score(0.5 * intensity[s:e] + 0.5 * energy_curve[s:e])
                score *= 0.92 + 0.16 * parts["arc"]
            rm, rpeak, rnote = reaction_bonus(react, s, e)
            score *= rm
            if rnote:
                parts["reaction"] = rpeak
                arc_notes = arc_notes + [rnote]
            text = " ".join(x["text"] for x in sents[i:j + 1])
            pm, why = prior_mult(priors, text + " " + name.replace("_", " ").replace("-", " "))
            score *= pm * (1.05 if tags else 1.0)
            c = {"start": round(start, 2), "end": round(end, 2), "score": score, "parts": parts, "dead": dead,
                 "dark": lum < DARK_LUMA, "brightness": round(lum, 1), "colour": round(float(vf["sat"][s:e].mean()), 1),
                 "violent": bool(violent[s:e].any()), "source": name, "tags": tags, "talk": True,
                 "hook_line": first["text"], "last_line": last["text"], "text": text,
                 "notes": lnotes + snotes + enotes + arc_notes,
                 "energy_level": "high" if energy >= 0.66 else "calm" if energy < 0.45 else "medium",
                 "peak": float((s + int(np.argmax(intensity[s:e]))) / FPS)}
            if why:
                c["prior"] = why
            cands.append(c)
    return cands


def yield_cap(duration_s: float) -> int:
    """How many strong clips a talking source of this length can honestly give."""
    m = duration_s / 60
    return 3 if m < 15 else 6 if m < 30 else 10 if m < 60 else 15


def pick(cands: list[dict], top: int, per_source: int, metas: dict | None = None, floor: float = 0.0) -> list[dict]:
    """Best first, no overlapping windows, at most per_source from one file. Talking sources also get: a cap
    from the source's length, a score floor against padding, 20 s between picks, and a mix of energy levels."""
    metas = metas or {}
    best_of = {}
    for c in cands:
        best_of[c["source"]] = max(best_of.get(c["source"], 0.0), c["score"])
    chosen, count, levels = [], {}, {}
    pool = sorted(cands, key=lambda c: c["score"], reverse=True)
    while pool and len(chosen) < top:
        # each energy level already picked from this source makes another of the same level a little less wanted
        c = max(pool, key=lambda c: c["score"] * (0.96 ** levels.get((c["source"], c.get("energy_level")), 0)
                                                 if c.get("talk") else 1.0))
        pool.remove(c)
        talk = bool(c.get("talk"))
        cap = yield_cap(metas.get(c["source"], {}).get("duration", 0)) if talk else per_source
        if count.get(c["source"], 0) >= cap:
            continue
        if talk and floor and c["score"] < floor * best_of[c["source"]]:
            continue
        apart = 20.0 if talk else 0.0
        if any(o["source"] == c["source"] and min(o["end"], c["end"]) - max(o["start"], c["start"]) > -apart
               for o in chosen):
            continue
        chosen.append(c)
        count[c["source"]] = count.get(c["source"], 0) + 1
        if talk:
            levels[(c["source"], c.get("energy_level"))] = levels.get((c["source"], c.get("energy_level")), 0) + 1
    return sorted(chosen, key=lambda c: c["score"], reverse=True)


def reasons(c: dict) -> list[str]:
    p, out = c["parts"], []
    if c.get("talk"):
        out.append(f'opens: "{c["hook_line"][:70]}"')
        if p["line"] >= 0.75:
            out.append("strong opening line")
        if p["standalone"] >= 1.0 and p["ending"] >= 0.75:
            out.append("stands alone, clean ending")
        out += c.get("notes", [])
        if p.get("arc", 0) >= 0.85:
            out.append("opens high and keeps peaking")
        out.append(f'{c["energy_level"]} energy')
        if c.get("prior"):
            out.append("words from past winners: " + ", ".join(c["prior"]))
        if c.get("dark"):
            out.append(f"DARK (brightness {c['brightness']}/255): hard to see on a phone, brighten or skip")
        if p.get("replay", 0) >= 0.6:
            out.append("YouTube viewers replay this part")
        return out
    if c.get("prior"):
        out.append("words from past winners: " + ", ".join(c["prior"]))
    if p.get("arc", 0) >= 0.85:
        out.append("opens high and keeps peaking")
    out += c.get("arc_notes", [])
    if p["hook"] >= 0.65:
        out.append("strong opening (busy first 1.5 s)")
    elif p["hook"] < 0.45:
        out.append("weak opening: consider a hook text or a later start")
    if c["dead"] == 0:
        out.append("no dead stretch")
    elif c["dead"] > 0.25:
        out.append(f"{int(c['dead'] * 100)}% of seconds are quiet")
    if p["payoff"] >= 0.75:
        out.append("builds to a peak near the end")
    if p.get("change", 0) >= 0.6:
        out.append("big visible change from start to end (before/after payoff)")
    if c.get("dark"):
        out.append(f"DARK (brightness {c['brightness']}/255): hard to see on a phone, brighten or skip")
    elif p.get("visibility", 1) < 0.8:
        out.append("low contrast: looks flat on a phone")
    if p["loop"] >= 0.8:
        out.append("end looks like the start (loops well)")
    if p.get("replay", 0) >= 0.6:
        out.append("YouTube viewers replay this part")
    if c.get("hook_line") and not c.get("talk"):
        out.append(f'opening line: "{c["hook_line"][:60]}"')
    if c["tags"]:
        out.append("brand tagged the file: " + ", ".join(c["tags"]))
    return out


# ---------- outputs ----------

def strip(src: Path, c: dict, dst: Path) -> None:
    times = [c["start"] + 0.1, c["start"] + 1.0, (c["start"] + c["end"]) / 2, c["end"] - 0.2]
    frames = []
    for t in times:
        raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(src),
                              "-frames:v", "1", "-vf", "scale=320:180", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True).stdout
        if len(raw) == 320 * 180 * 3:
            frames.append(np.frombuffer(raw, np.uint8).reshape(180, 320, 3))
    if not frames:
        return
    img = np.concatenate(frames, axis=1)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{img.shape[1]}x{img.shape[0]}", "-i", "-", "-frames:v", "1", str(dst)],
                   input=img.tobytes(), check=True)


CLAUDE_SCHEMA = {
    "type": "object",
    "properties": {"moments": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "rank": {"type": "integer"},
            "hook": {"type": "integer", "description": "0-10: would a stranger stop scrolling in the first second?"},
            "send": {"type": "integer", "description": "0-10: would someone send this to a friend?"},
            "payoff": {"type": "integer", "description": "0-10: does it land as a complete moment?"},
            "risk": {"type": "string", "description": "brief-rule or recommendation risk, or empty"},
            "hook_text": {"type": "string", "description": "on-screen hook, max 8 words, true to the clip"},
        },
        "required": ["rank", "hook", "send", "payoff", "risk", "hook_text"], "additionalProperties": False}}},
    "required": ["moments"], "additionalProperties": False,
}


def claude_review(root: Path, moments: list[dict], strips: Path) -> None:
    import os
    import anthropic
    rules = ""
    for p in [root / "rules.md", *sorted((root / "brief").glob("*.md"))]:
        if p.exists():
            rules += p.read_text(encoding="utf-8")[:6000] + "\n"
    content = [{"type": "text", "text": (
        "You review candidate moments for short vertical clips (Instagram Reels, YouTube Shorts) cut from a brand's "
        "campaign footage. Each image is 4 frames: start, +1 s, middle, end. Judge as the platforms rank: Instagram "
        "weights watch time, likes and sends (sends most for non-followers) and says to hook viewers in the first "
        "3 seconds; YouTube counts only intentional views and favours complete moments people choose to watch. "
        "Flag anything the campaign rules or recommendation guidelines would block (violence, misleading claims). "
        "Hook text must be true to what is shown, no rage bait, max 8 words.\n\n"
        f"Campaign rules:\n{rules or '(none saved)'}\n\nCandidates follow.")}]
    for i, m in enumerate(moments, 1):
        img = strips / f"{i:02d}_{m['source'][:40]}.jpg"
        if not img.exists():
            continue
        content.append({"type": "text", "text": f"rank {i}: {m['source']} {m['start']:.1f}-{m['end']:.1f}s, "
                                                 f"signals {json.dumps({k: round(v, 2) for k, v in m['parts'].items()})}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                     "data": base64.b64encode(img.read_bytes()).decode()}})
    client = anthropic.Anthropic()
    with client.messages.stream(
        model=os.environ.get("CLIPPER_MODEL", "claude-opus-5-5"),
        max_tokens=8000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": CLAUDE_SCHEMA}},
        messages=[{"role": "user", "content": content}],
    ) as stream:
        resp = stream.get_final_message()
    if resp.stop_reason == "refusal":
        print("   Claude declined the review; keeping signal scores only")
        return
    text = next(b.text for b in resp.content if b.type == "text")
    for r in json.loads(text)["moments"]:
        if 1 <= r["rank"] <= len(moments):
            m = moments[r["rank"] - 1]
            m["claude"] = r
            m["score_signals"] = m["score"]
            m["score"] = 0.6 * m["score"] + 0.4 * (r["hook"] * 0.45 + r["send"] * 0.35 + r["payoff"] * 0.2) / 10
    moments.sort(key=lambda m: m["score"], reverse=True)


def main() -> None:
    root, rest = campaign.from_argv("find_moments.py <campaign> [options]")
    ap = argparse.ArgumentParser(prog="find_moments.py <campaign>")
    ap.add_argument("--sources", default="")
    ap.add_argument("--min", type=float, default=7)
    ap.add_argument("--max", type=float, default=15)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--per-source", type=int, default=3)
    ap.add_argument("--heatmap", default="")
    ap.add_argument("--keep-violence", action="store_true")
    ap.add_argument("--claude", action="store_true")
    ap.add_argument("--talk", dest="talk", action="store_true", default=None)
    ap.add_argument("--no-talk", dest="talk", action="store_false")
    ap.add_argument("--floor", type=float, default=0.8)
    args = ap.parse_args(rest)
    if args.max > 180:
        sys.exit("--max over 180 s: Instagram does not recommend Reels over 3 minutes")

    src_dir, analysis = root / "source", root / "analysis"
    names = [s for s in args.sources.split(",") if s] or [p.stem for p in sorted(src_dir.glob("*.mp4"))]
    if not names:
        sys.exit(f"no .mp4 files in {src_dir}")
    if args.heatmap and len(names) != 1:
        sys.exit("--heatmap needs exactly one source (use --sources)")

    priors = load_priors(root)
    if priors:
        print(f"using what worked on {priors.get('channel', 'this channel')}: {len(priors.get('win_terms', {}))} winning "
              f"and {len(priors.get('lose_terms', {}))} flat word patterns (built {priors.get('built', '?')})", flush=True)
    all_cands, metas = [], {}
    for name in names:
        print(f"== {name}", flush=True)
        cands, meta = score_source(name, src_dir / f"{name}.mp4", analysis, args, args.heatmap or None, priors)
        metas[name] = meta
        all_cands += cands
        print(f"   {meta['duration']:.0f}s, {meta['w']}x{meta['h']}, {len(cands)} candidate windows"
              f"{' (transcript-first)' if meta.get('talk') else ''}"
              f"{' + reactions heard' if meta.get('reactions') else ''}", flush=True)

    moments = pick(all_cands, args.top, args.per_source, metas, args.floor)
    for m in moments:
        meta = metas[m["source"]]
        m["flags"] = []
        if min(meta["w"], meta["h"]) < 720:
            m["flags"].append(f"source is {meta['w']}x{meta['h']}: low resolution is not recommended")
        if m["violent"]:
            m["flags"].append("red flashes in the clip (blood, or just fire/lava/red objects): check against the brief")
        m["reasons"] = reasons(m)

    strips = analysis / "moments"
    strips.mkdir(parents=True, exist_ok=True)
    for old in strips.glob("*.jpg"):
        old.unlink()
    for i, m in enumerate(moments, 1):
        strip(src_dir / f"{m['source']}.mp4", m, strips / f"{i:02d}_{m['source'][:40]}.jpg")

    if args.claude:
        print("== Claude review", flush=True)
        claude_review(root, moments, strips)
        for old in strips.glob("*.jpg"):     # re-number strips after re-ranking
            old.unlink()
        for i, m in enumerate(moments, 1):
            strip(src_dir / f"{m['source']}.mp4", m, strips / f"{i:02d}_{m['source'][:40]}.jpg")

    for m in moments:
        m["score"] = round(m["score"], 3)
        m["parts"] = {k: round(v, 3) for k, v in m["parts"].items()}
        m.pop("text", None)
        m.pop("arc_notes", None)
    (analysis / "moments.json").write_text(json.dumps(moments, indent=1, ensure_ascii=False), encoding="utf-8")

    lines = ["| # | score | source | start-end | why | flags |", "|---|---|---|---|---|---|"]
    for i, m in enumerate(moments, 1):
        why = "; ".join(m["reasons"]) + (f"; Claude hook: {m['claude']['hook_text']}" if m.get("claude") else "")
        lines.append(f"| {i} | {m['score']:.2f} | {m['source']} | {m['start']:.1f}-{m['end']:.1f} | {why} | "
                     f"{'; '.join(m['flags'])} |")
    (analysis / "moments.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    draft = [{"id": f"{i:02d}_{re.sub(r'[^a-z0-9]+', '_', m['source'].lower())[:30].strip('_')}",
              "source": m["source"], "start": m["start"], "end": m["end"],
              "hook": m.get("claude", {}).get("hook_text") or "TODO write the hook",
              "cover": round(m["peak"], 2)} for i, m in enumerate(moments, 1)]
    no_transcript = set()
    for d in draft:   # word-by-word captions need analyze.py's transcript; render.py crashes without it
        if (analysis / d["source"] / "transcript.json").exists():
            d["captions"] = "whisper"
        else:
            no_transcript.add(d["source"])
    if no_transcript:
        print(f"note: no transcript for {len(no_transcript)} source(s), so their drafts have no captions. "
              "Run analyze.py first if they have speech.")
    (analysis / "clips_draft.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(moments)} moments -> {analysis / 'moments.md'}  (strips in {strips})")


if __name__ == "__main__":
    main()
