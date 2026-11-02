#!/usr/bin/env python3
"""Daily job-match scan, standalone Python version of the Claude-in-Chrome flow.

Does what scrape_snippets.js + the manual steps did:
  1. Naukri: loads the 20 title searches (remote + Delhi NCR, last 24h) in a real
     browser and reads the job cards the page renders.
  2. LinkedIn: loads the same 40 searches (last 24h), scrolls the result list,
     reads the cards, then fetches each job's public description page.
  3. Writes naukri_1.txt / linkedin.txt / linkedin_jd.txt in the exact formats
     convert.py expects, then runs convert.py and build.py (unchanged).
  4. Adds the full job descriptions to the workbook (a 'JDs' sheet plus an
     'Open JD' link on each Jobs row) and moves it up to the job-match folder.

Read-only: it never clicks Apply, never submits forms, and if a captcha or login
wall appears it stops that source and reports it instead of trying to get past it.

Setup (once):
    pip install playwright requests
    python3 -m playwright install chromium        # or use --channel chrome
    python3 job_scan.py --login                   # opens the browser; sign in to
                                                  # LinkedIn and Naukri, then press Enter
Daily:
    python3 job_scan.py                           # both sources
    python3 job_scan.py --only naukri             # or --only linkedin
    python3 job_scan.py --headless                # once logins are saved

Progress is cached per day in .scan_cache/, so a crashed run resumes where it stopped.
"""
import argparse, datetime, fcntl, html, json, os, re, shutil, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.dirname(HERE)  # /Users/.../job-match
PROFILE = os.path.expanduser("~/.jobmatch-browser")  # dedicated profile; keeps your logins
CACHE = os.path.join(HERE, ".scan_cache")
TODAY = datetime.date.today().isoformat()
LIMIT = 0  # --limit N: stop each source after N jobs (0 = no limit)

# ---------------- same lists/filters as scrape_snippets.js ----------------
TITLES = ['Senior Backend Engineer Python', 'Principal Backend Engineer', 'Staff Backend Engineer', 'Backend Engineering Manager',
          'Engineering Manager Backend', 'Technical Lead Backend', 'Tech Lead Python', 'Senior Software Engineer Python', 'Senior Python Developer',
          'Backend Team Lead', 'Engineering Manager Platform', 'Senior Platform Engineer', 'Kafka Backend Engineer', 'API Platform Engineer',
          'Senior AI Engineer LLM', 'GenAI Engineer Python', 'Technical Lead AI', 'Contract Backend Engineer Python', 'Fractional CTO',
          'Data Pipeline Engineer Python']
KEYS = ["python", "fastapi", "fast api", "django", "flask", "postgresql", "postgres", "mysql", "mongodb", "redis", "kafka", "graphql", "rest",
        "microservices", "aws", "lambda", "sqs", "docker", "ci/cd", "event-driven", "event driven", "serverless", "observability", "typescript",
        "nest", "pandas", "sql", "llm", "genai", "gen ai", "generative ai", "langchain", "rag", "leadership", "architecture", "system design",
        "backend", "java", "spring", "golang", "go", "node.js", "nodejs", ".net", "c#", "kubernetes", "terraform", "gcp", "azure", "vector db",
        "vector database", "langgraph", "airflow", "spark", "php", "angular", "react"]
KEY_RE = [(k, re.compile(r"(?<![a-z0-9.])" + re.escape(k) + r"(?![a-z0-9])")) for k in KEYS]
OFF = re.compile(r"\bjava\b|\.net|front ?end|react|ui/ux|android|\bios\b|\bsap\b|salesforce|mainframe|network|database administrator|\bdba\b|devops|\bsre\b|\bqa\b|\btest|azure cloud|cloud architect|data scientist|mlops|sitewise|opentext|servicenow|oracle|golang developer|php", re.I)
TECH = re.compile(r"engineer|developer|architect|lead|manager|cto|sde|programmer|head of engineering|technolog|specialist", re.I)
NONTECH = re.compile(r"venture|private equity|due diligence|sales|recruit|accountant|marketing|functional consultant|security operations", re.I)


def kw(text):
    t = (text or "").lower()
    return [k for k, r in KEY_RE if r.search(t)]


