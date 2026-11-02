"""Score job listings against Sudhanshu's resume and build tailored CV content."""
import json, re, sys

# ---- Resume evidence (only what is on the CV) ----
SKILLS = {
    # skill: weight
    "python": 10, "fastapi": 8, "django": 8, "flask": 4, "pyramid": 2,
    "postgresql": 6, "postgres": 6, "mysql": 4, "mongodb": 4, "elasticsearch": 3, "redis": 4,
    "kafka": 6, "graphql": 5, "rest": 1, "api": 1, "microservices": 5,
    "aws": 6, "lambda": 4, "s3": 3, "sqs": 3, "sns": 3, "eventbridge": 3, "ec2": 2, "rds": 2,
    "docker": 5, "ci/cd": 4, "cicd": 4, "event-driven": 4, "event driven": 4, "serverless": 4,
    "domain-driven": 4, "ddd": 4, "observability": 4, "monitoring": 3, "logging": 2,
    "typescript": 3, "nest": 3, "nestjs": 3, "react": 2, "pandas": 3, "sql": 2,
    "llm": 5, "genai": 4, "gen ai": 4, "speech": 2, "hipaa": 2, "langchain": 3, "rag": 3,
    "scrum": 2, "agile": 2, "mentor": 3, "team lead": 4, "leadership": 4, "architecture": 4,
    "system design": 4, "scalab": 3, "backend": 3, "back-end": 3, "back end": 3,
}
# Skills the posting may require that are NOT on the resume
GAPS = ["java", "spring", "golang", "go ", " go,", "node.js", "nodejs", ".net", "c#", "kubernetes", "k8s",
        "terraform", "gcp", "azure", "vector database", "pinecone", "airflow", "spark",
        "scala", "rust", "ruby", "php", "angular", "kotlin", "c++", "snowflake", "dbt", "pyspark"]

OFF_TARGET = re.compile(r"\b(java developer|java spring|devops engineer|sre|data scientist|qa|test|frontend|front end|"
                        r"android|ios|salesforce|sap|mainframe|php|golang developer|network|security analyst|"
                        r"support engineer|intern|fresher|trainee|computer vision|code quality|mobile|siem|soc)\b|\.net", re.I)

FAMILIES = [
    ("EM", re.compile(r"engineering manager|manager|head of|director|\bcto\b|chief technology", re.I)),
    ("Principal/Staff", re.compile(r"principal|staff|architect", re.I)),
    ("Lead", re.compile(r"\blead\b|tech lead|technical lead|team lead", re.I)),
    ("AI", re.compile(r"\bai\b|genai|gen ai|llm|ml engineer|agentic", re.I)),
    ("Platform", re.compile(r"platform|infrastructure|data pipeline|data engineer", re.I)),
    ("Senior IC", re.compile(r"senior|sr\.?|sde[- ]?(iii|3)|backend|python", re.I)),
]

def family(title):
    for name, rx in FAMILIES:
        if rx.search(title):
            return name
    return "Other"

def parse_years(text):
    m = re.search(r"(\d{1,2})\s*[-–to]+\s*(\d{1,2})\s*Yrs", text or "", re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d{1,2})\+?\s*(?:yrs|years)", text or "", re.I)
    if m:
        return int(m.group(1)), None
    return None, None

