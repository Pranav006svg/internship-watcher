"""Internship watcher: checks company job boards for India intern roles and reports new ones.

Run by GitHub Actions every 30 minutes. Writes:
  state/seen.json    - every intern posting already reported (key -> first seen time)
  state/health.json  - which sources worked on the last run
  new_postings.md    - the issue body when something new was found (absent otherwise)
Standard library only, so the workflow needs no installs.
"""
import json, os, re, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
IST = timezone(timedelta(hours=5, minutes=30))
HERE = os.path.dirname(os.path.abspath(__file__))

INTERN = re.compile(r"\bintern\b|\binterns\b|internship|summer analyst|\bco-?op\b|winter intern|spring intern|industrial trainee|student researcher", re.I)
INDIA = re.compile(r"india|\bIN\b|\bIND\b|bengal|bangal|chennai|hyderabad|pune|gurg|gurugram|noida|delhi|mumbai|kolkata|ahmedabad|kochi|coimbatore|thiruvananthapuram|trivandrum|mysore|mysuru|jaipur|chandigarh|indore|vadodara|madurai", re.I)
NONTECH = re.compile(r"\bsales\b|marketing|\bhr\b|human resources|recruit|talent acquisition|legal|counsel|accounting|accountant|\bfinance\b|\btax\b|audit|payroll|content writ|copywrit|social media|graphic|business development|customer support|customer service|procurement|supply chain|logistics|warehouse|\bmba\b|chartered|\bca\b|journalis|public relations|communications intern|brand|events?|facilities|mechanical|civil|chemical", re.I)
PHD = re.compile(r"ph\.?\s?d|doctoral|\bms\b only|masters? only|\bm\.?tech\b|post.?grad", re.I)
NON_INDIA_HINT = re.compile(r"united states|\busa\b|\bus\b|canada|united kingdom|\buk\b|germany|singapore|japan|china|australia|france|ireland|poland|israel|mexico|brazil", re.I)


def fetch(url, data=None, headers=None, timeout=25):
    h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
    if headers: h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method="POST" if body else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def jfetch(url, data=None, headers=None):
    return json.loads(fetch(url, data, headers))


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
        loc = ", ".join(filter(None, [c.get("location", "")] + (c.get("allLocations") or []) + [j.get("country") or ""]))
        out.append(P(company, j["text"], loc, j["hostedUrl"], datetime.fromtimestamp(j.get("createdAt", 0) / 1000, IST).date(), "Lever", j["id"]))
    return out


