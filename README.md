# internship-watcher

Checks about 100 company job boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Oracle HCM,
Eightfold, Amazon, Google, Atlassian) plus two GitHub feeds (Sarthzk, and akshat0011/engineering-internship-india) for tech intern roles in India.
When a new one appears it opens an issue labelled `new-opening` and assigned to you, so GitHub emails
you (and pushes to the GitHub mobile app if you have it).

- `sources.json`: the companies watched. Add a company by adding its board slug.
- `state/seen.json`: postings already reported. `state/open_now.json`: every India intern role open at the last check.
- `state/health.json`: which boards answered, and when each was last checked.
- `state/workday.json`: where the Workday rotation stopped, and each Workday board's cached India filter.
- Run it now: Actions tab -> "Watch for new intern openings" -> Run workflow. Untick "Open an issue" for a test run.

Workday answers only a few requests per run from GitHub's servers before refusing (HTTP 429), so Workday
boards are checked a few at a time in rotation: each run spends about 20 seconds on them and the next run
carries on where it stopped. Boards not reached keep their last results in `open_now.json`.
