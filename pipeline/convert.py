import json, re, os, glob
os.chdir(os.path.dirname(os.path.abspath(__file__)))
ALIAS = {"fast api": "fastapi", "gen ai": "genai", "generative ai": "genai", "event driven": "event-driven",
         "postgres": "postgresql", "vector db": "vector database", "nodejs": "node.js"}
nk = []
for f in sorted(glob.glob("naukri_*.txt")):
    for line in open(f):
        p = [x.strip() for x in (line.rstrip("\n") + " ").split(" | ")]
        if len(p) != 9:
            print("BAD", f, len(p), line[:80]); continue
        jid, title, comp, loc, exp, sal, age, kw, slug = p
        kws = {ALIAS.get(k, k) for k in kw.split(",") if k}
        if "go" in kws and "golang" not in kws: kws.discard("go")
        kws = sorted(kws)
        nk.append({"id": jid, "src": "Naukri", "title": title, "company": comp, "loc": loc, "exp": exp,
                   "sal": "" if sal == "Not disclosed" else sal, "age": age + " ago" if age else "",
                   "skills": ", ".join(kws), "url": f"https://www.naukri.com/job-listings-{slug}-{jid}"})
li = []
for line in (open("linkedin.txt") if os.path.exists("linkedin.txt") else []):
    p = [x.strip() for x in (line.rstrip("\n") + " ").split(" | ")]
    if len(p) != 5:
        print("BAD li", len(p), line[:80]); continue
    jid, title, comp, loc, extra = p
    sal = re.search(r"[\d.$]+[KM]? ?(INR|/hr)[^·]*", extra)
    age = re.search(r"\d+ \w+ ago", extra)
    li.append({"id": jid, "src": "LinkedIn", "title": title, "company": comp, "loc": loc,
               "mode": "Remote" if "(Remote)" in loc else "", "exp": "", "sal": sal.group(0).strip() if sal else "",
               "age": age.group(0) if age else "", "extra": "", "applied": "Applied" in extra,
               "url": f"https://www.linkedin.com/jobs/view/{jid}/"})
jd = {}
for line in (open("linkedin_jd.txt") if os.path.exists("linkedin_jd.txt") else []):
    p = [x.strip() for x in line.rstrip("\n").split("|")]
    if len(p) < 6 or p[1] == "MISSING":
        continue
    jd[p[0]] = p
for j in li:
    p = jd.get(j["id"])
    if not p:
        continue
    kws = {ALIAS.get(k, k) for k in p[1].split(",") if k}
    if "go" in kws and "golang" not in kws: kws.discard("go")
    j["skills"] = ", ".join(sorted(kws)) or "none listed"
    m = re.match(r"(\d{1,2})\s*(?:[-–]|to)?\s*(\d{1,2})?", p[2])
    if m and int(m.group(1)) <= 20:
        lo, hi = m.group(1), m.group(2)
        j["exp"] = f"{lo}-{hi} Yrs" if hi and int(hi) > int(lo) else f"{lo}+ Yrs"
    j["level"], j["etype"] = p[3], p[4]
json.dump(nk, open("naukri.json", "w"), indent=0)
json.dump(li, open("linkedin.json", "w"), indent=0)
print(len(nk), len(li))
