r"""Speak lines in the user's cloned voice with VoiceStudio, running on this PC. Called by voice.py when the
engine is "voicestudio"; not meant to be run by hand.

usage: voice_vs.py <job.json>
job.json: {"ref": "likeness/voice_ref.wav", "lines": [{"text": "...", "out": "path.wav"}, ...]}

VoiceStudio (github.com/debpalash/VoiceStudio, AGPL-3.0, used here as a separate program through its local
ElevenLabs-style API: no code of it is copied) must be installed and open. It listens on http://127.0.0.1:3900
and needs no key from this PC. This script only ever talks to that local address: the voice sample is sent to
the app on this machine, never to the internet. Change the address with CLIPPER_VS_URL only to another local one.

The first run saves likeness\voice_ref.wav in VoiceStudio as the voice "clipper-me" and reuses it afterwards
(set CLIPPER_VS_VOICE to use another saved voice by name or id). The model that speaks is whichever engine is
active in VoiceStudio. Check that model's licence in VoiceStudio's Model Manager: its default (OmniVoice) is
non-commercial, so pick a model that allows commercial use for posts on an account that earns.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("CLIPPER_VS_URL", "http://127.0.0.1:3900").rstrip("/") + "/elevenlabs"
VOICE_NAME = "clipper-me"


def local_only() -> None:
    host = urllib.parse.urlparse(BASE).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        sys.exit(f"CLIPPER_VS_URL must be a local address (got {host}): the voice sample never leaves this PC")


def call(method: str, path: str, body: bytes | None = None, ctype: str | None = None, timeout: int = 600) -> bytes:
    req = urllib.request.Request(BASE + path, data=body, method=method)
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"VoiceStudio answered {e.code} on {path}: {e.read()[:300].decode('utf-8', 'replace')}")
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"can't reach VoiceStudio at {BASE} ({e}). Open the VoiceStudio app first (it serves "
                 "http://127.0.0.1:3900 while it is open), or use the default engine: voice.py make without "
                 "--engine voicestudio")


def voice_id(ref: Path) -> str:
    want = os.environ.get("CLIPPER_VS_VOICE", VOICE_NAME)
    voices = json.loads(call("GET", "/v1/voices")).get("voices", [])
    for v in voices:
        if want in (v.get("voice_id"), v.get("name")):
            return v["voice_id"]
    if want != VOICE_NAME:
        sys.exit(f'no voice called "{want}" in VoiceStudio; saved voices: ' + ", ".join(v.get("name", "?") for v in voices))
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{VOICE_NAME}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"voice_ref.wav\"\r\n"
            "Content-Type: audio/wav\r\n\r\n").encode() + ref.read_bytes() + f"\r\n--{b}--\r\n".encode()
    out = json.loads(call("POST", "/v1/voices/add", body, f"multipart/form-data; boundary={b}"))
    print(f'saved your voice sample in VoiceStudio as "{VOICE_NAME}"', flush=True)
    return out["voice_id"]


def main() -> None:
    local_only()
    job = json.load(open(sys.argv[1], encoding="utf-8"))
    vid = voice_id(Path(job["ref"]))
    for line in job["lines"]:
        wav = call("POST", f"/v1/text-to-speech/{urllib.parse.quote(vid)}?output_format=wav_44100",
                   json.dumps({"text": line["text"]}).encode(), "application/json")
        if wav[:4] != b"RIFF":
            sys.exit(f"VoiceStudio did not return a wav for: {line['text'][:40]}")
        Path(line["out"]).write_bytes(wav)
        print("spoke", line["out"], flush=True)


if __name__ == "__main__":
    main()
