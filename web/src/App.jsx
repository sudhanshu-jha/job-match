import { useEffect, useMemo, useRef, useState } from "react";
import Agent from "./Agent.jsx";
import Board from "./Board.jsx";

const STATUSES = ["Not applied", "Applied", "Interview", "Rejected", "Skipped"];
const BANDS = ["Strong", "Good", "Stretch", "Weak"];
const SOURCES = { naukri: { name: "Naukri", domain: "naukri.com" }, linkedin: { name: "LinkedIn", domain: "linkedin.com/jobs" } };
const band = (s) => (s >= 75 ? "Strong" : s >= 60 ? "Good" : s >= 45 ? "Stretch" : "Weak");
const api = (path, opts) => fetch(path, opts).then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(e.detail || r.statusText), () => Promise.reject(r.statusText))));

const route = () => (location.hash.startsWith("#/agent") ? "agent" : location.hash.startsWith("#/board") ? "board" : "dashboard");

export default function App() {
  const [view, setView] = useState(route);
  const [seed, setSeed] = useState(null);
  useEffect(() => { const f = () => setView(route()); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  const go = (v) => { location.hash = v === "dashboard" ? "#/" : `#/${v}`; setView(v); };
  const ask = (text) => { setSeed(text); go("agent"); };
  return (
    <>
      <nav className="appnav" aria-label="Main">
        <div className="brand"><span className="mark" aria-hidden="true">JM</span>Job Match</div>
        <div className="tabs" role="group">
          <button aria-pressed={view === "dashboard"} onClick={() => go("dashboard")}>Dashboard</button>
          <button aria-pressed={view === "board"} onClick={() => go("board")}>Board</button>
          <button aria-pressed={view === "agent"} onClick={() => go("agent")}>Agent</button>
        </div>
      </nav>
      {view === "agent"
        ? <Agent seed={seed} onSeedUsed={() => setSeed(null)} onOpenDashboard={() => go("dashboard")} />
        : view === "board" ? <Board /> : <Dashboard onAsk={ask} />}
    </>
  );
}

function Dashboard({ onAsk }) {
  const [jobs, setJobs] = useState([]);
  const idle = { running: false, lines: [], last: null, code: null, finished: null };
  const [run, setRun] = useState({ naukri: idle, linkedin: idle });
  const anyRunning = run.naukri.running || run.linkedin.running;
  const [error, setError] = useState("");
  const [cfg, setCfg] = useState({ naukri: { limit: 50, headless: true }, linkedin: { limit: 25, headless: true } });
  const [tab, setTab] = useState("all");
  const [f, setF] = useState({ q: "", band: "", status: "", scan: "" });
  const [open, setOpen] = useState(null);

  const loadJobs = () => api("/api/jobs").then(setJobs).catch((e) => setError("Could not load jobs: " + e));
  useEffect(() => { loadJobs(); api("/api/scrape").then(setRun).catch(() => {}); }, []);
  const prev = useRef(run);
  useEffect(() => {  // a source just finished: pick up its new jobs
    if (Object.keys(SOURCES).some((s) => prev.current[s].running && !run[s].running)) loadJobs();
    prev.current = run;
  }, [run]);
  useEffect(() => {
    if (!anyRunning) return;
    const t = setInterval(() => api("/api/scrape").then(setRun).catch(() => {}), 1000);
    return () => clearInterval(t);
  }, [anyRunning]);
  const command = (src) => `python3 job_scan.py --only ${src} --limit ${cfg[src].limit}${cfg[src].headless ? " --headless" : ""}`;
  const startScrape = (src) => {
    setError("");
    const post = (source) => api("/api/scrape", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source, limit: Number(cfg[source].limit) || 0, headless: cfg[source].headless }) });
    (src === "both" ? Promise.all(Object.keys(SOURCES).filter((k) => !run[k].running).map(post)).then((rs) => rs.at(-1)) : post(src))
      .then((r) => r && setRun(r)).catch((e) => setError(String(e)));
  };
  const stopScrape = (src) => api(`/api/scrape/stop?source=${src}`, { method: "POST" }).then(setRun).catch((e) => setError(String(e)));
  const clearLog = () => api("/api/scrape/log", { method: "DELETE" }).then(setRun).catch((e) => setError(String(e)));
  const setStatus = async (j, status) => {
    const prev = jobs;
    setJobs(jobs.map((x) => (x.key === j.key ? { ...x, status } : x)));
    try { await api(`/api/jobs/${j.src}/${j.id}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status }) }); }
    catch (e) { setError("Could not save status: " + e); setJobs(prev); }
  };

  const counts = { all: jobs.length, naukri: jobs.filter((j) => j.src === "Naukri").length, linkedin: jobs.filter((j) => j.src === "LinkedIn").length };
  const scans = useMemo(() => [...new Set(jobs.map((j) => j.scan))].sort().reverse(), [jobs]);
  const rows = useMemo(() => {
    const q = f.q.trim().toLowerCase();
    return jobs.filter((j) =>
      (tab === "all" || j.src.toLowerCase() === tab) &&
      (!q || [j.title, j.company, j.loc, j.skills, j.hits.join(" ")].join(" ").toLowerCase().includes(q)) &&
      (!f.band || band(j.score) === f.band) && (!f.status || j.status === f.status) && (!f.scan || j.scan === f.scan));
  }, [jobs, tab, f]);

  const exportCsv = () => {
    const cols = ["key", "scan", "score", "title", "company", "loc", "exp", "sal", "src", "family", "status", "url"];
    const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [[...cols, "band", "hits", "gaps"].join(",")].concat(rows.map((j) => [...cols.map((c) => j[c]), band(j.score), j.hits.join(" "), j.gaps.join(" ")].map(cell).join(",")));
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })), download: "job_matches.csv" });
    a.click(); URL.revokeObjectURL(a.href);
  };

  const lastScrape = Object.keys(SOURCES).filter((s) => run[s].last).map((s) => `${SOURCES[s].name} · ${run[s].last}`).join(", ") || (scans[0] ? `Scan ${scans[0]}` : "—");
  const runningNames = Object.keys(SOURCES).filter((s) => run[s].running).map((s) => SOURCES[s].name);

  return (
    <div className="wrap">
      <header className="top">
        <div>
          <div className="kicker">Job Match Pipeline</div>
          <h1>Job Scraper</h1>
          <div className="sub">Run a headless scrape per source with preset limits. Results land in the dashboard below.</div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span className={"pill" + (anyRunning ? " on" : "")}>{anyRunning ? `Running ${runningNames.join(" + ")}` : "Idle"}</span>
          <button className="btn" onClick={() => startScrape("both")} disabled={run.naukri.running && run.linkedin.running}>Scrape both in parallel</button>
          {anyRunning && <button className="btn" onClick={() => stopScrape("both")}>Stop all</button>}
          <button className="btn" onClick={clearLog} disabled={anyRunning}>Clear log</button>
        </div>
      </header>
      {error && <div className="card" style={{ padding: "10px 16px", color: "var(--red)", borderColor: "var(--red-bg)" }}>{error}</div>}

      <section className="sources" aria-label="Scrape sources">
        {Object.entries(SOURCES).map(([key, m]) => {
          const busy = run[key].running;
          return (
            <div key={key} className={"card src " + key}>
              <div className="head">
                <div><span className="ini" aria-hidden="true">{key === "linkedin" ? "in" : "N"}</span><div><h2>{m.name}</h2><div className="dom">{m.domain}</div></div></div>
                <span className="last">Last run: {run[key].last || "never"}</span>
              </div>
              <div className="fields">
                <label>Searches<span className="static">20 target titles</span></label>
                <label>Location<span className="static">Remote · Delhi NCR</span></label>
                <label>Max jobs<input type="number" min="0" max="500" value={cfg[key].limit} onChange={(e) => setCfg({ ...cfg, [key]: { ...cfg[key], limit: e.target.value } })} /></label>
                <label>Browser<select value={cfg[key].headless ? "1" : "0"} onChange={(e) => setCfg({ ...cfg, [key]: { ...cfg[key], headless: e.target.value === "1" } })}><option value="1">Headless</option><option value="0">Visible window</option></select></label>
              </div>
              <div className="cmd"><span>$ </span>{command(key)}</div>
              <button className={"run" + (busy ? " busy" : "")} onClick={() => (busy ? stopScrape(key) : startScrape(key))}>{busy ? `Scraping ${m.name}… · Stop` : `Scrape ${m.name}`}</button>
            </div>
          );
        })}
      </section>

      <section className="tiles" aria-label="Summary">
        <div className="card tile"><div className="k">Total jobs</div><div className="v">{counts.all}</div></div>
        <div className="card tile"><div className="k">From Naukri</div><div className="v blue">{counts.naukri}</div></div>
        <div className="card tile"><div className="k">From LinkedIn</div><div className="v orange">{counts.linkedin}</div></div>
        <div className="card tile"><div className="k">Strong / Good</div><div className="v green">{jobs.filter((j) => j.score >= 75).length} / {jobs.filter((j) => j.score >= 60 && j.score < 75).length}</div></div>
        <div className="card tile"><div className="k">Last scrape</div><div className="v sm">{lastScrape}</div></div>
      </section>

      <div className="split">
        <section className="card jobs" aria-label="Jobs">
          <div className="bar">
            <h2>Latest jobs</h2>
            <div className="tools">
              <div className="tabs" role="group" aria-label="Filter by source">
                {[["all", "All"], ["naukri", "Naukri"], ["linkedin", "LinkedIn"]].map(([id, l]) => <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>{l} ({counts[id]})</button>)}
              </div>
              <select aria-label="Fit band" value={f.band} onChange={(e) => setF({ ...f, band: e.target.value })}><option value="">All bands</option>{BANDS.map((b) => <option key={b}>{b}</option>)}</select>
              <select aria-label="Status" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">Any status</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
              <select aria-label="Scan date" value={f.scan} onChange={(e) => setF({ ...f, scan: e.target.value })}><option value="">All scans</option>{scans.map((s) => <option key={s}>{s}</option>)}</select>
              <label><span className="sr">Search jobs</span><input type="search" placeholder="Search title, company, skills" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} /></label>
              <button className="btn" style={{ minHeight: 40 }} onClick={exportCsv}>Export CSV</button>
            </div>
          </div>
          {rows.length ? (
            <div className="tscroll">
              <table>
                <thead><tr><th>Match</th><th>Role</th><th>Location</th><th>Experience</th><th>Salary</th><th>Posted</th><th>Source</th><th>Status</th><th><span className="sr">Link</span></th></tr></thead>
                <tbody>
                  {rows.map((j) => (
                    <Row key={j.key} j={j} open={open === j.key} onToggle={() => setOpen(open === j.key ? null : j.key)} onStatus={setStatus} onAsk={onAsk} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="empty">
              <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#8A93A6" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /><path d="M3 13h18" /></svg>
              <b>{jobs.length ? "No jobs match this filter" : "No jobs scraped yet"}</b>
              <div>{jobs.length ? "Try another source tab or clear the search." : "Run Naukri or LinkedIn above and results will appear here."}</div>
            </div>
          )}
        </section>
        <RunLog run={run} />
      </div>
    </div>
  );
}

function Row({ j, open, onToggle, onStatus, onAsk }) {
  return (
    <>
      <tr className={"r" + (open ? " open" : "")} onClick={onToggle} aria-expanded={open}>
        <td><span className={"score " + band(j.score)}>{j.score}</span></td>
        <td><div className="t">{j.title}</div><div className="c">{j.company}</div></td>
        <td>{j.loc}</td><td>{j.exp || "—"}</td><td>{j.sal || "Not disclosed"}</td>
        <td className="mut">{j.age || j.scan}</td>
        <td><span className={"tag " + j.src}>{j.src}</span></td>
        <td><span className={"tag st " + j.status.replace(" ", "-")}>{j.status}</span></td>
        <td><a href={j.url} target="_blank" rel="noopener noreferrer" onClick={(e) => e.stopPropagation()} style={{ fontWeight: 500, whiteSpace: "nowrap" }}>Open</a></td>
      </tr>
      {open && <tr className="d"><td colSpan="9"><Detail j={j} onStatus={onStatus} onAsk={onAsk} /></td></tr>}
    </>
  );
}

function Detail({ j, onStatus, onAsk }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard.writeText(j.cv).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); });
  const kws = (items, cls = "") => (items.length ? items.map((x) => <span key={x} className={"kw " + cls}>{x}</span>) : <span className="mut">none</span>);
  return (
    <div className="detail">
      <div className="actions">
        <span className={"score " + band(j.score)} style={{ height: 36, fontSize: 15 }}>{j.score} · {band(j.score)}</span>
        <span className="kw">{j.family}</span>
        <span className="mut">{j.headline}{j.also ? ` · also on ${j.also}` : ""} · scanned {j.scan}</span>
        <a className="open" href={j.url} target="_blank" rel="noopener noreferrer">Open job ↗</a>
        <button className="btn ask" onClick={() => onAsk(`Tell me about ${j.title} at ${j.company} (${j.key}): why this score, the gaps, and whether I should apply.`)}>Ask agent</button>
        <label>Status <select value={j.status} onChange={(e) => onStatus(j, e.target.value)}>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select></label>
      </div>
      <div><h3>Matched keywords</h3>{kws(j.hits)}</div>
      <div><h3>Gaps / risks</h3>{kws(j.gaps, "gap")}{j.notes.length > 0 && <div className="mut" style={{ marginTop: 6 }}>{j.notes.join("; ")}</div>}</div>
      <div><h3>Job description</h3><JobDescription j={j} /></div>
      <div><h3>Tailored CV <button className="btn" style={{ minHeight: 28, padding: "0 10px", marginLeft: 8 }} onClick={copy}>{copied ? "Copied" : "Copy"}</button></h3><pre className="cv">{j.cv}</pre></div>
    </div>
  );
}

function RunLog({ run }) {
  const ref = useRef(null);
  const [tab, setTab] = useState("naukri");
  const r = run[tab];
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [r.lines.length, tab]);
  useEffect(() => { const live = Object.keys(SOURCES).find((s) => run[s].running); if (live && !run[tab].running) setTab(live); }, [run.naukri.running, run.linkedin.running]);
  const cls = (l) => (/\$ python3/.test(l) ? "cmd-line" : /^Saved|Job descriptions added|No new matching/.test(l) ? "ok" : /PROBLEM|Traceback|Error|failed/i.test(l) ? "bad" : "");
  return (
    <section className="log" aria-label="Run log">
      <div className="head">
        <div className="tabs dark" role="group" aria-label="Log source">
          {Object.keys(SOURCES).map((s) => <button key={s} aria-pressed={tab === s} onClick={() => setTab(s)}>{SOURCES[s].name}{run[s].running ? " ●" : ""}</button>)}
        </div>
        <span>{r.running ? "running" : r.code == null ? "stdout" : `exit ${r.code} · ${r.finished}`}</span>
      </div>
      <div className="body" aria-live="polite" ref={ref}>
        {r.lines.length === 0 && <div className="wait">Waiting for a run. Press a scrape button to start the headless browser.</div>}
        {r.lines.map((l, i) => <div key={i} className={cls(l)}>{l}</div>)}
      </div>
    </section>
  );
}

const SNIP = "[Search-card snippet only; open the job for the full description]";
const BULLET = /^\s*(?:[-•*▪●–]|\d+[.)])\s+/;
const escRe = (t) => t.replace(/[.*+?^${}()|[\]\\\/]/g, "\\$&");

function Highlight({ text, hits, gaps }) {
  const terms = [...new Set([...hits, ...gaps].filter((t) => t.length > 1 && !/\s\(/.test(t)))].sort((a, b) => b.length - a.length);
  if (!terms.length) return text;
  const re = new RegExp(`(?<![a-z0-9+#])(${terms.map(escRe).join("|")})(?![a-z0-9])`, "gi");
  const gapSet = new Set(gaps.map((g) => g.toLowerCase()));
  return text.split(re).map((part, i) => (i % 2 ? <mark key={i} className={gapSet.has(part.toLowerCase()) ? "gap" : "hit"}>{part}</mark> : part));
}

function JobDescription({ j }) {
  const [open, setOpen] = useState(false);
  if (!j.jd) return <div className="jd">Not captured yet. <a href={j.url} target="_blank" rel="noopener noreferrer">Open the job</a> to read it.</div>;
  const snippet = j.jd.startsWith(SNIP);
  const body = (snippet ? j.jd.slice(SNIP.length) : j.jd).trim();
  const hl = (t) => <Highlight text={t} hits={j.hits} gaps={j.gaps} />;
  const blocks = body.split(/\n\s*\n/).map((b) => b.split("\n").map((l) => l.trim()).filter(Boolean)).filter((b) => b.length);
  const nodes = [];
  blocks.forEach((lines, bi) => {
    let i = 0;
    while (i < lines.length) {
      if (BULLET.test(lines[i])) {
        const items = [];
        while (i < lines.length && BULLET.test(lines[i])) items.push(lines[i++].replace(BULLET, ""));
        nodes.push(<ul key={`${bi}-${i}`}>{items.map((t, k) => <li key={k}>{hl(t)}</li>)}</ul>);
      } else if (i === 0 && lines[i].length < 60 && !/[.:,;]$/.test(lines[i]) && (lines.length > 1 || blocks.length > 1)) {
        nodes.push(<h4 key={`${bi}-${i}`}>{hl(lines[i++])}</h4>);
      } else {
        const para = [];
        while (i < lines.length && !BULLET.test(lines[i])) para.push(lines[i++]);
        nodes.push(<p key={`${bi}-${i}`}>{hl(para.join(" "))}</p>);
      }
    }
  });
  const long = body.length > 1200;
  return (
    <div className={"jd" + (long && !open ? " clamp" : "")}>
      {snippet && <div className="callout">Search-card snippet only. <a href={j.url} target="_blank" rel="noopener noreferrer">Open the job</a> for the full description.</div>}
      <div className="legend"><mark className="hit">on your CV</mark><mark className="gap">gap</mark></div>
      {nodes}
      {long && <button className="btn more" style={{ minHeight: 32 }} onClick={() => setOpen(!open)}>{open ? "Show less" : "Show full description"}</button>}
    </div>
  );
}
