"""Merge LinkedIn + Naukri scrapes, score, dedupe, and write the workbook."""
import json, re, sys, os, datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.formatting.rule import CellIsRule
from openpyxl.worksheet.hyperlink import Hyperlink

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from score import score, tailored_cv
import db

li = json.load(open(os.path.join(HERE, "linkedin.json")))
nk = json.load(open(os.path.join(HERE, "naukri.json")))
li = list(li.values()) if isinstance(li, dict) else li
nk = list(nk.values()) if isinstance(nk, dict) else nk

def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())

rows, seen = [], {}
for j in nk + li:  # Naukri first: it carries skills + JD, so it wins on duplicates
    if not j.get("title") or not j.get("company"):
        continue
    key = norm(j["title"])[:40] + "|" + norm(j["company"])[:20]
    if key in seen:
        seen[key]["also"] = (seen[key].get("also", "") + " " + j["src"]).strip()
        continue
    s, fam, hits, gaps, notes = score(j)
    cv, headline = tailored_cv(j, fam, hits)
    r = {**j, "score": s, "family": fam, "hits": hits, "gaps": gaps, "notes": notes, "cv": cv, "headline": headline}
    seen[key] = r
    rows.append(r)

seen_ids = db.seen_keys()  # everything already stored in Postgres from earlier runs
before = len(rows)
rows = [r for r in rows if f'{r["src"]}:{r["id"]}' not in seen_ids]
print("already seen:", before - len(rows))
if not rows:
    print("NO_NEW_JOBS")
    sys.exit(0)
rows.sort(key=lambda r: -r["score"])
print("unique:", len(rows), "naukri:", sum(r["src"] == "Naukri" for r in rows), "linkedin:", sum(r["src"] == "LinkedIn" for r in rows))

FONT = "Arial"
H = Font(name=FONT, bold=True, color="FFFFFF", size=10)
HF = PatternFill("solid", fgColor="1F3A5F")
B = Font(name=FONT, size=10)
LINK = Font(name=FONT, size=10, color="0563C1", underline="single")
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")
thin = Side(style="thin", color="D9D9D9")

wb = Workbook()

# ---------------- Jobs ----------------
ws = wb.active
ws.title = "Jobs"
cols = [("ID", 8), ("Match Score", 9), ("Fit Band", 10), ("Job Title", 42), ("Company", 26), ("Location", 22),
        ("Experience", 11), ("Salary", 14), ("Posted", 12), ("Source", 10), ("Also On", 9), ("Role Family", 13),
        ("Matched Keywords", 40), ("Gaps / Risks", 30), ("Notes", 22), ("Tailored Headline", 36),
        ("Tailored CV", 12), ("Link", 12), ("Status", 14)]
for i, (c, w) in enumerate(cols, 1):
    cell = ws.cell(row=1, column=i, value=c)
    cell.font, cell.fill, cell.alignment = H, HF, Alignment(wrap_text=True, vertical="center")
    ws.column_dimensions[get_column_letter(i)].width = w
ws.row_dimensions[1].height = 30

for n, r in enumerate(rows, start=2):
    jid = f"J{n-1:03d}"
    r["jid"] = jid
    posted = r.get("age") or r.get("extra", "")
    vals = [jid, r["score"], None, r["title"], r["company"], r.get("loc", ""), r.get("exp", ""), r.get("sal", ""),
            posted[:40], r["src"], r.get("also", ""), r["family"], ", ".join(r["hits"]), ", ".join(r["gaps"]),
            "; ".join(r["notes"]), r["headline"], None, None, "Applied" if r.get("applied") else "Not applied"]
    for i, v in enumerate(vals, 1):
        c = ws.cell(row=n, column=i, value=v)
        c.font, c.alignment = B, TOP
    ws.cell(row=n, column=3, value=f'=IF(B{n}>=75,"Strong",IF(B{n}>=60,"Good",IF(B{n}>=45,"Stretch","Weak")))').font = B
    cvc = ws.cell(row=n, column=17, value="Open CV")
    cvc.hyperlink = Hyperlink(ref=f"Q{n}", location=f"CVs!A{n}")
    cvc.font = LINK
    lk = ws.cell(row=n, column=18, value="Open job")
    lk.hyperlink = r["url"]
    lk.font = LINK
    for i in (13, 14, 16):
        ws.cell(row=n, column=i).alignment = WRAP

last = len(rows) + 1
tab = Table(displayName="Jobs", ref=f"A1:{get_column_letter(len(cols))}{last}")
tab.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
ws.add_table(tab)
ws.freeze_panes = "E2"
ws.conditional_formatting.add(f"B2:B{last}", CellIsRule(operator="greaterThanOrEqual", formula=["75"], fill=PatternFill("solid", fgColor="C6EFCE")))
ws.conditional_formatting.add(f"B2:B{last}", CellIsRule(operator="between", formula=["60", "74"], fill=PatternFill("solid", fgColor="FFEB9C")))
ws.conditional_formatting.add(f"B2:B{last}", CellIsRule(operator="lessThan", formula=["45"], fill=PatternFill("solid", fgColor="F4CCCC")))

