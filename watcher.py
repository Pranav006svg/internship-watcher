"""Internship watcher: checks company job boards for India intern roles and reports new ones.

Run by GitHub Actions on a schedule (see .github/workflows/watch.yml). Writes:
  state/seen.json    - every intern posting already reported (key -> first seen time)
  state/health.json  - which sources worked on the last run, and when each last worked
  new_postings.md    - the issue body when something new was found (absent otherwise)
Standard library only, so the workflow needs no installs.
"""
import json, os, random, re, sys, threading, time, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
IST = timezone(timedelta(hours=5, minutes=30))
HERE = os.path.dirname(os.path.abspath(__file__))

# "intern" must not be followed by a letter: matches "Intern", "Interns", "Internship", "Intern_2027", not "Internal"/"International"
INTERN = re.compile(r"(?<![a-z])intern(?:s|ships?)?(?![a-z])|summer analyst|\bco-?op\b|industrial trainee|student researcher", re.I)
# "india" must not be followed by "n" (Indiana, Indianapolis). Country codes are mapped to "India" in the fetchers instead of matching "IN".
INDIA = re.compile(r"\bindia(?!n)|bengal|bangal|chennai|hyderabad|\bpune\b|gurg|gurugram|noida|delhi|mumbai|kolkata|ahmedabad|kochi|coimbatore|thiruvananthapuram|trivandrum|mysore|mysuru|jaipur|chandigarh|indore|vadodara|madurai|visakhapatnam|karnataka|telangana|maharashtra|tamil nadu", re.I)
# Non-tech roles, matched on the title: sales/BD, marketing, HR, legal, finance, design, operations, etc.
NONTECH = re.compile(
    r"\bsales\b|\bbd\b|business development|business growth|marketing|\bbrand|public relations|\bpr\b|corporate communications|"
    r"communications intern|internal communications|content writ|copywrit|social media|journalis|\bevents?\b|producer|"
    r"\bhr\b|human resources|\bpeople\b|recruit|talent acquisition|payroll|"
    r"legal|counsel|paralegal|patent|compliance|"
    r"accounting|accountant|\bfinance\b|financial|\btax\b|audit|treasury|investment banking|\bib\b|actuar|chartered|\bca\b|\bmba\b|"
    r"graphic|product design|visual design|industrial design|ux design|ui design|ui/ux|designer|"
    r"customer support|customer service|customer success|procurement|supply chain|logistics|warehouse|retail|"
    r"operations intern|\bops\b|strategy|\brisk\b|facilities|\bhse\b|\behs\b|health (?:and|&) safety|"
    r"mechanical|civil|chemical", re.I)
PHD = re.compile(r"ph\.?\s?d|doctoral|\bms\b only|masters? only|\bm\.?tech\b|post.?grad", re.I)

# Workday refuses most requests from GitHub's servers with HTTP 429 (rate limited). So:
#  - workday_local.py, run on a home computer, checks every Workday board and pushes state/workday_local.json;
#  - this script uses those results, and itself tries only boards that file has not covered recently, one at a time
#    in a rotating order. A board that is refused is passed over, so it cannot hold up the ones behind it.
# A board nobody could check keeps its last roles; they are marked "stale" after WORKDAY_STALE_HOURS.
WORKDAY_GAP = float(os.environ.get("WORKDAY_GAP", "0.5"))          # pause between Workday requests
WORKDAY_SECONDS = float(os.environ.get("WORKDAY_SECONDS", "22"))   # time spent on Workday per run
WORKDAY_REFUSALS = int(os.environ.get("WORKDAY_REFUSALS", "3"))    # refusals in a row before giving up for this run
WORKDAY_LOCAL_HOURS = 3                                            # home results younger than this need no check from here
WORKDAY_STALE_HOURS = 48
WORKDAY_STATE = {"stopped": None, "deadline": 0.0, "refused": 0}
WORKDAY_FACETS = {}                                                # company -> {"facets": {...}, "checked": date}


class WorkdayStopped(Exception):
    pass


def fetch(url, data=None, headers=None, timeout=25, tries=2):
    h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
    if headers: h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body else "GET")
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503) or attempt == tries - 1: raise
            ra = (e.headers.get("Retry-After") or "").strip()
            time.sleep(min(float(ra), 6) if ra.isdigit() else 2 + random.random() * 2)


