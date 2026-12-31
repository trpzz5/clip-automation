# Content Rewards support monitor

The separate support.yml workflow checks the December 31 exception conversation every 15 minutes on GitHub Actions. Runs may queue. It needs the same saved Content Rewards login and state key as the posting workflow. Set repository variable CR_SUPPORT_PAUSED to true to stop only this monitor.

A successful run must find the original request in the platform messenger. An empty agency inbox is insufficient. Each inbound message generates a generic GitHub Issue mentioning the repository owner. The repository is public. Keep correspondence, account evidence and reel lists out of Issues and Actions logs.

The monitor reconstructs the exact missing set from a read-only copy of state.db. A changed posting record or campaign mapping blocks submissions. A manual run also checks the submission history. Manual runs have the same submission authority as scheduled runs.

Automatic submission is deliberately limited. The latest reply must unambiguously grant the exception, identify all 99 or specific original links, explicitly verify all campaign and audience criteria, authorize submission through the usual forms and provide a future UTC deadline. The parser recognizes a limited set of English phrases and YYYY-MM-DD HH:MM UTC. See permission() and test_support.py. Other wording, requests for manual review and extensions without eligibility evidence require private review. Issue comments never grant approval.

The workflow checks live submission history and records an opaque reservation in the alert issue before each attempt. Do not delete alerts or edit their hidden markers. If interrupted, verify the actual submission status privately before taking any further action. A confirmed submission does not guarantee payout. This workflow never publishes Instagram posts.