# ---------------- Tailored CVs (same row numbers as Jobs) ----------------
cv = wb.create_sheet("CVs")
for i, (c, w) in enumerate([("ID", 8), ("Job Title", 34), ("Company", 22), ("Match Score", 9), ("Tailored CV (copy into your template)", 110), ("Back", 9)], 1):
    cell = cv.cell(row=1, column=i, value=c)
    cell.font, cell.fill = H, HF
    cv.column_dimensions[get_column_letter(i)].width = w
for n, r in enumerate(rows, start=2):
    for i, v in enumerate([r["jid"], r["title"], r["company"], f"=Jobs!B{n}", r["cv"]], 1):
        c = cv.cell(row=n, column=i, value=v)
        c.font, c.alignment = B, WRAP
    b = cv.cell(row=n, column=6, value="Back")
    b.hyperlink = Hyperlink(ref=f"F{n}", location=f"Jobs!A{n}")
    b.font = LINK
    cv.row_dimensions[n].height = 409
cv.freeze_panes = "B2"

# ---------------- Summary ----------------
sm = wb.create_sheet("Summary", 0)
sm.column_dimensions["A"].width = 34
sm.column_dimensions["B"].width = 14
sm.column_dimensions["C"].width = 70
sm["A1"] = "Job Match Summary"
sm["A1"].font = Font(name=FONT, bold=True, size=14)
sm["A2"] = f"Searches: 20 target titles on LinkedIn and Naukri, remote-India and Delhi NCR. New listings only (not in earlier runs). Scraped {datetime.date.today():%d %b %Y}."
sm["A2"].font = Font(name=FONT, italic=True, size=9, color="666666")
lines = [
    ("Total unique listings", f"=COUNTA(Jobs!A2:A{last})"),
    ("From Naukri", f'=COUNTIF(Jobs!J2:J{last},"Naukri")'),
    ("From LinkedIn", f'=COUNTIF(Jobs!J2:J{last},"LinkedIn")'),
    ("Strong (75+)", f'=COUNTIF(Jobs!C2:C{last},"Strong")'),
    ("Good (60-74)", f'=COUNTIF(Jobs!C2:C{last},"Good")'),
    ("Stretch (45-59)", f'=COUNTIF(Jobs!C2:C{last},"Stretch")'),
    ("Weak (<45)", f'=COUNTIF(Jobs!C2:C{last},"Weak")'),
    ("Average match score", f"=ROUND(AVERAGE(Jobs!B2:B{last}),1)"),
    ("Applied so far", f'=COUNTIF(Jobs!S2:S{last},"Applied")'),
]
for i, (k, f) in enumerate(lines, start=4):
    sm.cell(row=i, column=1, value=k).font = B
    sm.cell(row=i, column=2, value=f).font = Font(name=FONT, size=10, bold=True)

r0 = 4 + len(lines) + 1
sm.cell(row=r0, column=1, value="How the match score works (0-100)").font = Font(name=FONT, bold=True, size=11)
method = [
    ("Title fit", "up to 40", "Role family vs your target titles; +6 if the title names Python/backend; off-target titles (Java, .NET, DevOps, QA, frontend) capped at 5."),
    ("Skill overlap", "up to 40", "Weighted hits of skills that are on your resume (Python, FastAPI, Django, PostgreSQL, Kafka, AWS, LLM...). LinkedIn cards carry no skill list, so they get a neutral 18 and are flagged 'Card only'."),
    ("Experience fit", "up to 10", "Full marks when the band fits 10 years; reduced for 13+ yr minimums or junior bands."),
    ("Location", "up to 10", "Remote 10, Delhi NCR 9, elsewhere 3."),
    ("Gap penalty", "minus up to 15", "-4 per required skill not on your resume (Java, Go, Kubernetes, Terraform, Node.js, vector DBs, Spark...)."),
]
for i, (a, b, c) in enumerate(method, start=r0 + 1):
    sm.cell(row=i, column=1, value=a).font = B
    sm.cell(row=i, column=2, value=b).font = B
    x = sm.cell(row=i, column=3, value=c)
    x.font, x.alignment = B, WRAP
r1 = r0 + len(method) + 2
sm.cell(row=r1, column=1, value="How to use").font = Font(name=FONT, bold=True, size=11)
use = [
    "Jobs tab is sorted by score. Filter Fit Band or Source with the header dropdowns.",
    "Click 'Open CV' to jump to that job's tailored CV; 'Back' returns you.",
    "Update the Status column to 'Applied' as you go; the Applied count above updates automatically.",
    "Tailored CVs only use claims from your resume. Gaps column lists what the posting wants that your CV does not show; do not add those unless true.",
    "LinkedIn rows marked 'Card only' were scored from the title, company and location; open the job before relying on the score.",
]
for i, t in enumerate(use, start=r1 + 1):
    x = sm.cell(row=i, column=1, value="- " + t)
    x.font = B
    sm.merge_cells(start_row=i, start_column=1, end_row=i, end_column=3)

out = os.path.join(HERE, f"Job_Matches_{datetime.date.today():%Y-%m-%d}.xlsx")
wb.save(out)
print(out)
print("stored in postgres:", db.ingest(rows))