def ashby(company, slug):
    d = jfetch(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    out = []
    for j in d.get("jobs", []):
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        loc = ", ".join(filter(None, [j.get("location", ""), addr.get("addressCountry", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]))
        out.append(P(company, j["title"], loc, j.get("jobUrl", ""), j.get("publishedAt", ""), "Ashby", j.get("id")))
    return out


def smartrecruiters(company, slug):
    d = jfetch(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country=in&limit=100")
    out = []
    for j in d.get("content", []):
        l = j.get("location") or {}
        loc = ", ".join(filter(None, [l.get("city", ""), l.get("country", "")]))
        out.append(P(company, j["name"], loc, f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", j.get("releasedDate", ""), "SmartRecruiters", j["id"]))
    return out


def workday(company, host, tenant, site):
    out, seen = [], set()
    for q in ("intern", "intern India", "internship"):
        for offset in (0, 20, 40):
            d = jfetch(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                       {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q})
            posts = d.get("jobPostings", [])
            for j in posts:
                path = j.get("externalPath", "")
                if path in seen: continue
                seen.add(path)
                loc = j.get("locationsText", "")
                # "3 Locations" hides the cities: keep only when the job path names an Indian city
                if re.match(r"\d+ Locations", loc):
                    loc = loc + " " + path.replace("-", " ")
                out.append(P(company, j.get("title", ""), loc, f"https://{host}/en-US/{site}{path}", j.get("postedOn", ""), "Workday", path))
            if len(posts) < 20: break
    return out


def oracle(company, host, site):
    url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
           f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},facetsList=LOCATIONS,"
           f"limit=200,keyword=intern,sortBy=POSTING_DATES_DESC")
    d = jfetch(url)
    out = []
    for item in d.get("items", []):
        for j in item.get("requisitionList", []):
            locs = [j.get("PrimaryLocation", "")] + [s.get("Name", "") for s in j.get("secondaryLocations") or []]
            out.append(P(company, j.get("Title", ""), ", ".join(filter(None, locs)),
                         f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j.get('Id')}", j.get("PostedDate", ""), "Oracle HCM", j.get("Id")))
    return out


def eightfold(company, host, domain):
    out = []
    for start in (0, 50):
        d = jfetch(f"https://{host}/api/apply/v2/jobs?domain={domain}&query=intern&location=India&start={start}&num=50&sort_by=timestamp")
        pos = d.get("positions", [])
        for j in pos:
            loc = ", ".join(j.get("locations") or [j.get("location", "")])
            ts = j.get("t_create")
            posted = datetime.fromtimestamp(ts, IST).date() if ts else ""
            url = j.get("canonicalPositionUrl") or f"https://{host}/careers/job/{j.get('id')}"
            out.append(P(company, j.get("name", ""), loc, url, posted, "Eightfold", j.get("id")))
        if len(pos) < 50: break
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
    d = jfetch("https://www.atlassian.com/endpoint/careers/listings")
    out = []
    for j in d:
        loc = ", ".join(j.get("locations") or [])
        out.append(P("Atlassian", j.get("title", ""), loc, f"https://www.atlassian.com/company/careers/details/{j.get('id')}", "", "Atlassian", j.get("id")))
    return out


def uber():
    d = jfetch("https://www.uber.com/api/loadSearchJobsResults?localeCode=en",
               {"limit": 50, "page": 0, "params": {"query": "intern", "location": [{"country": "IND"}]}},
               headers={"x-csrf-token": "x"})
    out = []
    for j in (d.get("data") or {}).get("results") or []:
        locs = ", ".join(f"{l.get('city','')} {l.get('countryName','')}" for l in j.get("allLocations") or [j.get("location") or {}])
        out.append(P("Uber", j.get("title", ""), locs, f"https://www.uber.com/global/en/careers/list/{j.get('id')}/", j.get("creationDate", ""), "Uber", j.get("id")))
    return out


def sarthzk_feed():
    d = jfetch("https://raw.githubusercontent.com/Sarthzk/internship-tracker/main/data/listings.json")
    out = []
    for j in d:
        if j.get("status") != "open": continue
        out.append(P(j.get("company", ""), j.get("title", ""), ", ".join(j.get("locations") or []) + (" remote" if j.get("is_remote") else ""),
                     j.get("url", ""), (j.get("date_posted") or j.get("first_seen") or "")[:10], "GitHub feed (Sarthzk)", j.get("url")))
    return out


def build_jobs(cfg):
    jobs = []
    for c, s in cfg["greenhouse"].items(): jobs.append((f"greenhouse:{c}", greenhouse, (c, s)))
    for c, s in cfg["lever"].items(): jobs.append((f"lever:{c}", lever, (c, s)))
    for c, s in cfg["ashby"].items(): jobs.append((f"ashby:{c}", ashby, (c, s)))
    for c, s in cfg["smartrecruiters"].items(): jobs.append((f"smartrecruiters:{c}", smartrecruiters, (c, s)))
    for c, a in cfg["workday"].items(): jobs.append((f"workday:{c}", workday, (c, *a)))
    for c, a in cfg["oracle"].items(): jobs.append((f"oracle:{c}", oracle, (c, *a)))
    for c, a in cfg["eightfold"].items(): jobs.append((f"eightfold:{c}", eightfold, (c, *a)))
    for name, fn in (("amazon", amazon), ("google", google), ("atlassian", atlassian), ("uber", uber), ("feed:sarthzk", sarthzk_feed)):
        jobs.append((name, fn, ()))
    return jobs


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
    loc = p["location"]
    if INDIA.search(loc): return True
    if not loc or NON_INDIA_HINT.search(loc): return False
    return False


def key(p):
    return f"{p['company'].lower()}|{p['id']}"


def main():
    cfg = json.load(open(os.path.join(HERE, "sources.json")))
    seen_path = os.path.join(HERE, "state", "seen.json")
    seen = json.load(open(seen_path)) if os.path.exists(seen_path) else {}
    first_run = not seen
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")

    with ThreadPoolExecutor(max_workers=24) as ex:
        results = list(ex.map(run_one, build_jobs(cfg)))

    health, found = {}, []
    for name, res, err, secs in results:
        health[name] = {"ok": err is None, "error": err, "postings": len(res), "secs": secs}
        found.extend(res)
    kept = [p for p in found if keep(p)]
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
    print(f"{now}: {ok}/{len(health)} sources ok, {len(found)} postings, {len(uniq)} India intern roles, {len(new)} new")
    for n, h in sorted(health.items()):
        if not h["ok"]: print(f"  FAILED {n}: {h['error']}")

    os.makedirs(os.path.dirname(seen_path), exist_ok=True)
    json.dump(seen, open(seen_path, "w"), indent=1, sort_keys=True)
    json.dump({"checked": now, "sources": health}, open(os.path.join(HERE, "state", "health.json"), "w"), indent=1, sort_keys=True)
    json.dump(sorted(uniq, key=lambda p: (p["company"], p["title"])), open(os.path.join(HERE, "state", "open_now.json"), "w"), indent=1)

    if new:
        new.sort(key=lambda p: (p["source"].startswith("GitHub feed"), p["company"].lower()))
        lines = []
        if first_run:
            lines.append(f"First run: these are all India intern roles open right now on the {ok} job boards that answered. From now on, an issue lists only roles that are new since the last check.\n")
        lines.append("| Company | Role | Location | Posted | Board |\n|---|---|---|---|---|")
        for p in new:
            tag = " ⚠️ PhD/Masters?" if PHD.search(p["title"]) else ""
            lines.append(f"| {p['company']} | [{p['title']}]({p['url']}){tag} | {p['location'][:60]} | {p['posted']} | {p['source']} |")
        lines.append("\nCheck eligibility (2028 batch) on each posting before applying. Close this issue once you've gone through it.")
        open(os.path.join(HERE, "new_postings.md"), "w").write("\n".join(lines))
        title = ("All open India intern roles right now" if first_run else
                 f"{len(new)} new intern opening{'s' if len(new) > 1 else ''}: " + ", ".join(sorted({p['company'] for p in new}))[:150])
        open(os.path.join(HERE, "new_title.txt"), "w").write(title)


if __name__ == "__main__":
    main()