def keep(title):
    return bool(TECH.search(title or "")) and not NONTECH.search(title or "") and not OFF.search(title or "")


def clean(x):
    return re.sub(r"[|\n\t]", " ", str(x or "")).strip()


def html_text(h):
    """HTML fragment -> plain text that keeps paragraph / bullet breaks."""
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>", "\n", h or "")
    h = re.sub(r"(?i)<li[^>]*>", "\n- ", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", "\n".join(x.strip() for x in t.split("\n"))).strip()


def load_seen():
    import db
    return db.seen_keys()


def load_cache(name):
    p = os.path.join(CACHE, f"{name}_{TODAY}.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def save_cache(name, data):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{name}_{TODAY}.json")
    with open(p + ".tmp", "w") as f:
        json.dump(data, f)
    os.replace(p + ".tmp", p)


def blocked(page):
    """True if the page is showing a captcha / verification / login wall."""
    u = page.url.lower()
    if any(s in u for s in ("checkpoint", "/login", "authwall", "captcha", "nlogin")):
        return True
    try:
        body = page.inner_text("body", timeout=3000).lower()[:4000]
    except Exception:
        return False
    return any(s in body for s in ("verify you are human", "security verification", "captcha", "are you a robot"))


# ---------------- NAUKRI ----------------
NAUKRI_JS = r"""() => {
  const out = [];
  for (const c of document.querySelectorAll('div.cursor-pointer.rounded-3xl')) {
    const k = Object.keys(c).find(k => k.startsWith('__reactFiber')); let fb = c[k], o;
    for (let i = 0; i < 15 && fb; i++) { for (const v of Object.values(fb.memoizedProps || {})) { if (v && typeof v === 'object' && v.jobId) { o = v; break; } } if (o) break; fb = fb.return; }
    if (!o) continue;
    out.push({jobId: o.jobId, title: o.title, companyName: o.companyName, placeholders: o.placeholders || [],
              footerPlaceholderLabel: o.footerPlaceholderLabel || '', tagsAndSkills: o.tagsAndSkills || '',
              jdURL: o.jdURL || '', jobDescription: o.jobDescription || ''});
  }
  return out;
}"""


def naukri(ctx, log):
    jobs = load_cache("naukri")
    page = ctx.new_page()
    page.goto("https://www.naukri.com/", wait_until="domcontentloaded")
    time.sleep(3)
    if blocked(page):
        log.append("Naukri: login/captcha wall on homepage, skipped")
        page.close(); return jobs
    for t in (x.lower() for x in TITLES):
        slug = t.replace(" ", "-")
        q = t.replace(" ", "%20")
        for label, path in (("remote", f"/{slug}-jobs?k={q}&wfhType=2&jobAge=1"),
                            ("delhi", f"/{slug}-jobs-in-delhi-ncr?k={q}&l=delhi%20%2F%20ncr&jobAge=1")):
            page.goto("https://www.naukri.com" + path, wait_until="domcontentloaded")
            cards = []
            for _ in range(15):  # wait up to ~15s for cards
                time.sleep(1)
                cards = page.evaluate(NAUKRI_JS)
                if cards:
                    time.sleep(2); cards = page.evaluate(NAUKRI_JS); break
            if not cards and blocked(page):
                log.append(f"Naukri: captcha/login wall at '{t}' ({label}); stopped Naukri")
                page.close(); save_cache("naukri", jobs); return jobs
            for o in cards:
                if o["jobId"] in jobs:
                    continue
                ph = {p.get("type"): p.get("label") for p in o["placeholders"]}
                jd = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", o["jobDescription"]))
                jobs[o["jobId"]] = {"id": o["jobId"], "title": o["title"], "company": o["companyName"],
                                    "exp": ph.get("experience", ""), "sal": ph.get("salary", ""), "loc": ph.get("location", ""),
                                    "age": re.sub(r" Ago", "", o["footerPlaceholderLabel"], flags=re.I),
                                    "kw": ",".join(kw(f'{o["title"]} {o["tagsAndSkills"]} {jd}')),
                                    "slug": re.sub(r"-\d{9,}$", "", o["jdURL"].replace("/job-listings-", "")),
                                    "snip": html_text(o["jobDescription"])}
            print(f"  naukri {t} | {label}: {len(cards)} cards, {len(jobs)} total", flush=True)
            save_cache("naukri", jobs)
            if LIMIT and len(jobs) >= LIMIT:
                page.close(); return jobs
            time.sleep(2)
    page.close()
    return jobs


NAUKRI_JD_JS = r"""() => {
  const el = document.querySelector('[class*="dang-inner-html"]') || document.querySelector('section[class*="job-desc"]')
          || document.querySelector('.job-desc, .JDC');
  return el ? el.innerText : '';
}"""


def naukri_jd(ctx, jobs, seen, log):
    """Open each new (unseen, kept) Naukri job page and read the full description."""
    texts = load_cache("naukri_jd")
    todo = [j for j in jobs.values() if keep(j["title"]) and f'Naukri:{j["id"]}' not in seen and j["id"] not in texts]
    if not todo:
        return texts
    page = ctx.new_page()
    for n, j in enumerate(todo, 1):
        page.goto(f'https://www.naukri.com/job-listings-{j["slug"]}-{j["id"]}', wait_until="domcontentloaded")
        txt = ""
        for _ in range(10):
            time.sleep(1)
            txt = page.evaluate(NAUKRI_JD_JS)
            if txt.strip():
                break
        if not txt.strip() and blocked(page):
            log.append(f"Naukri: captcha/login wall on job pages after {n-1} descriptions; rest use the search-card snippet")
            break
        if txt.strip():
            texts[j["id"]] = txt.strip()
        if n % 10 == 0:
            print(f"  naukri jd {n}/{len(todo)}", flush=True); save_cache("naukri_jd", texts)
        time.sleep(2)
    page.close()
    save_cache("naukri_jd", texts)
    return texts


def write_naukri(jobs):
    lines = [" | ".join(clean(j[k]) for k in ("id", "title", "company", "loc", "exp", "sal", "age", "kw", "slug"))
             for j in jobs.values() if keep(j["title"])]
    open(os.path.join(HERE, "naukri_1.txt"), "w").write("\n".join(lines) + ("\n" if lines else ""))
    return len(lines)


# ---------------- LINKEDIN ----------------
LI_JS = r"""() => {
  const sc = [...document.querySelectorAll('div')].find(x => x.scrollHeight > x.clientHeight + 200 && /overflow|scroll/.test(getComputedStyle(x).overflowY));
  if (sc) sc.scrollTop += 1200;
  const out = [];
  for (const el of document.querySelectorAll('[componentkey]')) {
    const m = el.getAttribute('componentkey').match(/\b(4\d{9})\b/); if (!m) continue;
    const parts = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean).filter(s => !/^\(?Verified job\)?$/.test(s));
    if (parts.length >= 3) out.push([m[1], parts]);
  }
  return out;
}"""


def linkedin(ctx, log):
    jobs = load_cache("linkedin")
    page = ctx.new_page()
    for t in TITLES:
        q = t.replace(" ", "%20")
        for label, qs in (("remote", f"keywords={q}&location=India&f_WT=2&f_TPR=r86400"),
                          ("delhi", f"keywords={q}&location=Delhi%2C%20India&f_TPR=r86400")):
            page.goto("https://www.linkedin.com/jobs/search-results/?" + qs, wait_until="domcontentloaded")
            last, n = -1, 0
            for i in range(25):  # same stop rule as the JS: count stable after ~7 ticks
                time.sleep(1.2)
                cards = page.evaluate(LI_JS)
                n = len(cards)
                for jid, parts in cards:
                    if jid in jobs:
                        continue
                    title = re.sub(r"\s*\(Verified job\)\s*$", "", parts[0])
                    k = 2 if len(parts) > 1 and parts[1] == title else 1
                    extra = " · ".join(parts[k + 2:k + 5])
                    sal = re.search(r"[\d.$]+[KM]? ?(INR|/hr)[^·]*", extra)
                    age = re.search(r"\d+ \w+ ago", extra)
                    jobs[jid] = {"id": jid, "title": title, "company": parts[k] if len(parts) > k else "",
                                 "loc": parts[k + 1] if len(parts) > k + 1 else "",
                                 "extra": (sal.group(0) if sal else "") + " " + (age.group(0) if age else "") + (" Applied" if "Applied" in extra else "")}
                if n > 0 and n == last and i > 5:
                    break
                last = n
            if n == 0 and blocked(page):
                log.append(f"LinkedIn: login/captcha wall at '{t}' ({label}); stopped LinkedIn search")
                page.close(); save_cache("linkedin", jobs); return jobs
            print(f"  linkedin {t} | {label}: {n} cards, {len(jobs)} total", flush=True)
            save_cache("linkedin", jobs)
            if LIMIT and len(jobs) >= LIMIT:
                page.close(); return jobs
            time.sleep(2)
    page.close()
    return jobs


def linkedin_jd(keep_jobs, log, seen):
    import requests
    jd = load_cache("linkedin_jd")
    texts = load_cache("linkedin_jdtext")
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"
    missing = 0
    for n, j in enumerate(keep_jobs, 1):
        if j["id"] in jd or f'LinkedIn:{j["id"]}' in seen:  # seen jobs get dropped by build.py anyway
            continue
        body = None
        for _ in range(3):
            try:
                r = s.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{j['id']}", timeout=20)
                if r.status_code == 429:
                    time.sleep(20); continue
                if r.ok:
                    body = r.text
                break
            except requests.RequestException:
                time.sleep(3)
        if body:
            m = re.search(r'class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', body, re.S) or \
                re.search(r'class="description__text[^"]*"[^>]*>(.*?)</section>', body, re.S)
            desc = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
            if m:
                texts[j["id"]] = html_text(m.group(1))
            crit = dict(re.findall(r'<h3 class="description__job-criteria-subheader">\s*(.*?)\s*</h3>\s*<span[^>]*>\s*(.*?)\s*</span>', body, re.S))
            yrs = re.search(r"(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(\d{1,2})?\s*\+?\s*years?", desc, re.I)
            jd[j["id"]] = " | ".join([j["id"], ",".join(kw(desc)), re.sub(r"\s+", " ", yrs.group(0)) if yrs else "",
                                      html.unescape(crit.get("Seniority level", "")), html.unescape(crit.get("Employment type", "")), ""])
        else:
            missing += 1
        if n % 10 == 0:
            print(f"  jd {n}/{len(keep_jobs)}", flush=True); save_cache("linkedin_jd", jd); save_cache("linkedin_jdtext", texts)
        time.sleep(2.5)
    save_cache("linkedin_jd", jd); save_cache("linkedin_jdtext", texts)
    if missing:
        log.append(f"LinkedIn: {missing} job descriptions could not be fetched (marked MISSING)")
    return jd


def write_linkedin(jobs, log, seen, jd=None):
    kept = [j for j in jobs.values() if keep(j["title"])]
    lines = [" | ".join(clean(j[k]) for k in ("id", "title", "company", "loc", "extra")) for j in kept]
    open(os.path.join(HERE, "linkedin.txt"), "w").write("\n".join(lines) + ("\n" if lines else ""))
    if jd is None:
        jd = linkedin_jd(kept, log, seen) if kept else {}
    jd_lines = [jd.get(j["id"], f'{j["id"]} | MISSING') for j in kept]
    open(os.path.join(HERE, "linkedin_jd.txt"), "w").write("\n".join(jd_lines) + ("\n" if jd_lines else ""))
    return len(lines)


# ---------------- add job descriptions to the workbook ----------------
def add_jds(path, nk_jobs, nk_full, li_text):
    """Adds a 'JDs' sheet (same row numbers as Jobs, like the CVs sheet) and an
    'Open JD' link column at the end of the Jobs table. build.py is left untouched."""
    from openpyxl import load_workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.worksheet.hyperlink import Hyperlink
    from openpyxl.utils import get_column_letter
    wb = load_workbook(path)
    ws = wb["Jobs"]
    hdr = [c.value for c in ws[1]]
    c_src, c_link = hdr.index("Source") + 1, hdr.index("Link") + 1
    col = ws.max_column + 1
    L = get_column_letter(col)
    h = ws.cell(row=1, column=col, value="Job Description")
    h.font, h.fill, h.alignment = Font(name="Arial", bold=True, color="FFFFFF", size=10), PatternFill("solid", fgColor="1F3A5F"), Alignment(wrap_text=True, vertical="center")
    ws.column_dimensions[L].width = 14
    jd = wb.create_sheet("JDs")
    for i, (c, w) in enumerate([("ID", 8), ("Job Title", 34), ("Company", 22), ("Source", 10), ("Job Description", 120), ("Back", 9)], 1):
        x = jd.cell(row=1, column=i, value=c)
        x.font, x.fill = Font(name="Arial", bold=True, color="FFFFFF", size=10), PatternFill("solid", fgColor="1F3A5F")
        jd.column_dimensions[get_column_letter(i)].width = w
    B, WRAP, LINK = Font(name="Arial", size=10), Alignment(wrap_text=True, vertical="top"), Font(name="Arial", size=10, color="0563C1", underline="single")
    got = 0
    for n in range(2, ws.max_row + 1):
        src = ws.cell(row=n, column=c_src).value
        url = (ws.cell(row=n, column=c_link).hyperlink.target or "") if ws.cell(row=n, column=c_link).hyperlink else ""
        m = re.search(r"(\d{9,})/?$", url)
        jid = m.group(1) if m else ""
        if src == "Naukri":
            text = nk_full.get(jid) or ""
            if not text and jid in nk_jobs and nk_jobs[jid].get("snip"):
                text = "[Search-card snippet only; open the job for the full description]\n\n" + nk_jobs[jid]["snip"]
        else:
            text = li_text.get(jid, "")
        text = ILLEGAL_CHARACTERS_RE.sub("", text)[:32000] or "Not captured; open the job link."
        got += not text.startswith(("Not captured", "[Search-card"))
        for i, v in enumerate([ws.cell(row=n, column=1).value, ws.cell(row=n, column=4).value, ws.cell(row=n, column=5).value, src, text], 1):
            x = jd.cell(row=n, column=i, value=v)
            x.font, x.alignment = B, WRAP
        b = jd.cell(row=n, column=6, value="Back")
        b.hyperlink, b.font = Hyperlink(ref=f"F{n}", location=f"Jobs!A{n}"), LINK
        jd.row_dimensions[n].height = 409
        o = ws.cell(row=n, column=col, value="Open JD")
        o.hyperlink, o.font, o.alignment = Hyperlink(ref=f"{L}{n}", location=f"JDs!A{n}"), LINK, Alignment(vertical="top")
    jd.freeze_panes = "B2"
    t = ws.tables["Jobs"]
    t.ref = f"A1:{L}{ws.max_row}"
    t.tableColumns = []  # let openpyxl rebuild column list from the header row
    t._initialise_columns()
    for tc, v in zip(t.tableColumns, [c.value for c in ws[1]]):
        tc.name = str(v)
    wb.save(path)
    return got, ws.max_row - 1


# ---------------- main ----------------
def profile_for(only):
    """Chromium refuses to open one profile twice, so a single-source run (the parallel case)
    gets its own copy of the shared profile, cloned once so saved logins carry over."""
    if not only:
        return PROFILE
    prof = f"{PROFILE}-{only}"
    cookies, stamp = os.path.join(PROFILE, "Default", "Cookies"), os.path.join(prof, ".cloned_at")
    # re-clone when the shared profile has newer cookies (a fresh --login), else the copy keeps a dead session
    if os.path.exists(cookies) and (not os.path.exists(stamp) or os.path.getmtime(cookies) > os.path.getmtime(stamp)):
        shutil.rmtree(prof, ignore_errors=True)
        skip = shutil.ignore_patterns("Singleton*", "lockfile", "*.pma", "Cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache")
        shutil.copytree(PROFILE, prof, ignore=skip)
        open(stamp, "w").close()
    return prof


def clear_stale_lock(prof):
    """Chromium's SingletonLock -> "<hostname>-<pid>". A killed Docker container leaves one naming a host
    that no longer exists, and Chromium then refuses the profile forever. Other host = stale; ours = leave it."""
    lock = os.path.join(prof, "SingletonLock")
    if os.path.islink(lock) and not os.readlink(lock).startswith(socket.gethostname() + "-"):
        for f in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            try:
                os.remove(os.path.join(prof, f))
            except FileNotFoundError:
                pass


def browser(p, headless, channel, only=None):
    prof = profile_for(only)
    clear_stale_lock(prof)
    kw_ = dict(user_data_dir=prof, headless=headless, viewport={"width": 1300, "height": 1000})
    if channel:
        kw_["channel"] = channel
    return p.chromium.launch_persistent_context(**kw_)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="open the browser so you can sign in once")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--only", choices=["naukri", "linkedin"])
    ap.add_argument("--channel", default=None, help="e.g. 'chrome' to use installed Google Chrome")
    ap.add_argument("--limit", type=int, default=0, help="stop each source after N jobs (quick test run)")
    a = ap.parse_args()
    global LIMIT
    LIMIT = a.limit
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = browser(p, False if a.login else a.headless, a.channel, a.only)
        if a.login:
            pg = ctx.new_page(); pg.goto("https://www.linkedin.com/login")
            ctx.new_page().goto("https://www.naukri.com/nlogin/login")
            input("Sign in to LinkedIn and Naukri in the opened window, then press Enter here... ")
            ctx.close(); print("Logins saved to", PROFILE)  # per-source copies re-clone (profile_for)
            return
        log = []
        for f in ("naukri_1.txt", "linkedin.txt", "linkedin_jd.txt"):  # don't reuse old dumps
            if os.path.exists(os.path.join(HERE, f)):
                os.remove(os.path.join(HERE, f))
        nk = li = None
        nk_full = {}
        seen = load_seen()
        if a.only in (None, "naukri"):
            print("Naukri...", flush=True); nk = naukri(ctx, log)
            print("Naukri descriptions...", flush=True); nk_full = naukri_jd(ctx, nk, seen, log)
        if a.only in (None, "linkedin"):
            print("LinkedIn...", flush=True); li = linkedin(ctx, log)
        ctx.close()

    li_jd = None
    if li is not None:
        kept = [j for j in li.values() if keep(j["title"])]
        li_jd = linkedin_jd(kept, log, seen) if kept else {}

    # Naukri and LinkedIn may run as two parallel processes: everything from here on touches
    # shared files (txt dumps, naukri/linkedin.json, the day's workbook, the Postgres insert), so one at a time.
    lock = open(os.path.join(HERE, ".post.lock"), "w")
    print("waiting for the other run to finish writing..." if _locked(lock) else "", end="", flush=True)
    fcntl.flock(lock, fcntl.LOCK_EX)
    counts = {}
    if nk is not None:
        counts["naukri"] = write_naukri(nk)
    if li is not None:
        counts["linkedin"] = write_linkedin(li, log, seen, li_jd)
    print("kept after title filter:", counts)

    subprocess.run([sys.executable, os.path.join(HERE, "convert.py")], check=True, cwd=HERE)
    r = subprocess.run([sys.executable, os.path.join(HERE, "build.py")], cwd=HERE, capture_output=True, text=True)
    print(r.stdout, r.stderr)
    if r.returncode != 0:
        sys.exit("build.py failed")
    if "NO_NEW_JOBS" in r.stdout:
        print("No new matching jobs on LinkedIn/Naukri in the last 24h.")
    else:
        name = f"Job_Matches_{datetime.date.today():%Y-%m-%d}.xlsx"
        got, total = add_jds(os.path.join(HERE, name), nk or {}, nk_full, load_cache("linkedin_jdtext"))
        print(f"Job descriptions added: {got}/{total} full")
        shutil.move(os.path.join(HERE, name), os.path.join(OUT_DIR, name))
        print("Saved", os.path.join(OUT_DIR, name))
    fcntl.flock(lock, fcntl.LOCK_UN)
    for line in log:
        print("PROBLEM:", line)


def _locked(f):
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); fcntl.flock(f, fcntl.LOCK_UN); return False
    except OSError:
        return True


if __name__ == "__main__":
    main()