def score(job):
    title = job["title"]
    blob = " ".join([title, job.get("skills", ""), job.get("jd", ""), job.get("extra", "")]).lower()
    notes, gaps = [], []

    # Title fit (0-40)
    fam = family(title)
    title_pts = {"Senior IC": 34, "Lead": 38, "EM": 34, "Principal/Staff": 28, "AI": 30, "Platform": 24, "Other": 12}[fam]
    if re.search(r"python|backend|back-end|back end|django|fastapi", title, re.I):
        title_pts += 6
    if OFF_TARGET.search(title):
        title_pts = 5
    title_pts = min(title_pts, 40)

    # Skill overlap (0-40) - word-boundary matches so "rest" != "interest", "rag" != "storage"
    def has(k):
        if k.endswith("scalab"):
            return k in blob
        return re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", blob) is not None
    hit = [k for k in SKILLS if has(k)]
    skill_pts = min(35, sum(SKILLS[k] for k in hit) * 0.6)
    card_only = not job.get("skills") and not job.get("jd")
    if card_only:
        # LinkedIn card: no skill list visible, so use a neutral prior based on the title only
        skill_pts = 16 if re.search(r"python|backend|back-end|back end|django|fastapi", title, re.I) else 12
        notes.append("Card only - open the job to confirm stack")
    elif not any(k in hit for k in ("python", "django", "fastapi", "flask")):
        if fam in ("EM", "Lead"):
            notes.append("stack not stated - confirm language")
        else:
            skill_pts -= 10
            gaps.append("Python not listed")
    fullstack = bool(re.search(r"full ?stack", title, re.I))
    if fullstack:
        gaps.append("frontend-heavy (full stack)")

    # Gap penalty
    for g in GAPS:
        k = g.strip(" ,")
        if re.search(r"(?<![a-z0-9.])" + re.escape(k) + r"(?![a-z0-9])", blob):
            gaps.append("golang" if k == "go" else k)
    gap_pen = min(15, 4 * len(set(gaps)))

    if job.get("etype") in ("Contract", "Part-time", "Other"):
        notes.append(job["etype"])
    if job.get("level") in ("Entry level", "Associate"):
        gaps.append(f"posted as {job['level']}")
    # Experience fit (0-10)
    lo, hi = parse_years(job.get("exp", "")) if job.get("exp") else parse_years(job.get("jd", ""))
    exp_pts = 8
    if lo is not None:
        if lo >= 13:
            exp_pts = 2; gaps.append(f"needs {lo}+ yrs")
        elif lo >= 12:
            exp_pts = 4; gaps.append(f"needs {lo}+ yrs")
        elif hi is None and lo <= 4:
            exp_pts = 2; gaps.append(f"junior band (min {lo} yrs)")
        elif hi is None and lo <= 5:
            exp_pts = 4; gaps.append(f"mid-level band (min {lo} yrs)")
        elif hi is not None and hi < 6:
            exp_pts = 2; gaps.append("junior band")
        elif hi is not None and hi < 9:
            exp_pts = 3; gaps.append(f"below your level (max {hi} yrs)")
        else:
            exp_pts = 10

    # Location / mode (0-10)
    loc = (job.get("loc", "") + " " + job.get("mode", "") + (" remote" if re.search(r"\bremote\b", title, re.I) else "")).lower()
    if "remote" in loc:
        loc_pts = 10
    elif any(c in loc for c in ["delhi", "noida", "gurgaon", "gurugram", "ncr", "faridabad", "ghaziabad"]):
        loc_pts = 9
    elif loc.strip() in ("india", ""):
        loc_pts = 5; notes.append("location unspecified - confirm remote")
    else:
        loc_pts = -4; gaps.append("not remote / not NCR")

    total = title_pts + skill_pts + exp_pts + loc_pts - gap_pen
    if fullstack:
        total -= 8
    if job.get("etype") in ("Contract", "Part-time") or re.search(r"freelance|contract", title, re.I):
        total -= 6
        if "Contract" not in notes: notes.append("Contract / freelance")
    if job.get("level") in ("Entry level", "Associate"):
        total = min(total, 55)
    if loc_pts < 0:
        total = min(total, 55)
    total = round(max(0, min(100, total)))
    return total, fam, sorted(set(h for h in hit if len(h) > 2), key=lambda k: -SKILLS[k])[:12], sorted(set(gaps)), notes


