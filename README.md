# internship-watcher

Checks about 120 company job boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Oracle HCM,
Eightfold, Amazon, Google, Atlassian, Uber) plus the Sarthzk GitHub feed every 30 minutes for
intern roles in India. When a new one appears it opens an issue assigned to you, so GitHub emails
you (and pushes to the GitHub mobile app if you have it).

- `sources.json`: the companies watched. Add a company by adding its board slug.
- `state/seen.json`: postings already reported. `state/open_now.json`: every India intern role open at the last check.
- `state/health.json`: which boards answered on the last run.
- Run it now: Actions tab -> "Watch for new intern openings" -> Run workflow.
