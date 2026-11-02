"""Job Match agent: Claude with tools over your scored jobs, resume and scrape runner.

Mounted by api.py at /api/agent. Needs ANTHROPIC_API_KEY (env or pipeline/.env).
Optional: JOBMATCH_AGENT_MODEL (default claude-sonnet-5-5), JOBMATCH_AGENT_MAX_STEPS (default 10).

The client keeps the conversation and sends it back each turn; the server is stateless.
Responses stream as Server-Sent Events:
    text        {"delta": str}
    tool_start  {"id", "name", "input"}
    tool_end    {"id", "name", "ok", "summary", "jobs"?}
    done        {"messages": [...], "usage": {...}}
    error       {"message": str}
"""
import json, os, re, sys
from collections import Counter
from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, ".env"))
except ImportError:
    pass

import db  # noqa: E402
import score as resume  # noqa: E402  (resume evidence + scoring live in score.py)

MODEL = os.environ.get("JOBMATCH_AGENT_MODEL", "claude-sonnet-5-5")
MAX_STEPS = int(os.environ.get("JOBMATCH_AGENT_MAX_STEPS", "10"))
BANDS = {"Strong": (75, 101), "Good": (60, 75), "Stretch": (45, 60), "Weak": (0, 45)}


def band(s):
    return next(b for b, (lo, hi) in BANDS.items() if lo <= s < hi)


band_of = band


SYSTEM = """You are the Job Match agent for Sudhanshu Shekhar Jha: a senior backend engineer and tech lead \
(~10 years, Python/FastAPI/Django/PostgreSQL/Kafka/AWS, 6+ years leading teams) based in New Delhi who wants \
remote-India or Delhi NCR roles. You work over his local job pipeline: jobs scraped daily from LinkedIn and \
Naukri, scored 0-100 (Strong 75+, Good 60-74, Stretch 45-59, Weak <45), each with a tailored CV and an \
application status.

How to work:
- Use tools for every fact about jobs, scores, statuses and scrapes. Never guess a job's details.
- Refer to jobs by title + company, and include their key (e.g. `Naukri:261026916070`) when useful.
- When you recommend jobs, prefer Strong/Good, remote or Delhi NCR, and say why in one line each.
- CVs, cover notes and recruiter messages may only use claims from `get_resume`. Never invent employers, \
numbers, skills or years. If a job asks for something not on the resume (e.g. Java, Kubernetes), say it is a gap \
rather than papering over it.
- You can change a job's status when he asks. You can start a scrape when he asks; scrapes are read-only and \
never apply to jobs. You never apply to jobs, message recruiters or submit forms.
- Be concise. Use short markdown: bullets, bold for the key point, tables only for comparisons of 3+ jobs.
"""

TOOLS = [
    {
        "name": "search_jobs",
        "description": "Search stored jobs. All filters optional. Returns compact rows sorted by score (desc) unless sort='recent'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Free text matched against title, company, location, skills and matched keywords."},
                "band": {"type": "string", "enum": list(BANDS)},
                "min_score": {"type": "integer", "minimum": 0, "maximum": 100},
                "status": {"type": "string", "enum": list(db.STATUSES)},
                "source": {"type": "string", "enum": ["Naukri", "LinkedIn"]},
                "location": {"type": "string", "enum": ["remote", "ncr", "remote_or_ncr"], "description": "remote = posting says remote; ncr = Delhi/Noida/Gurugram/Faridabad/Ghaziabad."},
                "scan": {"type": "string", "description": "Scan date YYYY-MM-DD, or 'latest'."},
                "sort": {"type": "string", "enum": ["score", "recent"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
        },
    },
    {
        "name": "get_job",
        "description": "Full details for one job: score breakdown inputs (matched keywords, gaps, notes), description, tailored CV, status, link.",
        "input_schema": {"type": "object", "properties": {"key": {"type": "string", "description": "Job key like 'Naukri:261026916070'."}}, "required": ["key"]},
    },
    {
        "name": "pipeline_stats",
        "description": "Counts of stored jobs by band, source, status and scan date, plus the latest scan date.",
        "input_schema": {"type": "object", "properties": {"scan": {"type": "string", "description": "Optional scan date or 'latest'."}}},
    },
    {
        "name": "update_status",
        "description": "Set a job's application status. Only when the user asks.",
        "input_schema": {
            "type": "object",
            "properties": {"key": {"type": "string"}, "status": {"type": "string", "enum": list(db.STATUSES)}},
            "required": ["key", "status"],
        },
    },
    {
        "name": "get_resume",
        "description": "Sudhanshu's resume evidence: summaries, roles with dates, every allowed achievement bullet, skills. The only source of claims for CVs and messages.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "scrape_status",
        "description": "State of the Naukri and LinkedIn scrapers: running or not, last run, exit code, last log lines.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "start_scrape",
        "description": "Start a headless read-only scrape (last 24h, 20 target titles). Only when the user asks. New jobs land in the store when it finishes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["naukri", "linkedin", "both"]},
                "limit": {"type": "integer", "minimum": 0, "maximum": 500, "description": "Max jobs per source, 0 = no limit."},
            },
            "required": ["source"],
        },
    },
]
TOOLS[-1]["cache_control"] = {"type": "ephemeral"}  # cache system + tools across turns