# ---- Tailored CV building blocks (all text from the resume) ----
SUMMARY = {
    "IC": ("Senior backend engineer with 10 years building and scaling Python services in Django, FastAPI, "
           "PostgreSQL and Kafka. Shipped APIs to 100,000+ monthly users on high-traffic product platforms. "
           "Recent work includes domain-driven modernization of legacy systems, event-driven and serverless "
           "pipelines, federated GraphQL and LLM-backed services."),
    "LEAD": ("Backend engineering leader with 10 years building Python services and 6+ years leading engineering "
             "teams, including a 10-engineer backend team at Careers360. Led incremental modernization of legacy "
             "systems using Domain-Driven Design, shipped APIs to 100,000+ monthly users and built event-driven "
             "and serverless pipelines. Hands-on in federated GraphQL and LLM-backed services."),
    "AI": ("Backend engineer with 10 years in Python (FastAPI, Django, PostgreSQL) and production LLM work: "
           "architected an LLM-powered speech-to-text service with HIPAA-compliant FastAPI endpoints and a "
           "high-throughput audio ingestion pipeline. Also integrated AI-driven spam filtering into Q&A "
           "applications at Careers360, with 6+ years of team leadership."),
    "PLATFORM": ("Backend and platform engineer with 10 years in software and 7 on AWS. Designed serverless pipelines "
                 "(S3, Lambda, EventBridge, SNS), scaled core systems on Kafka, built CI/CD and Dockerized "
                 "deployments, and implemented application-wide observability with centralized logging and monitoring."),
}

ROLES = [
    ("jsq", "Technical Lead, JSQ Technologies India (Juniper Square)", "Dec 2025 - Jun 2026"),
    ("codvo", "Senior Backend Lead II, Codvo", "May 2025 - Aug 2025"),
    ("ics", "Technical Lead, Infinite Computer Solutions", "Sept 2024 - May 2025"),
    ("c360", "Tech Lead Backend, Pathfinder Publishing (Careers360)", "Mar 2021 - Sept 2024"),
    ("gran", "Software Engineer, Granalyze Technologies", "Apr 2019 - Dec 2020"),
    ("bigdrop", "Software Engineer, Big Drop", "May 2018 - Mar 2019"),
    ("samsung", "Engineer, Samsung India Electronics", "Mar 2015 - Sept 2017"),
]
# (role, tags, posting keywords that make it more relevant, text) - every line is from the resume
BANK = [
    ("jsq", {"architecture"}, {"architecture", "system design", "microservices", "scalab", "legacy", "ddd", "domain"},
     "Drove end-to-end modernization of a legacy application using an incremental refactoring strategy and Domain-Driven Design to define a scalable, modular architecture."),
    ("jsq", {"graphql", "fullstack"}, {"graphql", "typescript", "react", "full stack", "fullstack", "api"},
     "Built and maintained TypeScript/React features against a federated GraphQL API, including typed client codegen, schema contract alignment and query-level performance fixes across the full request path."),
    ("jsq", {"observability", "platform"}, {"observability", "monitoring", "reliab", "logging", "sre", "platform"},
     "Implemented application-wide observability with centralized logging and monitoring, giving the team real-time troubleshooting visibility."),
    ("codvo", {"ai"}, {"llm", "genai", "ai", "fastapi", "hipaa", "health", "speech"},
     "Architected and deployed a scalable LLM-powered speech-to-text service with HIPAA-compliant FastAPI endpoints for handling sensitive audio data."),
    ("codvo", {"ai", "data", "scale"}, {"pipeline", "data", "throughput", "latency", "ingestion", "streaming"},
     "Built a high-throughput ingestion pipeline for low-latency processing of large audio datasets under concurrent load."),
    ("codvo", {"devops", "platform"}, {"docker", "microservices", "container", "kubernetes"},
     "Containerized services with Docker within a microservice architecture."),
    ("ics", {"leadership"}, {"lead", "manager", "scrum", "agile", "team", "leadership", "delivery"},
     "Led a 4-member engineering team as Scrum facilitator, removing blockers and keeping delivery on schedule."),
    ("ics", {"serverless", "platform", "data"}, {"aws", "lambda", "serverless", "event", "sqs", "sns", "s3", "eventbridge", "pipeline"},
     "Designed and deployed a serverless reporting architecture: S3 events trigger Lambda for ingestion, EventBridge schedules report generation and SNS handles stakeholder distribution."),
    ("ics", {"data"}, {"pandas", "mongodb", "report", "automation", "data", "etl"},
     "Built dynamic Pandas-based reports over real-time MongoDB data, cutting manual reporting effort by more than 80% while optimizing for cost and reliability."),
    ("c360", {"leadership"}, {"lead", "manager", "mentor", "team", "leadership", "head", "director", "cto"},
     "Managed a team of 10 developers, improving delivery velocity and code quality through hands-on mentorship and review standards."),
    ("c360", {"scale", "backend"}, {"api", "rest", "backend", "scale", "scalab", "python", "django", "fastapi"},
     "Developed API endpoints serving 100,000+ monthly users, contributing to a 15% increase in overall user engagement."),
    ("c360", {"scale", "data", "platform"}, {"kafka", "event", "queue", "streaming", "distributed", "data"},
     "Implemented Kafka to scale core systems, enabling efficient processing of large data volumes."),
    ("c360", {"backend", "architecture"}, {"python", "django", "fastapi", "nest", "typescript", "backend"},
     "Led backend development across web applications in Python (Django, FastAPI) and Nest.js/TypeScript for new domains."),
    ("c360", {"architecture", "performance"}, {"sql", "postgresql", "mysql", "performance", "optimi", "database", "legacy"},
     "Overhauled legacy source code, improving usability and performance by 50%; designed and optimized SQL queries to raise database performance."),
    ("c360", {"ai"}, {"ai", "ml", "llm", "genai", "nlp"},
     "Integrated AI-driven spam filters into Q&A applications, materially reducing spam and improving platform integrity."),
    ("c360", {"devops", "platform"}, {"ci/cd", "docker", "devops", "deploy", "release", "platform"},
     "Built CI/CD pipelines and Dockerized applications, shortening release cycles."),
    ("gran", {"fullstack", "backend"}, {"django", "react", "full stack", "fullstack", "python"},
     "Built Python/Django applications with React and led a team of 4 developers across multi-module projects."),
    ("gran", {"platform"}, {"aws", "cloud", "uptime", "infrastructure"},
     "Managed AWS infrastructure, improving uptime and supporting scalable deployments."),
    ("bigdrop", {"backend"}, {"django", "api", "python", "backend"},
     "Built and maintained high-performance Django APIs for end-to-end web applications."),
    ("samsung", {"data"}, {"python", "automation", "dashboard", "data"},
     "Automated repetitive engineering tasks in Python and built HTML/CSS/JS dashboards for data-driven decisions."),
]

