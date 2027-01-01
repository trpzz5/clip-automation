# Submission checks

Publishing is paused. Both config.yaml publishing_paused and the Actions variable PUBLISHING_PAUSED must explicitly be false to allow cloud publishing. The Windows posting tasks should stay disabled. Approving a campaign does not approve a reel. Even supported single-video campaigns require individual review. Complex briefs remain on hold until their rules can be checked.

The daily update mentions the repository owner after 09:00 India time. The digest mode can also run discovery and reporting without posting.
 The forms workflow mode checks the live submission dialog without filling, accepting or submitting anything. It does not update production state. Read the result for each campaign individually.

## Review before release

Check the latest campaign brief against the actual video and its thumbnail, caption, creator, source URL, event date and permitted timestamps. Verify the linked account, audience geography and any account visibility requirements. Hold any unverified clip. Campaign approval alone cannot certify these facts.

* [Lacy](https://reachclipping.whop.site/brief/Vv9Z2oFFG0FCtPJY8ovUhXtY) requires Lacy as the main focus, a name credit and #Lacy. Verify public likes and account, audience, tone, logos and thumbnail. The bonus notice was acknowledged separately. New notices require a new review.
* [Sydeon, QuarterJade and Masayoshi](https://reachclipping.whop.site/brief/h1VGiW6kjHcarS5gnkNbXxsJ) requires the specified Fortnite event footage beginning December 21 at 7 PM EST. Verify the exact VOD and creator before applying the YAML time bounds. The channel alone does not establish eligibility. Verify the creator mention, both tags, English text, no logos, original footage and appropriate tone.
* Both require at least 50% audience from the USA, Canada, Australia, UK and New Zealand combined, and submission within 30 minutes. Never reuse expired posts as test data.

With STATE_DIR pointing to a private working copy of the state branch and a downloaded release asset, run
`python run.py review "exact campaign name" CLIP_ID VIDEO_PATH`. This prints an unapproved template. Use `python run.py brief-hash "exact campaign name"` with a private authenticated session to capture the reviewed brief. Check every linked document. A changed or incomplete brief blocks release. Verify the exact source, cut, audience, duration, caption and final video. Evidence expires and the fingerprint binds the approved media. Never commit approval data.

Cloud reads the private Actions secret CLIP_REVIEW_JSON with reviewed_clips and verified_audience keys. Include account, observed_at and expires (Unix seconds), metric, countries [AU, CA, GB, NZ, US] in that order, eligible_percent and evidence_reference for the supported audience rule. Never substitute views for followers or estimate audience from posting time. Unsupported conditions need separate review.

Keep records of source, music and third-party rights, original contribution, account eligibility, transcript, oral disclosure when applicable, visual layout and any required draft approval receipt. Verify the opening #Ad and on-screen disclosure in the final edit. Use the native Instagram workflow manually when partnership tools are available or required. Automatic publishing requires evidence of unavailability and a brief that permits this. Missing evidence blocks release. Review fields record human decisions and cannot establish licensing or guarantee platform approval.

## Verification

Run `python -m unittest test_clearance test_campaigns test_submission test_support`. Use forms mode for read-only checks. Never use expired reels to test submission. Reconcile uncertain results against the exact permalink in My submissions before any retry.