def jfetch(url, data=None, headers=None, tries=2):
    return json.loads(fetch(url, data, headers, tries=tries))


def P(company, title, location, url, posted="", source="", jid=""):
    return {"company": company, "title": (title or "").strip(), "location": (location or "").strip(),
            "url": url, "posted": str(posted or "")[:10], "source": source, "id": str(jid or url)}


# ---------- one function per job-board system; each returns a list of postings ----------
def greenhouse(company, slug):
    d = jfetch(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    return [P(company, j["title"], (j.get("location") or {}).get("name", ""), j["absolute_url"], j.get("updated_at", ""), "Greenhouse", j["id"]) for j in d.get("jobs", [])]


def lever(company, slug):
    d = jfetch(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    out = []
    for j in d:
        c = j.get("categories") or {}
        country = "India" if (j.get("country") or "").upper() in ("IN", "IND") else (j.get("country") or "")
        loc = ", ".join(filter(None, [c.get("location", "")] + (c.get("allLocations") or []) + [country]))
        out.append(P(company, j["text"], loc, j["hostedUrl"], datetime.fromtimestamp(j.get("createdAt", 0) / 1000, IST).date(), "Lever", j["id"]))
    return out


def ashby(company, slug):
    d = jfetch(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    out = []
    for j in d.get("jobs", []):
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        country = addr.get("addressCountry", "")
        if country.upper() in ("IN", "IND"): country = "India"
        loc = ", ".join(filter(None, [j.get("location", ""), country] + [s.get("location", "") for s in j.get("secondaryLocations") or []]))
        out.append(P(company, j["title"], loc, j.get("jobUrl", ""), j.get("publishedAt", ""), "Ashby", j.get("id")))
    return out


def smartrecruiters(company, slug):
    # country=in already limits this to India postings; page through all of them
    out = []
    for offset in range(0, 1000, 100):
        d = jfetch(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country=in&limit=100&offset={offset}")
        for j in d.get("content", []):
            l = j.get("location") or {}
            loc = ", ".join(filter(None, [l.get("city", ""), "India" if (l.get("country") or "").lower() == "in" else l.get("country", "")]))
            out.append(P(company, j["name"], loc, f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", j.get("releasedDate", ""), "SmartRecruiters", j["id"]))
        if offset + 100 >= (d.get("totalFound") or 0): break
    return out


def workday_call(url, payload):
    """One Workday request at a time (only run_workday calls this); stop after several refusals in a row or when time is up."""
    if WORKDAY_STATE["stopped"]:
        raise WorkdayStopped(WORKDAY_STATE["stopped"])
    if time.time() > WORKDAY_STATE["deadline"]:
        WORKDAY_STATE["stopped"] = "Workday time for this run used up"
        raise WorkdayStopped(WORKDAY_STATE["stopped"])
    try:
        d = jfetch(url, payload, tries=1)
        WORKDAY_STATE["refused"] = 0
        return d
    except urllib.error.HTTPError as e:
        if e.code == 429:
            WORKDAY_STATE["refused"] += 1
            if WORKDAY_STATE["refused"] >= WORKDAY_REFUSALS:
                WORKDAY_STATE["stopped"] = f"Workday refused {WORKDAY_REFUSALS} requests in a row (HTTP 429)"
        raise
    finally:
        time.sleep(WORKDAY_GAP)


def run_workday(boards, cursor, skip=(), seconds=None):
    """Check Workday boards in order starting at `cursor`, leaving out those in `skip`.
    Returns (results for boards tried, cursor for the next run). The cursor always moves past a refused board."""
    names = list(boards)
    if not names: return [], 0
    start = cursor % len(names)
    WORKDAY_STATE.update(stopped=None, refused=0, deadline=time.time() + (WORKDAY_SECONDS if seconds is None else seconds))
    results = []
    for i, c in enumerate(names[start:] + names[:start]):
        if c in skip: continue
        if WORKDAY_STATE["stopped"]:
            return results, (start + i) % len(names)
        r = run_one((f"workday:{c}", workday, (c, *boards[c])))
        if r[2] is not None and r[2].startswith("WorkdayStopped"):
            return results, (start + i) % len(names)      # time ran out part-way: start with this board next run
        results.append(r)
    return results, start


def parse_ist(s):
    try: return datetime.strptime(s, "%Y-%m-%d %H:%M IST").replace(tzinfo=IST)
    except (TypeError, ValueError): return None


def hours_since(s, now):
    t = parse_ist(s)
    return (now - t).total_seconds() / 3600 if t else float("inf")


def workday(company, host, tenant, site):
    """Search "intern" narrowed to the board's own India location facet, so big boards don't bury India roles.
    The facet id is looked up once and cached in state/workday.json, so most boards need one request."""
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    today = datetime.now(IST).strftime("%Y-%m-%d")

    def page(offset, facets):
        return workday_call(url, {"appliedFacets": facets, "limit": 20, "offset": offset, "searchText": "intern"})

    cached = WORKDAY_FACETS.get(company) or {}
    # a filter found on another site is ignored by Workday, which then returns jobs worldwide: only reuse it for the same site
    fresh = cached.get("site") == f"{host}/{site}" and cached.get("checked", "") >= (datetime.now(IST) - timedelta(days=14)).strftime("%Y-%m-%d")
    india, first = (cached.get("facets") or {}) if fresh else {}, None
    if not india:
        first = page(0, {})
        india = workday_india_facets(first.get("facets") or [])
        WORKDAY_FACETS[company] = {"facets": india, "checked": today, "site": f"{host}/{site}"}
    out, seen = [], set()

    def add(posts, in_india):
        for j in posts:
            path = j.get("externalPath", "")
            if path in seen: continue
            seen.add(path)
            loc = j.get("locationsText", "")
            if in_india and not INDIA.search(loc):
                loc += " (India)"          # e.g. "3 Locations": the India facet says one of them is in India
            out.append(P(company, j.get("title", ""), loc, f"https://{host}/en-US/{site}{path}", j.get("postedOn", ""), "Workday", path))

    if not india:                           # no India location on this board right now
        add(first.get("jobPostings", []), False)
        return out
    offset, total = 0, None
    while offset < 40:                      # results are ranked by relevance, so real "Intern" titles come first
        try:
            d = page(offset, india)
        except urllib.error.HTTPError as e:
            if e.code in (400, 422) and first is None:   # cached facet id no longer valid: look it up again next run
                WORKDAY_FACETS.pop(company, None)
            raise
        if total is None: total = d.get("total") or 0
        posts = d.get("jobPostings", [])
        add(posts, True)
        offset += 20
        # ranked by relevance: only read on while the page still ends with intern titles
        if len(posts) < 20 or offset >= total or not INTERN.search(posts[-1].get("title", "")): break
    return out


def workday_india_facets(facets):
    """Find the India value(s) in a Workday board's location facets: {facetParameter: [ids]}."""
    found = {}

    def walk(items):
        for f in items:
            param = f.get("facetParameter") or ""
            for v in f.get("values") or []:
                if v.get("values") is not None and v.get("facetParameter"):
                    walk([v]); continue
                desc = v.get("descriptor") or ""
                if "location" in param.lower() or "country" in param.lower():
                    if INDIA.search(desc):
                        found.setdefault(param, []).append(v.get("id"))
    walk(facets)
    for p in found:                         # a country-level facet covers every Indian city at once
        if "country" in p.lower():
            return {p: found[p]}
    return dict([next(iter(found.items()))]) if found else {}


def oracle(company, host, site):
    url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
           f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},"
           f"limit=200,keyword=intern,location=India,sortBy=POSTING_DATES_DESC")
    d = jfetch(url)
    out = []
    for item in d.get("items", []):
        for j in item.get("requisitionList", []):
            locs = [j.get("PrimaryLocation", "")] + [s.get("Name", "") for s in j.get("secondaryLocations") or []]
            out.append(P(company, j.get("Title", ""), ", ".join(filter(None, locs)),
                         f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j.get('Id')}", j.get("PostedDate", ""), "Oracle HCM", j.get("Id")))
    return out


def eightfold(company, host, domain):
    # Eightfold's newer search API (the old /api/apply/v2/jobs now answers 403 "Not authorized for PCSX")
    out, start = [], 0
    while start < 100:
        d = jfetch(f"https://{host}/api/pcsx/search?domain={domain}&query=intern&location=India&start={start}").get("data") or {}
        pos = d.get("positions") or []
        for j in pos:
            ts = j.get("postedTs") or j.get("creationTs")
            posted = datetime.fromtimestamp(ts, IST).date() if ts else ""
            out.append(P(company, j.get("name", ""), ", ".join(j.get("locations") or []),
                         f"https://{host}{j.get('positionUrl') or '/careers/job/' + str(j.get('id'))}", posted, "Eightfold", j.get("id")))
        start += len(pos)
        if not pos or start >= (d.get("count") or 0): break
    return out


def amazon():
    out = []
    for q in ("intern", "internship"):
        d = jfetch(f"https://www.amazon.jobs/en/search.json?base_query={q}&country=IND&result_limit=100&sort=recent&offset=0")
        for j in d.get("jobs", []):
            out.append(P("Amazon", j.get("title", ""), j.get("normalized_location") or j.get("location", ""),
                         "https://www.amazon.jobs" + j.get("job_path", ""), j.get("posted_date", ""), "amazon.jobs", j.get("id_icims")))
    return out


def google():
    out = []
    for page in (1, 2):
        html = fetch(f"https://www.google.com/about/careers/applications/jobs/results/?location=India&target_level=INTERN_AND_APPRENTICE&page={page}")
        for jid, slug in set(re.findall(r"jobs/results/(\d{10,})-([a-z0-9-]+)", html)):
            title = slug.replace("-", " ").title()
            out.append(P("Google", title, "India", f"https://www.google.com/about/careers/applications/jobs/results/{jid}-{slug}", "", "Google Careers", jid))
    return out


def atlassian():
    # The old JSON endpoint now returns []; the all-jobs page lists every opening as table rows.
    html = fetch("https://www.atlassian.com/company/careers/all-jobs", headers={"Accept": "text/html"})
    out = []
    for jid, title, loc in re.findall(r'href="/company/careers/details/(\d+)"[^>]*>([^<]+)</a>\s*</td>\s*<td[^>]*>([^<]*)</td>', html):
        out.append(P("Atlassian", unescape(title), unescape(loc), f"https://www.atlassian.com/company/careers/details/{jid}", "", "Atlassian", jid))
    if not out and "/company/careers/details/" in html:
        raise ValueError("Atlassian page layout changed: job links found but rows not parsed")
    return out


def unescape(s):
    import html as _h
    return _h.unescape(s).strip()


def sarthzk_feed():
    d = jfetch("https://raw.githubusercontent.com/Sarthzk/internship-tracker/main/data/listings.json")
    out = []
    for j in d:
        if j.get("status") != "open": continue
        out.append(P(j.get("company", ""), j.get("title", ""), ", ".join(j.get("locations") or []) + (" remote" if j.get("is_remote") else ""),
                     j.get("url", ""), (j.get("date_posted") or j.get("first_seen") or "")[:10], "GitHub feed (Sarthzk)", j.get("url")))
    return out


def clean_url(u):
    """Drop tracking parameters (utm_*, ref, src) from a link."""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    s = urlsplit(u)
    q = [(k, v) for k, v in parse_qsl(s.query, keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in ("ref", "src")]
    return urlunsplit((s.scheme, s.netloc, s.path, urlencode(q), ""))


def akshat_feed():
    """akshat0011/engineering-internship-india: a README table of India internships scraped from company career sites."""
    md = fetch("https://raw.githubusercontent.com/akshat0011/engineering-internship-india/main/README.md")
    if "## Live internships" not in md:
        raise ValueError("README layout changed: no 'Live internships' section")
    sec = md.split("## Live internships", 1)[1].split("\n## ", 1)[0]
    link = r"\[([^\]]*)\]\(([^)]*)\)"
    row = re.compile(rf"^\|\s*{link}\s*\|\s*{link}\s*\|([^|]*)\|([^|]*)\|\s*(?:{link})?\s*\|?\s*$")
    out = []
    for line in sec.splitlines():
        m = row.match(line)
        if not m: continue
        company, _, title, page, loc, posted, _, apply = (g or "" for g in m.groups())
        loc = loc.strip()
        if not INDIA.search(loc): loc = f"{loc} (India)".strip()        # the list covers India only
        try: posted = datetime.strptime(posted.strip().replace("Sept", "Sep"), "%d %b %Y").strftime("%Y-%m-%d")
        except ValueError: posted = posted.strip()
        jid = re.sub(r"\?.*", "", page).rstrip("/").rsplit("/", 1)[-1]
        out.append(P(unescape(company), unescape(title), loc, clean_url(apply or page), posted, "GitHub feed (akshat)", jid))
    if not out:
        raise ValueError("no rows parsed from the 'Live internships' table")
    return out


def build_jobs(cfg):
    jobs = []
    for c, s in cfg["greenhouse"].items(): jobs.append((f"greenhouse:{c}", greenhouse, (c, s)))
    for c, s in cfg["lever"].items(): jobs.append((f"lever:{c}", lever, (c, s)))
    for c, s in cfg["ashby"].items(): jobs.append((f"ashby:{c}", ashby, (c, s)))
    for c, s in cfg["smartrecruiters"].items(): jobs.append((f"smartrecruiters:{c}", smartrecruiters, (c, s)))
    for c, a in cfg["oracle"].items(): jobs.append((f"oracle:{c}", oracle, (c, *a)))
    for c, a in cfg["eightfold"].items(): jobs.append((f"eightfold:{c}", eightfold, (c, *a)))
    # Uber moved its careers site to Oracle HCM, so it is now listed under "oracle" in sources.json
    for name, fn in (("amazon", amazon), ("google", google), ("atlassian", atlassian), ("feed:sarthzk", sarthzk_feed), ("feed:akshat", akshat_feed)):
        jobs.append((name, fn, ()))
    return jobs                               # Workday boards are checked separately, see run_workday()


def run_one(job):
    name, fn, args = job
    t = time.time()
    try:
        res = fn(*args)
        return name, res, None, round(time.time() - t, 1)
    except urllib.error.HTTPError as e:
        return name, [], f"HTTP {e.code}", round(time.time() - t, 1)
    except Exception as e:
        return name, [], f"{type(e).__name__}: {str(e)[:120]}", round(time.time() - t, 1)


def keep(p):
    if not INTERN.search(p["title"]): return False
    if NONTECH.search(p["title"]): return False
    return bool(INDIA.search(p["location"]))


def key(p):
    return f"{p['company'].lower()}|{p['id']}"


def main():
    cfg = json.load(open(os.path.join(HERE, "sources.json"), encoding="utf-8"))
    state = os.path.join(HERE, "state")
    os.makedirs(state, exist_ok=True)

    def load(name, default):
        path = os.path.join(state, name)
        return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else default

    seen = load("seen.json", {})
    first_run = not seen
    prev_health = load("health.json", {}).get("sources", {})
    prev_open = load("open_now.json", [])
    wd_state = load("workday.json", {})
    WORKDAY_FACETS.update(wd_state.get("facets") or load("workday_facets.json", {}))   # older name of the facet cache
    clock = datetime.now(IST)
    now = clock.strftime("%Y-%m-%d %H:%M IST")

    # Workday boards are checked one at a time in their own thread while the other boards are fetched in parallel
    wd_boards = cfg.get("workday", {})
    local = {c: b for c, b in load("workday_local.json", {}).get("boards", {}).items() if c in wd_boards and parse_ist(b.get("checked"))}
    covered = {c for c, b in local.items() if hours_since(b["checked"], clock) < WORKDAY_LOCAL_HOURS}
    wd_out = {}
    wd_thread = threading.Thread(target=lambda: wd_out.update(zip(("results", "cursor"), run_workday(wd_boards, wd_state.get("cursor", 0), covered))))
    wd_thread.start()
    with ThreadPoolExecutor(max_workers=24) as ex:
        results = list(ex.map(run_one, build_jobs(cfg)))
    wd_thread.join()
    results += wd_out["results"]

    health, found = {}, []
    for name, res, err, secs in results:
        prev = prev_health.get(name) or {}
        health[name] = {"ok": err is None, "error": err, "postings": len(res), "secs": secs, "checked": now,
                        "last_ok": now if err is None else prev.get("last_ok") or (prev.get("checked") if prev.get("ok") else None)}
        found.extend(res)
    # Workday boards not read just now: use the home computer's results if they are newer than ours, else keep the last roles
    carried = []
    for c in wd_boards:
        name = f"workday:{c}"
        if (health.get(name) or {}).get("ok"): continue
        prev = prev_health.get(name) or {}
        last_ok = prev.get("last_ok") or (prev.get("checked") if prev.get("ok") else None)
        home = local.get(c)
        if home and hours_since(home["checked"], clock) <= hours_since(last_ok, clock):
            rows, last_ok = home.get("postings", []), home["checked"]
            health[name] = {"ok": True, "error": None, "postings": home.get("found", len(rows)), "secs": 0,
                            "checked": last_ok, "last_ok": last_ok, "via": "home computer"}
        else:
            rows = [p for p in prev_open if p.get("source") == "Workday" and p.get("company") == c]
            health.setdefault(name, {**(prev or {"ok": None, "error": "not checked yet", "postings": 0, "secs": 0, "checked": None}), "last_ok": last_ok})
        stale = hours_since(last_ok, clock) > WORKDAY_STALE_HOURS
        for p in rows:
            p = {k: v for k, v in p.items() if k not in ("stale", "last_checked")}
            carried.append({**p, "stale": True, "last_checked": last_ok} if stale else p)
        if stale: health[name]["stale"] = True
        else: health[name].pop("stale", None)

    kept = [p for p in found + carried if keep(p)]
    # de-duplicate the feed against company boards by company+title
    by_ct, uniq = set(), []
    for p in sorted(kept, key=lambda p: p["source"].startswith("GitHub feed")):
        ct = (re.sub(r"\W", "", p["company"].lower())[:12], re.sub(r"\W", "", p["title"].lower())[:50])
        if ct in by_ct: continue
        by_ct.add(ct); uniq.append(p)

    new = [p for p in uniq if key(p) not in seen]
    for p in new:
        seen[key(p)] = {"first_seen": now, "company": p["company"], "title": p["title"], "url": p["url"]}

    ok = sum(1 for h in health.values() if h["ok"])
    wd_ok = sum(1 for r in wd_out["results"] if r[2] is None)
    wd_stale = [c for c in wd_boards if health[f"workday:{c}"].get("stale")]
    print(f"{now}: {ok}/{len(health)} sources ok, {len(found)} postings, {len(uniq)} India intern roles, {len(new)} new")
    print(f"  Workday: {wd_ok} of {len(wd_out['results'])} boards tried here answered, {len(covered)} recently covered by the home computer, "
          f"{len(wd_stale)} of {len(wd_boards)} stale" + (f" ({WORKDAY_STATE['stopped']})" if WORKDAY_STATE["stopped"] else ""))
    for n, h in sorted(health.items()):
        if h["ok"] is False and h.get("checked") == now: print(f"  FAILED {n}: {h['error']}")

    json.dump(seen, open(os.path.join(state, "seen.json"), "w", encoding="utf-8"), indent=1, sort_keys=True, ensure_ascii=False)
    json.dump({"cursor": wd_out["cursor"], "facets": WORKDAY_FACETS}, open(os.path.join(state, "workday.json"), "w", encoding="utf-8"), indent=1, sort_keys=True)
    json.dump({"checked": now, "sources": health}, open(os.path.join(state, "health.json"), "w", encoding="utf-8"), indent=1, sort_keys=True)
    json.dump(sorted(uniq, key=lambda p: (p["company"], p["title"])), open(os.path.join(state, "open_now.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    old = os.path.join(state, "workday_facets.json")
    if os.path.exists(old): os.remove(old)

    if new:
        new.sort(key=lambda p: (p["source"].startswith("GitHub feed"), p["company"].lower()))
        lines = []
        if first_run:
            lines.append(f"First run: these are all India intern roles open right now on the {ok} job boards that answered. From now on, an issue lists only roles that are new since the last check.\n")
        lines.append("| Company | Role | Location | Posted | Board |\n|---|---|---|---|---|")
        for p in new:
            tag = " ⚠️ PhD/Masters?" if PHD.search(p["title"]) else ""
            cell = lambda s: str(s).replace("|", "/")
            lines.append(f"| {cell(p['company'])} | [{cell(p['title'])}]({p['url']}){tag} | {cell(p['location'][:60])} | {p['posted']} | {p['source']} |")
        lines.append("\nCheck eligibility (2028 batch) on each posting before applying. Close this issue once you've gone through it.")
        open(os.path.join(HERE, "new_postings.md"), "w", encoding="utf-8").write("\n".join(lines))
        title = ("All open India intern roles right now" if first_run else
                 f"{len(new)} new intern opening{'s' if len(new) > 1 else ''}: " + ", ".join(sorted({p['company'] for p in new}))[:150])
        open(os.path.join(HERE, "new_title.txt"), "w", encoding="utf-8").write(title)


if __name__ == "__main__":
    main()