DISPLAY = {
    "python": "Python", "fastapi": "FastAPI", "django": "Django", "flask": "Flask", "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL", "mysql": "MySQL", "mongodb": "MongoDB", "elasticsearch": "Elasticsearch", "redis": "Redis",
    "kafka": "Kafka", "graphql": "GraphQL (Federation)", "rest": "REST APIs", "api": "REST APIs", "microservices": "Microservices",
    "aws": "AWS", "lambda": "AWS Lambda", "sqs": "SQS", "sns": "SNS", "eventbridge": "EventBridge", "s3": "S3",
    "docker": "Docker", "ci/cd": "CI/CD", "event-driven": "Event-driven architecture", "event driven": "Event-driven architecture",
    "serverless": "Serverless", "domain-driven": "Domain-Driven Design", "ddd": "Domain-Driven Design",
    "observability": "Observability", "monitoring": "Monitoring", "typescript": "TypeScript", "nest": "Nest.js",
    "nestjs": "Nest.js", "react": "React", "pandas": "Pandas", "sql": "SQL optimization", "llm": "LLM integration",
    "genai": "GenAI", "gen ai": "GenAI", "langchain": "LangChain", "rag": "RAG", "scrum": "Scrum", "agile": "Agile",
    "mentor": "Mentoring", "team lead": "Team leadership", "leadership": "Team leadership", "architecture": "System architecture",
    "system design": "System design", "backend": "Backend engineering", "back-end": "Backend engineering",
    "back end": "Backend engineering", "hipaa": "HIPAA compliance",
}
CORE = ["python", "fastapi", "django", "postgresql", "kafka", "aws", "docker", "ci/cd", "microservices",
        "graphql", "domain-driven", "leadership"]

