# Content Rewards support monitor

The separate support.yml workflow checks the December 31 exception conversation every 15 minutes on GitHub Actions. Runs may queue or be delayed. The existing cloud clip timer also checks at start and at 15, 30 and 45 minutes for missed support runs. If the latest check is overdue, it requests a message-only run. This backup depends on GitHub Actions and an active clip timer. A precise delivery time is not guaranteed. It needs the same saved Content Rewards login and state key as the posting workflow. Set repository variable CR_SUPPORT_PAUSED to true to stop only this monitor.

A successful run must find the original request in the platform messenger. An empty agency inbox is insufficient. New messages trigger a generic GitHub Issue mentioning the repository owner. The repository is public. Keep correspondence, account evidence and reel lists out of Issues and Actions logs.

Scheduled and manual runs only monitor and alert. Neither submits a reel or sends a support reply. If support grants an exception for any of the 99, check its scope and deadline privately, reconcile existing submissions and review each reel against all applicable rules before taking action. No issue comment or support message clears a clip for posting.
