# ClipAutomation

> **Publishing safeguards.** The cloud automatically handles owner-approved campaigns with fully checkable rules. Unverified clips stay held. See [Submission checks](SUBMISSION.md).

Clips approved streams for paid clipping campaigns, posts them as Instagram Reels on **@noirplayxd**, and
submits each reel to its campaign on **Content Rewards**. It runs **in the cloud (GitHub Actions)**, so your PC
can be off.

## What happens every hour (on GitHub)
1. **Post** the next ready clip, up to **10 a day** (resets at midnight India time), at least 70 minutes apart,
   only between **9 PM and 9 AM India time** (10:30 AM–10:30 PM New York, when the US audience the campaigns pay
   for is awake), rotating through the campaigns. Clips from ended campaigns are dropped, never posted.
   Every 3 hours it reads each campaign's Content Rewards page: a campaign that is **paused / out of budget** gets
   no posts and no new clips until it is live again (posting there would earn nothing).
2. **Submit** it to its campaign on Content Rewards straight away (some campaigns require it within 30 minutes).
3. **Make new clips** until each campaign has enough for its remaining slots: its deadline, or 10 days ahead.
   Moments are picked from each stream's **loudest spikes** (reactions, fights, hype), with the big moment about 1 s in.
   **Reel style:** peak first, with a single portrait crop for campaigns prohibiting split-screen; the **streamer's facecam large on top** with the game below
   (or, with no facecam, the gameplay zoomed to fill the middle of the screen); big **word-by-word captions with the
   spoken word in yellow**; an on-screen hook; audio levelled to Instagram's loudness; everything kept clear of
   Instagram's buttons and caption area. The cover image is the peak moment with the hook on it.
   **Caption:** a hook line, a short clean title, the creator credit / required mentions, a call-to-action, and at
   most **5 hashtags** (Instagram's limit) — required ones first, then topic tags; no catch-all tags like #viral.
4. **Save progress** to the `state` branch, then start the next run about an hour later (a backup for GitHub's timer).
5. **Once a day** (~9 AM India time): post the **daily report** and look for **new campaigns** on Content Rewards;
   4× a day: update view counts.

## What you do (from your phone)
| You get | What it means | What to do |
|---|---|---|
| Issue **"New campaign: …"** (label `campaign`) | A new gaming/streamer campaign that pays for Instagram | Reply **`approve`** to auto-join it and start clipping, or **`skip`** |
| Issue **"⚠️ Clip system needs attention"** (label `alert`) | A run failed (usually an expired login) | Ask Claude to fix it; the issue closes by itself once runs work again |
| A comment on **"📊 Daily clip report"** (label `report`) | Every morning: reels posted, views, which campaigns are live/paused, clips in stock | Nothing, unless it shows ⚠️ |

Turn on GitHub notifications: GitHub app → Profile → Settings → Notifications, and **Watch → All Activity** on this repo.

## Campaigns (`campaigns/*.yaml`)
One file per joined campaign: sources (approved streams), rules, caption parts, hooks, deadline.
Set `active: false` to pause one. Campaigns approved from an issue are added here automatically.

**YouTube-only campaigns (`youtube_only: true`, e.g. Freecash):** YouTube refuses GitHub's servers ("Sign in to
confirm you're not a bot") unless the repo has a **`YT_COOKIES`** secret (a YouTube login for the downloader,
best from a spare Google account). Without it the cloud simply skips making clips for these campaigns (they get no
share of the daily posts); add the secret and they're clipped like the others, fully in the cloud.

## How each reel is made (reel review rules, Dec 2026)
From the review of the account's first 24 reels (`style_label: standout-v3`):
1. **Lower half must show action.** Each moment is checked before a reel is made; if the part of the picture that
   becomes the lower half is chat, a menu, a scoreboard, a paused video, a black/loading screen or a still scene, the
   moment is skipped (`motion_check`). It can't yet tell a *scrolling* map apart from gameplay.
2. **Face on top**, or a tight full-screen crop of the action when no facecam is found (no blurred filler). Campaigns
   whose rules require the facecam (SkiiMaskTimmy) get the whole frame instead, so the cam is never cut off.
3. **Well-known creators first.** Clips whose stream title or speech names a well-known creator (IShowSpeed, Kai
   Cenat, …) are posted before the campaign's other clips, and such streams are clipped first. ⚠️ CORE,
   SkiiMaskTimmy and Nogla only pay for their own named creators, so a clip featuring someone else can be rejected
   there. Turn it off for one campaign with `prefer_famous: false` in its yaml.
4. **Peak first.** Each clip starts 1 s before its biggest moment, and that moment is the biggest in the clip; clips
   are only as long as the campaign's minimum (about 31 s).
5. **Captions:** no encyclopedia line about the game or meaningless stream titles; at most one call to action,
   varied, often none ("Rate this 1-10" / "Tag a friend" are never used). Required campaign tags/mentions always stay.

## Settings (`config.yaml`)
`max_posts_per_day`, `min_minutes_between_posts`, and under `cloud:` → `max_new_clips_per_run`, `ready_stock`, `stock_days`.

## Accounts and secrets (GitHub → Settings → Secrets)
- `IG_TOKEN`: Instagram API token from Meta app **clip-bot** (never expires).
- `CR_STATE`: saved Content Rewards login (refreshed by each run). If it expires, sign in again on the PC
  (`python run.py login-rewards`) and re-save it (`.\set_cloud_secrets.ps1 rewards`).
- `STATE_KEY`: encryption key for saved progress.
- `YT_COOKIES` (optional): YouTube cookies.txt so YouTube-only campaigns work in the cloud (see Campaigns).

## Manual controls (GitHub → Actions → clip-pipeline → Run workflow)
- **mode = auto**: a normal run. **dry_run**: make clips only. **check**: test logins and view tracking.
  **find**: look for new campaigns now.
- **post_now = SkiiMaskTimmy** (any campaign name): post that campaign's next clip right away.

## Rules this system follows
Only campaign-approved sources; unverified requirements block posting; no misleading hooks; no posting
after a campaign ends; 10 posts/day max; the PC schedule is **disabled** (never turn it back on while the cloud
runs, or posts double).