HEADLINES = {
    "EM": "Engineering Lead - Backend (Python) | Teams of up to 10",
    "Lead": "Technical Lead - Backend (Python)",
    "Principal/Staff": "Senior Backend Engineer & Technical Lead (Python)",
    "AI": "Senior Backend Engineer - Python & LLM Services",
    "Platform": "Senior Backend & Platform Engineer (Python, AWS)",
    "Senior IC": "Senior Backend Engineer (Python)",
    "Other": "Senior Backend Engineer (Python)",
}

PLAN = {
    "EM": ("LEAD", ["leadership", "architecture", "scale", "devops"]),
    "Lead": ("LEAD", ["leadership", "architecture", "backend", "scale"]),
    "Principal/Staff": ("LEAD", ["architecture", "scale", "performance", "leadership"]),
    "AI": ("AI", ["ai", "backend", "scale", "leadership"]),
    "Platform": ("PLATFORM", ["platform", "serverless", "data", "devops"]),
    "Senior IC": ("IC", ["backend", "scale", "architecture", "performance"]),
    "Other": ("IC", ["backend", "scale", "architecture"]),
}

def _has(blob, k):
    return re.search(r"(?<![a-z0-9])" + re.escape(k), blob) is not None

def tailored_cv(job, fam, hits):
    summ_key, order = PLAN[fam]
    blob = (job["title"] + " " + job.get("skills", "") + " " + job.get("jd", "")).lower()
    if re.search(r"full ?stack|react|angular|typescript", blob):
        order = ["fullstack"] + order
    weights = {t: w for t, w in zip(order, [12, 8, 6, 4, 3])}
    scored = []
    for i, (role, tags, kws, text) in enumerate(BANK):
        sc = max([weights.get(t, 0) for t in tags] + [0]) + 3 * sum(1 for k in kws if _has(blob, k))
        scored.append((sc, -i, role, text))
    # keep every recent role represented, then fill by relevance up to 11 bullets
    chosen = []
    for role in ("jsq", "codvo", "ics", "c360", "gran", "bigdrop", "samsung"):
        best = max((x for x in scored if x[2] == role), key=lambda x: (x[0], x[1]))
        chosen.append(best)
    for x in sorted(scored, reverse=True):
        if len(chosen) >= 11:
            break
        if x not in chosen and x[0] >= 6 and x[2] in ("jsq", "codvo", "ics", "c360"):
            chosen.append(x)
    headline = HEADLINES[fam]
    shown = []
    for h in list(hits) + CORE:
        d = DISPLAY.get(h)
        if d and d not in shown:
            shown.append(d)
    lines = [
        "SUDHANSHU SHEKHAR JHA",
        f"{headline} | New Delhi, India (Remote / Delhi NCR)",
        "jha.sudhanshu1991@gmail.com | +91 9971194422 | github.com/sudhanshu-jha",
        "",
        "SUMMARY",
        SUMMARY[summ_key],
        "",
        "KEY SKILLS",
        ", ".join(shown[:12]),
        "",
        "EXPERIENCE",
    ]
    for role, name, dates in ROLES:
        lines.append(f"{name} | {dates}")
        for sc, _, r, text in sorted((x for x in chosen if x[2] == role), reverse=True):
            lines.append(f"- {text}")
        lines.append("")
    lines += ["EDUCATION", "B.Tech, Electronics & Communication, Institute of Technical Education & Research, Bhubaneswar | 2010-2014",
              "", "ACHIEVEMENTS",
              "Shooting Star of the Month, Careers360 (2021); Silver Award for Best Team and Best Team Business Award, Samsung (2016)"]
    return "\n".join(lines), headline


if __name__ == "__main__":
    jobs = json.load(open(sys.argv[1]))
    out = []
    for j in jobs:
        s, fam, hits, gaps, notes = score(j)
        cv, headline = tailored_cv(j, fam, hits)
        out.append({**j, "score": s, "family": fam, "hits": hits, "gaps": gaps, "notes": notes,
                    "cv": cv, "headline": headline})
    json.dump(out, open(sys.argv[2], "w"), indent=1)
    print(len(out))
