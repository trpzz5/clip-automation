# ClipAutomation

**Scheduled publishing requires per-reel clearance.** GitHub Actions handles campaign discovery and daily reports while the PC is off. Campaign approval permits enrollment. Every paid reel needs separate private evidence and a current campaign check. See [Submission checks](SUBMISSION.md).

[Continue ClipAutomation verification](https://github.com/trpzz5/clip-automation/actions/workflows/verify.yml) runs on GitHub at minutes 17 and 47 of each hour UTC. It checks the linked Instagram account, access to country data, saved records and campaign polling. It allows 90 minutes after the configured poll interval for the hourly publisher to refresh its cache. Missing demographics produce a warning and never authorize a reel. Mobile monetisation notices and desktop browser sessions require separate review. Set VERIFICATION_PAUSED to true to pause these checks independently of publishing.

The bot can prepare drafts for supported briefs. New paid renders start with an advertising disclosure, and captions begin with #Ad. Existing media is not retroactively updated. Queued media stays on a draft release. Repository metadata may still be public.

## What you do (from your phone)
| You get | What it means | What to do |
|---|---|---|
| Issue **"New campaign: …"** (label `campaign`) | A new gaming/streamer campaign that pays for Instagram | Reply **`approve`** to authorize enrollment, or **`skip`** |
| Issue **"⚠️ Clip system needs attention"** (label `alert`) | A run failed (usually an expired login) | Inspect the failed workflow privately |
| A comment on **"📊 Daily clip report"** (label `report`) | Every morning: reels posted, views, which campaigns are live/paused, clips in stock | Nothing, unless it shows ⚠️ |

Turn on GitHub notifications: GitHub app → Profile → Settings → Notifications, and **Watch → All Activity** on this repo.

## Campaigns (`campaigns/*.yaml`)
One file per joined campaign: sources (approved streams), rules, caption parts, hooks, deadline.
Set `active: false` to pause one. Campaigns approved from an issue are added here automatically.

## Settings (`config.yaml`)
`max_posts_per_day`, `min_minutes_between_posts`, and under `cloud:` → `max_new_clips_per_run`, `ready_stock`, `stock_days`.

## Accounts and secrets (GitHub → Settings → Secrets)
- `IG_TOKEN`: Instagram API token from Meta app **clip-bot**.
- `CR_STATE`: saved Content Rewards login (refreshed by each run). If it expires, sign in again on the PC
  (`python run.py login-rewards`) and re-save it (`.\set_cloud_secrets.ps1 rewards`).
- `STATE_KEY`: encryption key for saved progress.
- `YT_COOKIES` (optional): YouTube cookies.txt so YouTube-only campaigns work in the cloud (see Campaigns).

## Manual controls (GitHub → Actions → clip-pipeline → Run workflow)
- **mode = auto**: a normal run. **dry_run**: make clips only. **check**: test logins and view tracking.
  **find**: look for new campaigns now.
- **forms** checks forms without submitting. **post_now** requests a specific campaign and cannot bypass the pause or review checks.
