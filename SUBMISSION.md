# Submission checks

The scheduler runs hourly. Setting publishing_paused to true blocks scheduled and manual publishing. Only exact owner approvals on campaign issues can join a campaign. A single specified VOD with a completely understood brief, including the submission window, can be verified automatically. The bot checks the live brief again before publishing. Other clips need evidence and remain held. No legacy clip is automatically cleared.

The daily update mentions the repository owner after 09:00 India time. The digest mode can also run discovery and reporting without posting.
 The forms workflow mode checks the live submission dialog without filling, accepting or submitting anything. It does not update production state. Read the result for each campaign individually.

## Review before release

Check the latest campaign brief against the actual video and its thumbnail, caption, creator, source URL, event date and permitted timestamps. Verify the linked account, audience geography and any account visibility requirements. Hold any unverified clip. Campaign approval alone cannot certify these facts.

* [Lacy](https://reachclipping.whop.site/brief/Vv9Z2oFFG0FCtPJY8ovUhXtY) requires Lacy as the main focus, a name credit and #Lacy. Verify public likes and account, audience, tone, logos and thumbnail. The bonus notice was acknowledged separately. New notices require a new review.
* [Sydeon, QuarterJade and Masayoshi](https://reachclipping.whop.site/brief/h1VGiW6kjHcarS5gnkNbXxsJ) requires the specified Fortnite event footage beginning December 21 at 7 PM EST. Verify the exact VOD and creator before applying the YAML time bounds. The channel alone does not establish eligibility. Verify the creator mention, both tags, English text, no logos, original footage and appropriate tone.
* Both require at least 50% audience from the USA, Canada, Australia, UK and New Zealand combined, and submission within 30 minutes. Never reuse expired posts as test data.

With STATE_DIR pointing to a private working copy of the state branch and a downloaded release asset, run
`python run.py review "exact campaign name" CLIP_ID VIDEO_PATH`. This prints an unapproved entry for reviewed_clips in config.yaml. After checking every condition, set creator, minutes (at most 30), expires (Unix seconds before eligibility ends) and criteria_verified. The fingerprint binds the account, campaign, source, times, caption and video bytes. Do not include private evidence in this public repository.

## Verification

Run `python -m unittest -v test_submission` with Chrome installed. The tests intercept browser requests. Never clear a campaign until its requirements are met. For audience-gated campaigns, verified_audience needs account, expires (Unix seconds), and eligible_percent from verified country evidence. Do not infer geography from time of day. Verify the exact permalink in My submissions before enabling routine posting. If an attempt is uncertain, reconcile the Instagram publication and Content Rewards record manually. Never retry a click blindly. A confirmed submission does not imply payout approval.
