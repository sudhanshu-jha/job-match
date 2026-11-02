import { useEffect, useState } from "react";

// Kanban view of the same jobs: one column per status. Drag a card to another column, or use its select (keyboard path).
const STATUSES = ["Not applied", "Applied", "Interview", "Rejected", "Skipped"];
const band = (s) => (s >= 75 ? "Strong" : s >= 60 ? "Good" : s >= 45 ? "Stretch" : "Weak");
const api = (path, opts) => fetch(path, opts).then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(e.detail || r.statusText), () => Promise.reject(r.statusText))));

export default function Board() {
  const [jobs, setJobs] = useState([]);
  const [error, setError] = useState("");
  const [over, setOver] = useState(null);
  useEffect(() => { api("/api/jobs").then(setJobs).catch((e) => setError("Could not load jobs: " + e)); }, []);

  const move = (j, status) => {
    if (j.status === status) return;
    const prev = jobs;
    setJobs(jobs.map((x) => (x.key === j.key ? { ...x, status } : x)));
    api(`/api/jobs/${j.src}/${j.id}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status }) })
      .catch((e) => { setError("Could not save status: " + e); setJobs(prev); });
  };

  return (
    <div className="wrap">
      <header className="top">
        <div>
          <div className="kicker">Job Match Pipeline</div>
          <h1>Job Board</h1>
          <div className="sub">{jobs.length} jobs by application status. Drag a card to move it, or use its status menu.</div>
        </div>
      </header>
      {error && <div className="card" style={{ padding: "10px 16px", color: "var(--red)", borderColor: "var(--red-bg)" }}>{error}</div>}
      <div className="board" aria-label="Jobs by status">
        {STATUSES.map((st) => {
          const col = jobs.filter((j) => j.status === st).sort((a, b) => b.score - a.score);
          return (
            <section
              key={st}
              aria-label={`${st}, ${col.length} jobs`}
              className={"col" + (over === st ? " over" : "")}
              onDragOver={(e) => { e.preventDefault(); setOver(st); }}
              onDragLeave={() => setOver(null)}
              onDrop={(e) => {
                e.preventDefault(); setOver(null);
                const j = jobs.find((x) => x.key === e.dataTransfer.getData("text/plain"));
                if (j) move(j, st);
              }}
            >
              <h2><span className={"tag st " + st.replace(" ", "-")}>{st}</span><span className="count">{col.length}</span></h2>
              {col.map((j) => (
                <article key={j.key} className="kcard" draggable onDragStart={(e) => { e.dataTransfer.setData("text/plain", j.key); e.dataTransfer.effectAllowed = "move"; }}>
                  <div className="row1"><span className={"score " + band(j.score)}>{j.score}</span><span className={"tag " + j.src}>{j.src}</span></div>
                  <div className="t">{j.title}</div>
                  <div className="c">{j.company}{j.loc ? ` · ${j.loc}` : ""}</div>
                  <div className="row2">
                    <a href={j.url} target="_blank" rel="noopener noreferrer">Open ↗</a>
                    <label><span className="sr">Status for {j.title}</span>
                      <select value={j.status} onChange={(e) => move(j, e.target.value)}>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
                    </label>
                  </div>
                </article>
              ))}
              {col.length === 0 && <div className="none">Drop jobs here</div>}
            </section>
          );
        })}
      </div>
    </div>
  );
}
