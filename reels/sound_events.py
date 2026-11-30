r"""Hear what loudness can't tell apart: laughter, screams, cheers and gasps in a source's audio.

usage: sound_events.py <campaign> [source ...]      all sources in source\ when none is named
       sound_events.py --get-model                  download the model once (4 MB, from Google's model store)
Writes <campaign>\analysis\<source>\events.json:
  {"hop": 0.975, "rows": [{"t": 12.2, "laughter": 0.81, "scream": 0.02, "cheer": 0.10, "gasp": 0.0}, ...]}
find_moments.py reads that file when it exists: a moment with a clear reaction in it ranks higher, most of all
when the reaction comes late (the payoff landed), and the reaction's time is listed with the pick.

Needs the `mediapipe` package (pip install mediapipe) and Google's YAMNet audio model in models\yamnet.tflite.
Everything runs on this PC. Without them this script says what is missing and find_moments.py works as before.
A streamer laughing or a crowd cheering is a strong sign that something happened; a quiet funny line is not
heard by this. It is one more signal for the shortlist, never a reason to skip looking at the footage.
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import campaign  # noqa: E402

MODEL = campaign.TOOL.parent / "models" / "yamnet.tflite"
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite"
SR = 16000
CHUNK_S = 300
# YAMNet's own class names, grouped by the reaction they mean for a clip
GROUPS = {
    "laughter": ("laughter", "giggle", "snicker", "belly laugh", "chuckle, chortle", "baby laughter"),
    "scream": ("screaming", "shout", "yell", "whoop", "bellow", "children shouting"),
    "cheer": ("cheering", "applause", "clapping", "crowd"),
    "gasp": ("gasp",),
}


def get_model() -> None:
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {MODEL_URL}")
    urllib.request.urlretrieve(MODEL_URL, MODEL)
    print(f"saved {MODEL} ({MODEL.stat().st_size // 1024} KB)")


def classifier():
    try:
        from mediapipe.tasks.python import BaseOptions, audio
        from mediapipe.tasks.python.components import containers
    except Exception as e:  # noqa: BLE001
        sys.exit(f"mediapipe isn't installed in this Python ({e}): .venv\\Scripts\\python.exe -m pip install mediapipe")
    if not MODEL.exists():
        sys.exit(f"model missing: {MODEL}. Get it once with  sound_events.py --get-model  (4 MB, ask the user first)")
    c = audio.AudioClassifier.create_from_options(audio.AudioClassifierOptions(
        base_options=BaseOptions(model_asset_path=str(MODEL)), max_results=-1))
    return c, containers


def run(src: Path, dst: Path) -> int:
    c, containers = classifier()
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                               capture_output=True, text=True).stdout.strip() or 0)
    rows = []
    t0 = 0.0
    while t0 < dur:
        raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t0}", "-t", f"{CHUNK_S}", "-i", str(src),
                              "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True).stdout
        x = np.frombuffer(raw, np.float32)
        if len(x) < SR:
            break
        for r in c.classify(containers.AudioData.create_from_array(x, SR)):
            cats = {k.category_name.lower(): k.score for k in r.classifications[0].categories}
            row = {"t": round(t0 + (r.timestamp_ms or 0) / 1000 + 0.49, 2)}
            for g, names in GROUPS.items():
                row[g] = round(float(max((cats.get(n, 0.0) for n in names), default=0.0)), 3)
            rows.append(row)
        t0 += CHUNK_S
    c.close()
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps({"hop": 0.975, "rows": rows}), encoding="utf-8")
    return len(rows)


def main() -> None:
    if "--get-model" in sys.argv:
        return get_model()
    root, names = campaign.from_argv("sound_events.py <campaign> [source ...]")
    names = names or [p.stem for p in sorted((root / "source").glob("*.mp4"))]
    for name in names:
        n = run(root / "source" / f"{name}.mp4", root / "analysis" / name / "events.json")
        ev = json.loads((root / "analysis" / name / "events.json").read_text(encoding="utf-8"))["rows"]
        loud = {g: sum(r[g] >= 0.5 for r in ev) for g in GROUPS}
        print(f"{name}: {n} seconds heard · " + ", ".join(f"{g} {k} s" for g, k in loud.items()))


if __name__ == "__main__":
    main()
