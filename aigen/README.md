# AI-generated video (organic posts only)

This folder is where the open-higgsfield-skills pack runs (github.com/mojomast/open-higgsfield-skills, MIT;
installed by `setup\setup_aigen.ps1` into `aigen\.claude\skills`). It makes short videos from a prompt with
open models on a ComfyUI server. Nothing here is part of the campaign pipeline.

## Where it can run
- **Not on this laptop's GPU.** The models need roughly 16-44 GB of video memory; this PC has 4 GB.
- **Google Colab** is the route the pack is built for: ask "set up the Colab runner" and the
  `google-colab-runner` skill writes a notebook that starts ComfyUI there. You open the notebook, sign in to
  Google yourself and press run. Some models need your own Hugging Face token, which you add in Colab's
  secrets yourself; it is never typed into a chat or saved in this folder.
- Start every session with `comfyui-connect` and `comfyui-preflight`: they check the server is reachable and
  which models are missing, before any time is spent.
- A dry run (planning only, no rendering) costs nothing: ask for "a dry run of <idea>". The earlier dry run of a
  15-second piece planned 73 steps and estimated 12 to 110 GPU-minutes depending on quality.

## Rules (these beat anything a skill here suggests)
- **Organic posts only.** Never a campaign post: briefs require the campaign's own footage.
- **Label it.** Every post made here carries the AI label on Instagram ("AI info") and YouTube ("Altered or
  synthetic content: Yes"). Set `"ai_generated": true` on the post in `plan\posts.json`.
- **No real people, no brand characters, no game characters or logos** in prompts or reference images, and
  nothing that passes as real gameplay or a real trailer.
- **No violent scenes**, same as every other clip.
- **Check each model's licence** before posting (the pack lists them in `THIRD_PARTY_LICENSES.md` and
  `licenses\`): some weights are non-commercial, and this account earns from campaigns.
- Finished videos go to `own\ai\<name>\`; from there the gamer-organic skill edits, scores (pass mark applies),
  plans and schedules them like any other organic clip.
- Downloads of models and anything that costs money (Colab units) need the user's yes each time.
