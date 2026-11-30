# Clipper

A local tool for making short vertical clips, driven by Claude Code. It has two engines:

- **Campaign engine (`reels\`)**: for paid short-form clipping campaigns (Instagram Reels, YouTube Shorts,
  TikTok) and for organic posts. It finds the moments, edits them into real clips (cuts, zooms, word captions,
  optional desk frame), scores every clip before it ships, writes the posting plan and phone reminders, and learns
  from each channel's results.
- **Long-video engine (`server\`)**: paste a YouTube, Twitch or Kick link and get vertical 1080x1920 clips with
  face tracking and word-by-word captions, plus a daily trending job. It started as a local rebuild of
  [vugolaai.com/youtube-clip-maker](https://www.vugolaai.com/youtube-clip-maker).

Everything runs on your own Windows PC. Nothing is posted, scheduled, joined or submitted without your yes.
This repository is a shareable export: example handles only, no keys, no campaign data, no analytics.

## The campaign pipeline

```
find-campaigns  ->  campaign-pack  ->  meta-schedule            channel-review
(rank the top 5     (moments, edit,    (schedule the plan       (results -> playbook ->
 for a channel)      score, covers,     after one yes)           better clips next batch)
                     plan, reminders)
```

One command runs it for a channel: `/go <channel>` (`/go all` for every channel, `/go <channel> organic` for
organic posts). Each channel in `channels.json` has its own niche, frame, watchlist, pass mark and playbook.

### Skills (`.claude\skills`, source in `setup\claude\skills`)

| Skill | What it does |
|---|---|
| `find-campaigns` | Reads Content Rewards in Chrome and ranks the top 5 campaigns for a channel by niche fit, views needed to get paid and budget left. Joins only after you pick one and say yes, then pulls the brief and footage. |
| `campaign-pack` | Brief PDF in `inbox\` -> edited clips, covers, posting-plan PDF, `schedule.ics` phone reminders. |
| `meta-schedule` | Schedules a plan's posts after one yes for the whole listed schedule: through the official Instagram and YouTube APIs when they are set up (`post_api.py`, no size limit), otherwise in Meta Business Suite and YouTube Studio through Claude in Chrome (clips over 10 MB are then left for you). |
| `channel-review` | The learning loop: pulls post results, joins them with how each clip was made, and writes that channel's playbook. Also checks account status and scouts the watchlist. |
| `niche-research` | What people in the channel's niche are reacting to this month (Reddit, YouTube, TikTok, Instagram), written to `learn\<channel>\trends.md` as topics, questions, arguments and angles for the next batch. Uses the third-party `last30days` plugin when installed, without browser cookies. |
| `gamer-organic` | Organic (non-ad) posts from your own gameplay recordings in `own\<game>\`. |
| `ig-*`, `yt-*` | 24 third-party writing helpers for organic posts (captions, carousels, stories, titles, audits). MIT, by Jake Schincariol, copied unchanged; see `setup\THIRD_PARTY.md`. They only draft. |

Commands: `/go`, `/new-campaign`, `/daily-clips`.

### How a clip gets made

1. **Find the moments** (`find_moments.py`). Gameplay and trailers are ranked on picture and sound: a busy first
   1.5 s, no dead stretches, a payoff near the end, a visible change, loop, brightness, and YouTube "Most
   replayed" when available. Talking footage with a transcript (`transcribe.py`) is ranked from the words:
   moments start and end on whole sentences and are scored on the opening line, whether they make sense to
   someone who never saw the source, a finished ending and energy. Each pick lists its faults ("opens on 'he'",
   "ends on a question: the answer is cut off"). A source yields only what it honestly holds, and violent
   windows are dropped by default.
   If `sound_events.py` has run (optional: `pip install mediapipe` and `sound_events.py --get-model`), laughter,
   screams, cheers and gasps heard in the audio lift a moment, most when they come late.
2. **Judge** (`judge.py`): the agent looks at each shortlisted moment and gives the nine-part content score:
   hook, emotion, surprise, humor, clarity, payoff, talkability, shareability, rewatch, each 0-10 with a written
   reason. Moments under the channel's `min_judge` (default 60) are dropped and the rest are re-ranked (60%
   signals, 40% judge). It is a guide for sorting, recorded next to each clip's real results.
3. **Story arc.** Moments of 10 s or more are checked for shape: open high, spike within 10 s, keep peaking,
   no flat stretch over 6 s.
4. **Edit** (`edit_viral.py`): a beat every 1-2.5 s, hook on screen in frame 1, word captions, optional desk
   frame with an OLED look, speaker framing for talking clips (`speech_edit.py`, `speaker.py`). Top quality,
   no size limit, no transition sounds.
5. **Score** (`predict.py`): a rule-based pre-publish score out of 100 (opening, pacing, hold, payoff, craft)
   with the weak seconds and the fix for each. No clip ships below the channel's `min_score` (default 80): the
   agent fixes the edit and re-renders, up to three rounds, then replaces or drops the clip. It is a check on
   the editing, not a forecast of views.
6. **Finish** (`finish.py`): the sound is normalised to -14 LUFS with the picture copied untouched, the file is
   checked against each planned platform, and every text card is checked against the zones the apps cover with
   their own buttons and captions. A FAIL blocks the clip.
7. **Plan and check** (`check_plan.py`): the brief's rules (tags, disclosure, hashtags, banned words), the
   roughly 125 characters of caption the Instagram feed shows, AI labels, then `schedule.csv` and
   `schedule.ics`.

### Posting through the APIs (`post_api.py`)

Optional. With your own Meta app token and Google OAuth client in `.env` (steps in `setup\API_POSTING.md`),
approved posts go out through the official APIs: YouTube uploads are scheduled by YouTube itself; Instagram
reels are published at their time by a timer (`setup\register_poster.ps1`). It refuses anything not approved,
changed since approval, unscored or under the pass mark, and logs every post's link in `scheduled.json`.
`post_api.py check` shows whether each channel is ready and how long the Instagram token has left.

### The learning loop

`channel-review` runs `learn.py` and `scout.py` and writes `learn\<channel>\`:

- `playbook.md`: what to do more of, what to stop, hits to remake, flops and their one lesson, tests for the
  next batch. Groups under 4 posts are listed as "too few to tell".
- **Account status**: read first on Instagram. If the account or some reels are not being recommended, that is
  reported before any advice about hooks or moments.
- **Wording audit**: the exact words in hooks and captions, winners against the rest. The stronger patterns go
  to `priors.json`, which the moment finder reads on the next batch.
- **Retention**: average play time against each clip's real length, and `retention.py` for a clip's retention
  curve (YouTube Studio or a reel's Instagram insights): opening loss, the beat on screen at each drop, bleed.
- `hook_bank.md` and `content_map.md`: how the watchlist accounts' outliers open, and what worked for them
  that the channel hasn't made. The shape of a hook is used, never anyone's words or footage.
  `reels\hook_shapes.md` is the standing list of shapes that fit clips.

### Organic posts

- **Voice**: your own cloned or recorded voice on organic posts only (`voice.py`). Two engines: Chatterbox
  (default, `setup_voice.ps1`) or VoiceStudio (`--engine voicestudio`; a separate app you install, reached only
  on 127.0.0.1; check the licence of the voice model you pick). The voice sample stays in `likeness\` and is
  never uploaded. Cloned-voice posts carry the platforms' AI label.
- **AI-generated video** (`aigen\`): the open-higgsfield-skills pack (MIT, by Kyle Durepos) drives open models
  on a ComfyUI server, in practice Google Colab. It is included as a git submodule in
  `vendor\open-higgsfield-skills` and installed by `setup\setup_aigen.ps1`. Organic posts only, AI label
  always, no real people or brand characters. See `aigen\README.md`.

### Rules the tool enforces

`CLAUDE.md` is the full list. The main ones: the brief beats every default; footage only from the campaign's
official folder; captions state only facts from the brief; no violent scenes or wording; your voice and AI video
never on campaign posts; no bots, boosting or auto-posters that need a password; never read or print `.env`;
nothing public happens without your yes.

### Scripts in `reels\`

| Area | Scripts |
|---|---|
| Analysis | `analyze.py`, `transcribe.py`, `sound_events.py`, `judge.py`, `subs.py`, `gore_check.py`, `find_moments.py`, `twitch_moments.py`, `chat_peaks.py`, `chat_replay.py`, `audio_peaks.py`, `range_sheet.py`, `window_sheets.py` |
| Footage | `fetch_windows.py`, `hls_window.py`, `av_offset.py`, `audio_offset.py`, `lipsync_check.py` |
| Editing | `edit_viral.py`, `speech_edit.py`, `speaker.py`, `encode.py`, `make_photo_frame.py`, `make_covers.py`, `render.py` (older TV-frame style) |
| Quality and plan | `predict.py`, `finish.py`, `check_plan.py`, `post_api.py`, `templates\plan_pdf_template.py`, `local_clip_server.py` |
| Campaigns | `rank_campaigns.py`, `campaign_status.py`, `campaign.py` |
| Learning | `learn.py`, `scout.py`, `retention.py`, `hook_shapes.md` |
| Voice | `voice.py`, `voice_worker.py`, `voice_vs.py` |

Each script's docstring has its usage. Python is run as `.venv\Scripts\python.exe -P <script>` from the project
folder. Campaign folders are described in `campaigns\README.md`.

### What is not in this repository

`.env`, `channels.json`, `likeness\`, `own\`, `learn\`, `discover\`, every campaign folder except the template,
and all media. They hold keys, your accounts, your voice, your footage and your results.

### Third-party work

- `ig-*` and `yt-*` skills: Jake Schincariol, MIT (`setup\THIRD_PARTY.md`).
- `vendor\open-higgsfield-skills`: Kyle Durepos, MIT; the models it drives have their own licences.
- VoiceStudio (AGPL-3.0) is called as a separate program; none of its code is here.
- `last30days` (Matt Van Horn, MIT) is a plugin you install yourself; the `niche-research` skill calls it.
- Some ideas (transcript-first clip selection, the standalone test) follow OpenMontage's published pipeline
  descriptions; no code was taken from it. The nine parts of the judge score and the laughter / scream
  detection follow ideas in theoperatorlogs/operator-clipper (GPL-3.0); no code was taken from it either.
- The desk-frame rooms are free-licence Unsplash photos.

## Setup (new user)

Windows 10/11 is required: the scripts use PowerShell, Windows fonts (`C:\Windows\Fonts`) and Microsoft Edge to print
the posting-plan PDFs. An NVIDIA GPU is optional. Without one, transcription and encoding run on the CPU, which is slower.

1. **Python 3.13** (3.11 or newer works) from [python.org](https://www.python.org/downloads/windows/). Tick
   "Add python.exe to PATH" in the installer. Check it with `python --version`.
2. **ffmpeg** (it includes `ffprobe`): `winget install Gyan.FFmpeg`. Then open a new terminal and check it with
   `ffmpeg -version`.
3. **Python packages**: in the project folder, run:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
   (`run.ps1` also does this the first time if `.venv` is missing.)
4. **API keys**: copy `.env.example` to `.env` and fill in what you use:
   - `ANTHROPIC_API_KEY`: optional. Claude picks the moments; without it a built-in scorer does.
   - `YOUTUBE_API_KEY`: needed only for the daily trending job. Get it free from the Google Cloud Console
     (YouTube Data API v3).

   `server\daily.py` reads `.env` by itself. For `run.ps1` and the `reels\` scripts, set the same variables in
   PowerShell first (`$env:ANTHROPIC_API_KEY = "..."`) or add them as Windows user environment variables.
   Never commit `.env`. It is already in `.gitignore`.
5. **Your channels**: copy `channels.example.json` to `channels.json`, then replace the example handles with your
   own accounts. Fill in `niche`, `platforms`, `avoid`, `post_times_ist`, `watchlist` and `min_score`. Keep
   `"frame": "setup_main"` for the desk-frame look, or remove `frame` / `frame_variants` to render without a frame.
   `channels.json` stays private (it is in `.gitignore`).
6. **Campaigns**: copy `campaigns\_template\` to `campaigns\<name>\` for each campaign. See `campaigns\README.md`.
7. **Claude Code (optional, but it is how the campaign engine is meant to be run)**: open Claude Code in the
   project folder to use the skills in `.claude\`. The ones that use a browser need Claude in Chrome
   (`claude --chrome`). `CLAUDE.md` holds the rules they follow. `setup\claude\` is the editable copy of the same
   skills and commands; after changing it, load it with
   `Copy-Item -Recurse -Force setup\claude\* .claude\`.
8. **Voice tools (optional)**: these need Python 3.11. Run `powershell -ExecutionPolicy Bypass -File setup_voice.ps1`.
   A second voice engine, VoiceStudio, is supported if you install that app yourself (see "Organic posts" below).
9. **AI video pack (optional, organic posts only)**: `setup\setup_aigen.ps1` (see `aigen\README.md`). If you
   cloned this repo with git, `git submodule update --init` fetches the same pack into `vendor\`.

Folders such as `inbox\`, `own\`, `learn\`, `discover\`, `jobs\` and `clips\` are created as you use the tool. They
are git-ignored because they hold your own footage and results.


# Long-video engine (`server\`)

## Run

```powershell
.\run.ps1
```

Then open http://127.0.0.1:8000/youtube-clip-maker. The `/twitch-clip-maker` and `/kick-clip-maker` routes serve the same page with that platform selected.

Requires Python 3.11+ and `ffmpeg`/`ffprobe` on PATH. `run.ps1` creates `.venv` and installs `requirements.txt` the first time it runs.

| Env var | Effect |
|---|---|
| `ANTHROPIC_API_KEY` | Claude (`claude-opus-5-5`) picks the moments from the transcript. Without a key, a built-in heuristic scorer picks them. |
| `CLIPPER_MODEL` | Overrides the Claude model. |
| `CLIPPER_WHISPER_MODEL` | Sets the faster-whisper size: `tiny`, `base` (default), `small`, `medium`, or `large-v3`. |

## Pipeline (`server/pipeline.py`)

1. **Download** with yt-dlp, up to 1080p. Videos longer than 3 hours are rejected, matching the original site.
2. **Transcribe** with faster-whisper, including word timestamps and language auto-detection. It runs on an NVIDIA GPU through the `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` wheels, trying float16, then int8_float16, then int8. Without a usable GPU it falls back to CPU int8. Set `CLIPPER_DEVICE=cpu` to force the CPU. On a GTX 1650, `base` runs about 12× realtime on the GPU versus 3.5× on the CPU, and `small` runs about 5× on the GPU.
3. **Pick moments** that are 20–60 s long and don't overlap. Claude does this with structured JSON output when a key is set; otherwise the heuristic scorer does. Clip edges are snapped to word boundaries.
4. **Face-track**: one ffmpeg pass decodes only the clip's window at 2 fps and 960 px wide. OpenCV takes the largest face as the speaker. The track is median-smoothed with a dead-zone and becomes a panning `crop` expression.
5. **Render** to a 9:16 crop scaled to 1080×1920, with ASS captions burned in, three words at a time and the current word highlighted. Encoding uses the NVIDIA GPU (`h264_nvenc`) when available and otherwise `libx264`; set `CLIPPER_ENCODER=cpu` to force x264. Downloads prefer H.264 over AV1/VP9 because those decode several times slower. One 50 s clip takes about 25 s on a GTX 1650, down from about 6 min.

Jobs run one at a time in a background thread. Output goes to `jobs/<id>/`, which holds `clip_NN.mp4`, `clip_NN.jpg`, `transcript.json`, and `job.json`. Finished jobs reload when the server restarts.

## Daily trending clips (08:00 IST)

`server/daily.py` takes the top 20 videos from YouTube's US "most popular" chart. It drops live videos, anything under 90 s or over 3 h, and videos with no speech. It finds up to 5 moments per video, then renders the 50 best overall. Every video gets its single best clip first, and the remaining slots go to the highest scores.

```
clips/2026-10-29/
  01_mrbeast_i-survived-50-hours.mp4   (+ .jpg thumbnail)
  ...
  manifest.csv    rank, file, score, clip_title, source_title, channel, source_url (timestamped), transcript, uploaded
  manifest.json
  run.log
```

Setup:
1. Put a YouTube Data API v3 key in `.env` as `YOUTUBE_API_KEY=...`. The key is free from Google Cloud Console.
2. Run `powershell -ExecutionPolicy Bypass -File register-task.ps1` once. It registers the "Clipper Daily Clips" task, which starts late if the PC was off or asleep at 8:00.
3. Run it manually with `.\daily.ps1`. Add `--force` to redo today, `--clips 10 --videos 3` for a quick test, or `--date 2026-10-29` to name the folder.

From Claude Code in this folder, `/daily-clips status` or `/daily-clips run`.

## API

- `POST /api/jobs` with `{"url": "...", "max_clips": 6, "captions": true, "highlight": "#FFE600"}` returns `{"id": ...}`
- `GET /api/jobs/{id}` returns the status, stage, progress, and clips
- `GET /api/jobs` returns recent jobs
- `GET /media/{id}/clip_01.mp4[?download=true]`
- `GET /docs` shows the OpenAPI UI

## How it was reverse-engineered

The live page was loaded in headless Chrome over CDP and captured with REA (`capture_web_screenshot`) and a passive DOM/computed-style dump. That capture gave the copy, layout, and design tokens: `--vg-blue #1677f2`, `--vg-surface #f8f9fc`, Inter with Montserrat 900 for headings, and the cycling headline (clips → Reels → Shorts → TikToks). On the live site, "Get clips" only redirects to `/auth/sign-up` and the clipping happens server-side behind the paywall. This project implements that missing backend locally.

The brand name, logo, and sample videos are not copied. "Clipper", its mascot, and the CSS phone mockups are original placeholders.