NCR = re.compile(r"delhi|noida|gurgaon|gurugram|ncr|faridabad|ghaziabad", re.I)


def _card(j):
    return {k: j.get(k) for k in ("key", "src", "id", "score", "title", "company", "loc", "exp", "sal", "status", "url", "scan", "family")} | {"band": band(j["score"])}


def _latest(jobs):
    return max((j["scan"] for j in jobs), default=None)


def _scan(jobs, scan):
    return _latest(jobs) if scan == "latest" else scan


class Tools:
    """Tool implementations. Scrape hooks come from api.py so the agent shares its runner."""

    def __init__(self, scrape_status: Callable[[], dict] | None = None, start_scrape: Callable[[str, int], dict] | None = None):
        self._status, self._start = scrape_status, start_scrape

    def run(self, name, args) -> tuple[Any, str, list | None]:
        """Returns (result for the model, one-line summary for the UI, job cards for the UI or None)."""
        fn = getattr(self, "t_" + name, None)
        if not fn:
            raise ValueError(f"unknown tool {name}")
        return fn(**(args or {}))

    @staticmethod
    def _jobs():
        rows = db.all_jobs()
        for j in rows:
            j["scan"] = str(j["scan"])
            j.pop("created_at", None)
        return rows

    def t_search_jobs(self, query="", band=None, min_score=None, status=None, source=None, location=None, scan=None, sort="score", limit=10):
        jobs = self._jobs()
        scan = _scan(jobs, scan) if scan else None
        q = (query or "").lower().split()
        out = []
        for j in jobs:
            hay = " ".join([j["title"], j["company"], j.get("loc") or "", j.get("skills") or "", " ".join(j.get("hits") or [])]).lower()
            loc = (j.get("loc") or "") + " " + j["title"]
            if q and not all(w in hay for w in q): continue
            if band and band_of(j["score"]) != band: continue
            if min_score is not None and j["score"] < min_score: continue
            if status and j["status"] != status: continue
            if source and j["src"] != source: continue
            if scan and j["scan"] != scan: continue
            remote, ncr = bool(re.search(r"remote", loc, re.I)), bool(NCR.search(loc))
            if location == "remote" and not remote: continue
            if location == "ncr" and not ncr: continue
            if location == "remote_or_ncr" and not (remote or ncr): continue
            out.append(j)
        out.sort(key=(lambda j: (j["scan"], j["score"])) if sort == "recent" else (lambda j: (j["score"], j["scan"])), reverse=True)
        total, out = len(out), out[: max(1, min(int(limit or 10), 50))]
        cards = [_card(j) for j in out]
        rows = [c | {"hits": j.get("hits", [])[:6], "gaps": j.get("gaps", [])[:5]} for c, j in zip(cards, out)]
        return {"total_matches": total, "returned": len(rows), "jobs": rows}, f"{total} match{'es' if total != 1 else ''}", cards

    def t_get_job(self, key):
        j = next((x for x in self._jobs() if x["key"] == key), None)
        if not j:
            raise ValueError(f"no job with key {key!r}; use search_jobs to find keys")
        jd = (j.get("jd") or "")
        res = {k: v for k, v in j.items() if k not in ("jd",)} | {"band": band(j["score"]), "jd": jd[:7000] + (" …[truncated]" if len(jd) > 7000 else "")}
        return res, f"{j['title']} · {j['company']}", [_card(j)]

    def t_pipeline_stats(self, scan=None):
        jobs = self._jobs()
        latest = _latest(jobs)
        if scan:
            s = _scan(jobs, scan)
            jobs = [j for j in jobs if j["scan"] == s]
        res = {
            "total": len(jobs), "latest_scan": latest,
            "by_band": dict(Counter(band(j["score"]) for j in jobs)),
            "by_source": dict(Counter(j["src"] for j in jobs)),
            "by_status": dict(Counter(j["status"] for j in jobs)),
            "by_scan": dict(sorted(Counter(j["scan"] for j in jobs).items(), reverse=True)[:10]),
        }
        return res, f"{len(jobs)} jobs", None

    def t_update_status(self, key, status):
        if status not in db.STATUSES:
            raise ValueError(f"status must be one of {db.STATUSES}")
        if not db.set_status(key, status):
            raise ValueError(f"no job with key {key!r}")
        return {"key": key, "status": status}, f"{key} → {status}", None

    def t_get_resume(self):
        roles = {r: f"{name} ({dates})" for r, name, dates in resume.ROLES}
        res = {
            "name": "Sudhanshu Shekhar Jha", "location": "New Delhi, India (Remote / Delhi NCR)",
            "summaries": resume.SUMMARY, "roles": [f"{n} | {d}" for _, n, d in resume.ROLES],
            "bullets": [{"role": roles[r], "text": t} for r, _, _, t in resume.BANK],
            "skills": sorted(set(resume.DISPLAY.values())),
            "education": "B.Tech, Electronics & Communication, ITER Bhubaneswar, 2010-2014",
            "achievements": "Shooting Star of the Month, Careers360 (2021); Silver Award for Best Team and Best Team Business Award, Samsung (2016)",
        }
        return res, f"{len(res['bullets'])} resume bullets", None

    def t_scrape_status(self):
        if not self._status:
            raise ValueError("scrape runner not available")
        st = self._status()
        res = {s: {k: v for k, v in r.items() if k != "lines"} | {"log_tail": r.get("lines", [])[-8:]} for s, r in st.items()}
        running = [s for s, r in st.items() if r.get("running")]
        return res, ("running: " + ", ".join(running)) if running else "idle", None

    def t_start_scrape(self, source, limit=0):
        if not self._start:
            raise ValueError("scrape runner not available")
        st = self._start(source, int(limit or 0))
        return {s: {k: v for k, v in r.items() if k != "lines"} for s, r in st.items()}, f"started {source}", None


