# Posting from the cloud (no PC)

`reels\post_api.py` also runs in a Claude Code cloud session. The clips, plans and channel list live in a private
repository (here called `clipper-work`); the code comes from this one. The keys live in the cloud environment, not in
a file, and are never printed.

## The cloud environment

Open the environment for editing at claude.ai/code.

**Network access**: Full, or a custom list with `github.com`, `googleapis.com`, `accounts.google.com`,
`graph.facebook.com`, `rupload.facebook.com`.

### YouTube: environment variables

Google wants these inside the request, so they can't be network secrets. Any session in this environment can read
them: use the environment for posting only.

```
YT_CLIENT_ID=...
YT_CLIENT_SECRET=...
YT_REFRESH_TOKEN__MY_CHANNEL="1//..."
```

The refresh token is the one `post_api.py yt-auth my.channel` wrote into `.env` on the PC (it starts with `1//`).
It is not the "API key" from Google Cloud.

### Instagram: two network secrets, three plain variables

The token never enters the session: the agent proxy adds it to the requests after they leave.

Network secrets > Add secret, twice, with the same token as the value:

| Allowed websites | Header name | Prefix |
|---|---|---|
| `graph.facebook.com` | `Authorization` | `Bearer` |
| `rupload.facebook.com` | `Authorization` | `OAuth` |

Environment variables (none of these is a secret):

```
IG_TOKEN__MY_CHANNEL=proxy
IG_USER_ID__MY_CHANNEL=<the account's Instagram ID: Business Suite > Settings > Instagram accounts>
IG_TOKEN_EXPIRES__MY_CHANNEL=YYYY-MM-DD
```

`proxy` tells the script to send no token itself. The end date is only a note, so `check` can warn in the last
7 days: make a new token then and replace both secrets.

## Running it

In a session on the private repository, in that environment:

```
git clone https://github.com/<you>/clipper /tmp/clipper
cp channels.json /tmp/clipper/channels.json
cp -r campaigns/<campaign> /tmp/clipper/campaigns/
cd /tmp/clipper
python3 reels/post_api.py check <channel>                     # must say OK
python3 reels/post_api.py approve <campaign> <post id> ...    # only the posts the owner said yes to
python3 reels/post_api.py post <campaign> <post id> <instagram|youtube>
```

Then copy `scheduled.json` and `plan/approved.json` back into the private repository's `main` and push: that record
is what stops a clip being posted twice.

YouTube uploads can all be sent at once: YouTube holds each one until its time. Instagram has no "schedule for
later", so a reel is posted by a task that runs at its time.
