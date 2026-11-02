"""Postgres store for scored jobs. One table; status lives on the row.

    DATABASE_URL=postgresql:///jobmatch   (default: local socket, current user)
"""
import datetime, json, os

import psycopg
from psycopg.rows import dict_row

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".scan_cache")
DSN = os.environ.get("DATABASE_URL", "postgresql:///jobmatch")
STATUSES = ("Not applied", "Applied", "Interview", "Rejected", "Skipped")
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  key        text PRIMARY KEY,            -- 'Naukri:211026025663'
  src        text NOT NULL,
  id         text NOT NULL,
  scan       date NOT NULL,
  score      int  NOT NULL,
  title      text NOT NULL,
  company    text NOT NULL,
  loc        text, exp text, sal text, age text, also text, url text,
  family     text,
  hits       text[] NOT NULL DEFAULT '{}',
  gaps       text[] NOT NULL DEFAULT '{}',
  notes      text[] NOT NULL DEFAULT '{}',
  cv         text, headline text, skills text, jd text,
  status     text NOT NULL DEFAULT 'Not applied',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS jobs_score_idx ON jobs (score DESC, scan);
"""
COLS = ("key", "src", "id", "scan", "score", "title", "company", "loc", "exp", "sal", "age", "also", "url",
        "family", "hits", "gaps", "notes", "cv", "headline", "skills", "jd", "status")


def connect():
    return psycopg.connect(DSN, row_factory=dict_row)


def init():
    with connect() as c:
        c.execute(SCHEMA)


def seen_keys():
    with connect() as c:
        return {r["key"] for r in c.execute("SELECT key FROM jobs")}


def _cache(name, day):
    p = os.path.join(CACHE, f"{name}_{day}.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def job_descriptions(day):
    """id -> full JD text (or search-card snippet) from that day's scan caches."""
    jd = dict(_cache("linkedin_jdtext", day))
    jd.update(_cache("naukri_jd", day))
    for jid, j in _cache("naukri", day).items():
        if jid not in jd and j.get("snip"):
            jd[jid] = "[Search-card snippet only; open the job for the full description]\n\n" + j["snip"]
    return jd


def ingest(rows, day=None):
    """Insert build.py's scored rows; a key already stored is left alone (its status included)."""
    day = day or datetime.date.today().isoformat()
    jd = job_descriptions(day)
    recs = []
    for r in rows:
        rec = {k: r.get(k) for k in COLS}
        rec.update(key=f'{r["src"]}:{r["id"]}', scan=day, jd=r.get("jd") or jd.get(r["id"], ""),
                   status="Applied" if r.get("applied") else r.get("status") or "Not applied")
        recs.append(rec)
    sql = f"INSERT INTO jobs ({', '.join(COLS)}) VALUES ({', '.join('%(' + c + ')s' for c in COLS)}) ON CONFLICT (key) DO NOTHING"
    with connect() as c:
        c.cursor().executemany(sql, recs)
    return len(recs)


def all_jobs():
    with connect() as c:
        return c.execute("SELECT * FROM jobs ORDER BY score DESC, scan DESC, created_at").fetchall()


def scans():
    with connect() as c:
        return [r["scan"] for r in c.execute("SELECT DISTINCT scan FROM jobs ORDER BY scan DESC")]


def set_status(key, status):
    with connect() as c:
        return c.execute("UPDATE jobs SET status = %s WHERE key = %s RETURNING key", (status, key)).fetchone()


if __name__ == "__main__":  # self-check against a throwaway row
    init()
    k = "Test:0"
    with connect() as c:
        c.execute("DELETE FROM jobs WHERE key = %s", (k,))
    n = ingest([{"src": "Test", "id": "0", "score": 1, "title": "t", "company": "c", "hits": ["python"], "gaps": [], "notes": [], "applied": True}])
    assert n == 1 and k in seen_keys()
    assert set_status(k, "Interview")["key"] == k
    row = next(j for j in all_jobs() if j["key"] == k)
    assert row["status"] == "Interview" and row["hits"] == ["python"], row
    ingest([{"src": "Test", "id": "0", "score": 99, "title": "x", "company": "y", "hits": [], "gaps": [], "notes": []}])
    assert next(j for j in all_jobs() if j["key"] == k)["score"] == 1, "re-ingest must not overwrite"
    with connect() as c:
        c.execute("DELETE FROM jobs WHERE key = %s", (k,))
    print("db ok")