# ---------------- loop ----------------
def _sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _blocks(content):
    """SDK content blocks -> plain dicts we can send back to the client and on to the API."""
    out = []
    for b in content:
        d = b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else dict(b)
        if d.get("type") == "text":
            d = {"type": "text", "text": d["text"]}
        elif d.get("type") == "tool_use":
            d = {"type": "tool_use", "id": d["id"], "name": d["name"], "input": d.get("input") or {}}
        out.append(d)
    return out


def run_turn(client, tools: Tools, messages: list, model: str = MODEL, max_steps: int = MAX_STEPS):
    """Generator of SSE strings. Runs Claude <-> tools until the model stops calling tools."""
    usage = Counter()
    try:
        for _ in range(max_steps):
            with client.messages.stream(
                model=model, max_tokens=4096, tools=TOOLS, messages=messages,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            ) as stream:
                for ev in stream:
                    if ev.type == "text":
                        yield _sse("text", {"delta": ev.text})
                final = stream.get_final_message()
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                usage[k] += getattr(final.usage, k, 0) or 0
            content = _blocks(final.content)
            messages = messages + [{"role": "assistant", "content": content}]
            calls = [b for b in content if b["type"] == "tool_use"]
            if final.stop_reason != "tool_use" or not calls:
                break
            results = []
            for c in calls:
                yield _sse("tool_start", {"id": c["id"], "name": c["name"], "input": c["input"]})
                try:
                    res, summary, cards = tools.run(c["name"], c["input"])
                    results.append({"type": "tool_result", "tool_use_id": c["id"], "content": json.dumps(res, default=str)})
                    yield _sse("tool_end", {"id": c["id"], "name": c["name"], "ok": True, "summary": summary, "jobs": cards})
                except Exception as e:  # tool errors go back to the model, which can recover
                    results.append({"type": "tool_result", "tool_use_id": c["id"], "content": f"Error: {e}", "is_error": True})
                    yield _sse("tool_end", {"id": c["id"], "name": c["name"], "ok": False, "summary": str(e)})
            messages = messages + [{"role": "user", "content": results}]
        else:
            yield _sse("text", {"delta": "\n\n_Stopped after the maximum number of tool steps._"})
        yield _sse("done", {"messages": messages, "usage": dict(usage), "model": model})
    except Exception as e:
        yield _sse("error", {"message": f"{type(e).__name__}: {e}"})


# ---------------- HTTP ----------------
class ChatIn(BaseModel):
    messages: list[dict] = Field(default_factory=list, description="Conversation so far, as returned in the last 'done' event.")
    text: str = Field(..., min_length=1, max_length=8000)


def make_router(scrape_status=None, start_scrape=None, client_factory=None):
    router = APIRouter(prefix="/api/agent")
    tools = Tools(scrape_status, start_scrape)

    def client():
        if client_factory:
            return client_factory()
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise HTTPException(503, "ANTHROPIC_API_KEY is not set. Add it to pipeline/.env and restart the API.")
        import anthropic
        return anthropic.Anthropic()

    @router.get("/health")
    def health():
        return {"configured": bool(client_factory or os.environ.get("ANTHROPIC_API_KEY")), "model": MODEL, "tools": [t["name"] for t in TOOLS]}

    @router.post("/chat")
    def chat(body: ChatIn):
        c = client()
        msgs = body.messages + [{"role": "user", "content": body.text}]
        return StreamingResponse(run_turn(c, tools, msgs), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return router
