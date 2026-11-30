# Third-party skills in setup\claude\skills

The ig-* skills come from https://github.com/Jakeschincariol/instagram-agent-skill and the yt-* skills from
https://github.com/jakeschincariol/youtube-agent-skill, copied unchanged on 2026-11-30. Both are MIT licensed:

MIT License

Copyright (c) 2026 Jake Schincariol

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Other third-party tools (not copied into this folder)

- **open-higgsfield-skills** (https://github.com/mojomast/open-higgsfield-skills, MIT, (c) 2026 Kyle Durepos):
  downloaded by `setup\setup_aigen.ps1` at commit 5a1a2d4 into `vendor\open-higgsfield-skills`; its skills are
  copied unchanged to `aigen\.claude\skills`. The models it drives have their own licences: see its
  `THIRD_PARTY_LICENSES.md` and `licenses\`.
- **VoiceStudio** (https://github.com/debpalash/VoiceStudio, AGPL-3.0): a separate program the user installs.
  `reels\voice_vs.py` only calls its local API; none of its code is in this project. Its model weights have
  their own licences (the default OmniVoice weights are non-commercial).
- **last30days** (https://github.com/mvanhorn/last30days-skill, MIT, (c) 2026 Matt Van Horn): a Claude Code
  plugin the user installs; the `niche-research` skill calls it. None of its code is in this project.
- **ffmpeg-skill** (https://github.com/kajisho5/ffmpeg-skill, MIT, (c) kajisho5): the loudness targets, platform
  limits and safe-zone figures in `reels\finish.py` and `reels\edit_viral.py` follow its tables; no code copied.
- **claude-shorts** (https://github.com/agricidaniel/claude-shorts, MIT): the idea of snapping cuts to real
  silences in `reels\find_moments.py`; no code copied.
