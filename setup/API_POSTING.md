# Posting through the official APIs (one-time setup)

`reels\post_api.py` posts approved clips to Instagram and YouTube without a browser and without the 10 MB limit.
You create the keys yourself and put them in `C:\Clipper\.env`; nobody else sees them, and the agent never reads
or prints that file. Meta's and Google's screens change often: if a step doesn't match what you see, look for the
same names (permissions, "Desktop app", "Publish app").

When both parts are done, run `reels\post_api.py check`. It says for each channel whether it is ready.

## Instagram (per Instagram account)

You need: the account set to **professional** (Creator or Business), and **linked to a Facebook Page** you manage.

1. Go to https://developers.facebook.com/, sign in, and create an app (My Apps > Create app). Pick the use case
   for managing content on Instagram. The app stays in development mode: it only ever posts to your own account.
2. In the app, choose the Instagram API setup **with Facebook login** and add these permissions:
   `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`
   (and `instagram_manage_insights` if you want results read through the API later).
3. Open Tools > Graph API Explorer, select your app, add the same permissions, press **Generate Access Token**,
   and pick your Page and your Instagram account when asked.
4. Open Tools > Access Token Debugger, paste the token, press **Extend Access Token**. The extended token lasts
   about 60 days.
5. In `C:\Clipper\.env` add one line (channel id in capitals, other characters as `_`):
   `IG_TOKEN__MY_CHANNEL=<the extended token>`
6. `reels\post_api.py check my.channel` should print OK, the posts used in the last 24 hours, and how many
   days the token has left. It warns when fewer than 7 days are left: repeat steps 3-5 then.

If `check` says the token sees no Facebook Page, and your Page belongs to a business portfolio, add the
`business_management` permission to the app and to the token and generate it again (Pages owned by a portfolio
are hidden from a token without it), ticking the Page and the Instagram account in the Facebook window. Or add
`IG_USER_ID__MY_CHANNEL=<the Instagram account ID from Business Suite > Settings > Instagram accounts>` to `.env`.

If `check` says the token doesn't reach your account, the token was made without picking the Page and the
Instagram account, or the account isn't linked to the Page. A token from "Instagram login" (no Page) is a
different kind and is not supported by this script, because uploading a video file straight from the PC needs
the Facebook-login kind.

## YouTube (one Google project for all channels)

1. https://console.cloud.google.com/ > create a project > APIs & Services > Library > enable
   **YouTube Data API v3**.
2. OAuth consent screen (Google Auth Platform): user type **External**, app name and your email, and add your own
   Google account under Audience > Test users.
3. Press **Publish app** so the status is "In production". Otherwise Google ends the sign-in every 7 days. For an
   app only you use, Google's verification isn't needed; you just see an "unverified app" screen when signing in
   (Advanced > continue).
4. Clients (Credentials) > create a client > type **Desktop app**. Copy its client ID and client secret into
   `C:\Clipper\.env`:
   `YT_CLIENT_ID=...`
   `YT_CLIENT_SECRET=...`
5. `reels\post_api.py yt-auth my.channel` opens Google in your browser. Sign in, pick the channel, allow. The
   script saves the sign-in in `.env` by itself (`YT_REFRESH_TOKEN__MY_CHANNEL`) without showing it.
6. `reels\post_api.py check my.channel` should print OK.

Upload one clip first and look at it in YouTube Studio. If it stays private after its scheduled time with a note
about API uploads, the Google project needs YouTube's API audit before API uploads can go public; until then keep
scheduling in YouTube Studio.

## The timer (Instagram only)

YouTube holds a scheduled upload itself. Instagram's API publishes at the moment it is called, so something must
run `post_api.py run` around the post times. On this PC: run `setup\register_poster.ps1` once. It adds a Windows
task that runs every 10 minutes while the PC is on. A post whose time passed more than 45 minutes ago is
reported as missed and never posted late.

## What the API route can't do

- Set a custom cover image on a reel from a file (the cover must be a public web link), add Instagram's own
  music, or pin a comment. Do those in the app if the plan asks for them.
- Post without your yes: `post_api.py approve <campaign>` is run only after you approve the listed posts, and
  any later change to a caption, file or time cancels that approval.
