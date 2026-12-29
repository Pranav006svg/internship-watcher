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

- `state/workday_local.json`: Workday results pushed from the home computer.

## Workday

Workday refuses most requests from GitHub's servers (HTTP 429), so `workday_local.py` checks the Workday boards
from a home computer every hour and pushes the results; the next GitHub run merges them and reports new roles.
GitHub still tries boards the home computer hasn't covered in the last 3 hours, passing over any that refuse.
Roles from a board nobody could check for 48 hours stay in `open_now.json` marked `"stale": true` with `last_checked`.

Set it up on Windows (needs Git and Python 3), in PowerShell:

    git clone https://github.com/Pranav006svg/internship-watcher "$HOME\internship-watcher"
    powershell -ExecutionPolicy Bypass -File "$HOME\internship-watcher\setup_laptop.ps1"

- Test without pushing: `python workday_local.py --no-push`
- Log: `workday_local.log`. Remove it: `Unregister-ScheduledTask "Internship watcher - Workday"`
