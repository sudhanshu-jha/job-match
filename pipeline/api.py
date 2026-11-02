"""FastAPI app: serves the jobs stored in Postgres, tracks application status, runs scrapes, hosts the React UI
and the Job Match agent (/api/agent, needs ANTHROPIC_API_KEY in pipeline/.env).

    venv/bin/uvicorn api:app --reload --port 8000      # from pipeline/
    open http://localhost:8000                         # needs `npm run build` in ../web once
"""
import datetime, os, signal, subprocess, sys, threading
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import db  # noqa: E402

_lock = threading.Lock()

app = FastAPI(title="Job Match")
db.init()


class StatusIn(BaseModel):
    status: Literal[db.STATUSES]


@app.get("/api/jobs")
def jobs():
    return db.all_jobs()


@app.get("/api/scans")
def scans():
    return db.scans()


@app.patch("/api/jobs/{src}/{jid}/status")
def set_status(src: str, jid: str, body: StatusIn):
    if not db.set_status(f"{src}:{jid}", body.status):
        raise HTTPException(404, "unknown job")
    return {"key": f"{src}:{jid}", "status": body.status}


# ---------------- scrape runner: one job_scan.py per source, Naukri and LinkedIn may run in parallel ----------------
SRC = ("naukri", "linkedin")
RUNS = {s: {"proc": None, "lines": [], "started": None, "finished": None, "code": None, "last": None} for s in SRC}
_now = lambda: datetime.datetime.now().strftime("%H:%M:%S")


class ScrapeIn(BaseModel):
    source: Literal["naukri", "linkedin", "both"] = "both"
    limit: int = Field(0, ge=0, le=500)  # 0 = no limit
    headless: bool = True


def _pump(src):
    r = RUNS[src]; proc = r["proc"]
    for line in proc.stdout:
        r["lines"].append(line.rstrip("\n"))
    proc.wait()
    if proc.returncode == 0:
        r["last"] = _now()
    r.update(code=proc.returncode, finished=_now(), proc=None)


def _start(src, limit, headless):
    cmd = [sys.executable, "-u", os.path.join(HERE, "job_scan.py"), "--only", src]
    if limit:
        cmd += ["--limit", str(limit)]
    if headless:
        cmd.append("--headless")
    r = RUNS[src]
    r["proc"] = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    r.update(started=_now(), finished=None, code=None, lines=r["lines"] + [f"[{_now()}] $ python3 job_scan.py {' '.join(cmd[3:])}"])
    threading.Thread(target=_pump, args=(src,), daemon=True).start()


@app.get("/api/scrape")
def scrape_status():
    return {s: {k: v for k, v in r.items() if k != "proc"} | {"running": r["proc"] is not None} for s, r in RUNS.items()}


@app.post("/api/scrape", status_code=202)
def start_scrape(body: ScrapeIn):
    wanted = SRC if body.source == "both" else (body.source,)
    with _lock:
        busy = [s for s in wanted if RUNS[s]["proc"]]
        if busy:
            raise HTTPException(409, f"already running: {', '.join(busy)}")
        for s in wanted:
            _start(s, body.limit, body.headless)
    return scrape_status()


@app.post("/api/scrape/stop")
def stop_scrape(source: Literal["naukri", "linkedin", "both"] = "both"):
    """SIGTERM the run's whole process group; _pump then records the exit. Resumes from .scan_cache next run."""
    with _lock:
        for s in SRC if source == "both" else (source,):
            p = RUNS[s]["proc"]
            if p:
                RUNS[s]["lines"].append(f"[{_now()}] stopped by user")
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:  # exited between check and kill
                    pass
    return scrape_status()


@app.delete("/api/scrape/log")
def clear_log():
    for r in RUNS.values():
        if not r["proc"]:
            r["lines"] = []
    return scrape_status()


# ---------------- agent: Claude with tools over the job store and the scrape runner ----------------
def _agent_start(source, limit):
    try:
        return start_scrape(ScrapeIn(source=source, limit=limit))
    except HTTPException as e:
        raise RuntimeError(e.detail) from None


from agent import make_router  # noqa: E402
app.include_router(make_router(scrape_status=scrape_status, start_scrape=_agent_start))

DIST = os.path.join(OUT_DIR, "web", "dist")
if os.path.isdir(DIST):
    app.mount("/", StaticFiles(directory=DIST, html=True), name="ui")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api:app", port=8000, reload=True)
