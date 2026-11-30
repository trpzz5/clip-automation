# ClipAutomation

Name a game → it finds YouTube videos of that game that you're **allowed** to clip → makes 30–90 s vertical
clips with subtitles and a caption describing the game → checks every campaign rule → posts them as
Instagram Reels → tracks views against each campaign's payout threshold.

## What it will clip (everything else is skipped)
1. **Campaign sources**: videos from the channels/links in a campaign you joined (Whop Content Rewards,
   Vyro, ClipFarm, etc.). That campaign's rules apply, and these are the clips that earn money.
2. **Creative Commons videos**: YouTube marks them "reuse allowed". The caption credits the uploader.
   These can be posted, but no campaign pays for them.

## One-time setup
1. `python run.py login` opens the automation browser. Log in to Instagram there, then press Enter.
   (This is a separate browser profile in `browser_profile/`. Your normal Chrome can't be driven while you use it.)
2. In `config.yaml`, set `instagram_username`.
3. For each campaign you joined, copy `campaigns/_example.yaml` to `campaigns/<name>.yaml`. Paste the
   creator's requirements into `rules_text`, list the approved `sources`, set `games`, and set `active: true`.
   Run `python run.py rules` to check what was read (length, hashtags, @mentions, platforms, payout view threshold).
4. Optional: set `ANTHROPIC_API_KEY` so Claude reads the rules, picks the best moments, and writes the captions.
5. Optional: add your own per-game caption text in `games.yaml`.

## Daily use
python run.py game "Valorant"      # make 3 clips of Valorant (or: python run.py game "Valorant" 5)
python run.py run                  # process every active campaign
python run.py views                # refresh Instagram view counts and show which reels met the payout threshold
python run.py report               # everything + submissions.csv (reel links to submit on the campaign sites)

Clips land in `output/<campaign>/<video>/clip.mp4` with `caption.txt`.
`mode: dry_run` (the default) makes clips but never posts. Check a few clips, then set `mode: auto`.

## Fully automatic
`powershell -ExecutionPolicy Bypass -File schedule_task.ps1` runs `run.py run` every 2 hours.
Posting is limited by `max_posts_per_day` and `min_minutes_between_posts` to protect the account.

## Things you still do yourself
- Join campaigns and accept their terms on each platform.
- Submit reel links on the campaign site when the platform asks for it (see submissions.csv / `views`).
- Log in to Instagram again if the session expires. On a post failure, a screenshot is saved in `logs/`.
