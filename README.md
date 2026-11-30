# ClipAutomation

Clips approved streams for paid clipping campaigns, posts them as Instagram Reels on **@noirplayxd**, and
submits each reel to its campaign on **Content Rewards**. It runs **in the cloud (GitHub Actions)**, so your PC
can be off.

## What happens every hour (on GitHub)
1. **Post** the next ready clip, up to **10 a day** (resets at midnight India time), at least 50 minutes apart,
   rotating through the campaigns. Clips from ended campaigns are dropped, never posted.
2. **Submit** it to its campaign on Content Rewards straight away (some campaigns require it within 30 minutes).
3. **Make new clips** until each campaign has enough for its remaining slots: its deadline, or 10 days ahead.
   Moments are picked from each stream's **loudest spikes** (reactions, fights, hype), with the big moment about 12 s in.
   Each clip gets an on-screen hook, a caption hook, a call-to-action, and the campaign's required hashtags and mentions.
4. **Save progress** to the `state` branch, then start the next run about an hour later (a backup for GitHub's timer).
5. **Once a day** (~9 AM India time): look for **new campaigns** on Content Rewards, and 4× a day: update view counts.

## What you do (from your phone)
| You get | What it means | What to do |
|---|---|---|
| Issue **"New campaign: …"** (label `campaign`) | A new gaming/streamer campaign that pays for Instagram | Reply **`approve`** to auto-join it and start clipping, or **`skip`** |
| Issue **"⚠️ Clip system needs attention"** (label `alert`) | A run failed (usually an expired login) | Ask Claude to fix it; the issue closes by itself once runs work again |

Turn on GitHub notifications: GitHub app → Profile → Settings → Notifications, and **Watch → All Activity** on this repo.

## Campaigns (`campaigns/*.yaml`)
One file per joined campaign: sources (approved streams), rules, caption parts, hooks, deadline.
Set `active: false` to pause one. Campaigns approved from an issue are added here automatically.

## Settings (`config.yaml`)
`max_posts_per_day`, `min_minutes_between_posts`, and under `cloud:` → `max_new_clips_per_run`, `ready_stock`, `stock_days`.

## Accounts and secrets (GitHub → Settings → Secrets)
- `IG_TOKEN`: Instagram API token from Meta app **clip-bot** (never expires).
- `CR_STATE`: saved Content Rewards login (refreshed by each run). If it expires, sign in again on the PC
  (`python run.py login-rewards`) and re-save it (`.\set_cloud_secrets.ps1 rewards`).
- `STATE_KEY`: encryption key for saved progress.

## Manual controls (GitHub → Actions → clip-pipeline → Run workflow)
- **mode = auto**: a normal run. **dry_run**: make clips only. **check**: test logins and view tracking.
  **find**: look for new campaigns now.
- **post_now = SkiiMaskTimmy** (any campaign name): post that campaign's next clip right away.

## Rules this system follows
Only campaign-approved sources; every campaign rule is checked before posting; no misleading hooks; no posting
after a campaign ends; 10 posts/day max; the PC schedule is **disabled** (never turn it back on while the cloud
runs, or posts double).
