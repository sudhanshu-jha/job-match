import { useEffect, useMemo, useRef, useState } from "react";
import { marked } from "marked";
import DOMPurify from "dompurify";
import "./agent.css";

const STATUSES = ["Not applied", "Applied", "Interview", "Rejected", "Skipped"];
const STORE = "jm.agent.threads.v1";
const MAX_THREADS = 30;
const TOOL_LABELS = {
  search_jobs: ["Searching jobs", "Searched jobs"],
  get_job: ["Opening job", "Opened job"],
  pipeline_stats: ["Counting jobs", "Counted jobs"],
  update_status: ["Updating status", "Updated status"],
  get_resume: ["Reading your resume", "Read your resume"],
  scrape_status: ["Checking scrapers", "Checked scrapers"],
  start_scrape: ["Starting scrape", "Started scrape"],
};
const SUGGESTIONS = [
  { t: "Today's best matches", p: "What are my best new matches from the latest scan? Remote or Delhi NCR only." },
  { t: "Plan my applications", p: "Pick the 5 jobs I should apply to first this week and tell me why, one line each." },
  { t: "Draft a recruiter note", p: "Draft a short LinkedIn note to the recruiter for my top-scoring job, using only my resume." },
  { t: "Where am I weak?", p: "Across Good and Stretch jobs, which skill gaps come up most often?" },
  { t: "Pipeline status", p: "Give me a quick status of my pipeline: totals by band, what I've applied to, and any interviews." },
  { t: "Run a fresh scan", p: "Check the scrapers and start a Naukri scrape if nothing is running." },
];

marked.setOptions({ gfm: true, breaks: true });
const md = (s) => DOMPurify.sanitize(marked.parse(s || ""), { ADD_ATTR: ["target"] }).replace(/<a /g, '<a target="_blank" rel="noopener noreferrer" ');
const band = (s) => (s >= 75 ? "Strong" : s >= 60 ? "Good" : s >= 45 ? "Stretch" : "Weak");
const uid = () => Math.random().toString(36).slice(2, 10);
const load = () => { try { return JSON.parse(localStorage.getItem(STORE)) || []; } catch { return []; } };
const save = (threads) => {
  const keep = threads.slice(0, MAX_THREADS);
  for (let n = keep.length; n > 0; n--) {
    try { localStorage.setItem(STORE, JSON.stringify(keep.slice(0, n))); return; } catch { /* quota: drop oldest */ }
  }
};
const when = (ts) => {
  const d = (Date.now() - ts) / 864e5;
  return d < 1 ? "Today" : d < 2 ? "Yesterday" : d < 7 ? "This week" : "Older";
};

async function* sse(res) {
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = /^event: (.*)$/m.exec(chunk)?.[1], data = /^data: (.*)$/m.exec(chunk)?.[1];
      if (ev && data) yield [ev, JSON.parse(data)];
    }
  }
}

export default function Agent({ seed, onSeedUsed, onOpenDashboard }) {
  const [threads, setThreads] = useState(load);
  const [activeId, setActiveId] = useState(() => load()[0]?.id || null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [health, setHealth] = useState(null);
  const [sideOpen, setSideOpen] = useState(false);
  const abort = useRef(null);
  const scroller = useRef(null);
  const stick = useRef(true);
  const box = useRef(null);
  const active = threads.find((t) => t.id === activeId) || null;

  useEffect(() => { fetch("/api/agent/health").then((r) => r.json()).then(setHealth).catch(() => setHealth({ configured: false, offline: true })); }, []);
  useEffect(() => { save(threads); }, [threads]);
  useEffect(() => { if (seed) { send(seed, true); onSeedUsed?.(); } }, [seed]); // eslint-disable-line
  useEffect(() => { const el = scroller.current; if (el && stick.current && active?.items.length) el.scrollTop = el.scrollHeight; });
  useEffect(() => { const el = box.current; if (el) { el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 220) + "px"; } }, [input]);

  const patch = (id, fn) => setThreads((ts) => ts.map((t) => (t.id === id ? fn(t) : t)));
  const patchLast = (id, fn) => patch(id, (t) => { const items = t.items.slice(); items[items.length - 1] = fn(items[items.length - 1]); return { ...t, items }; });

  const newChat = () => { if (busy) return; setActiveId(null); setInput(""); setSideOpen(false); setTimeout(() => box.current?.focus(), 0); };
  const remove = (id) => { setThreads((ts) => ts.filter((t) => t.id !== id)); if (id === activeId) setActiveId(null); };

  async function send(text, fresh = false) {
    text = (text ?? input).trim();
    if (!text || busy) return;
    let t = fresh ? null : active;
    if (!t) {
      t = { id: uid(), title: text.slice(0, 60), created: Date.now(), updated: Date.now(), items: [], history: [] };
      setThreads((ts) => [t, ...ts]);
      setActiveId(t.id);
    }
    const id = t.id, history = t.history;
    patch(id, (x) => ({ ...x, updated: Date.now(), items: [...x.items, { role: "user", text }, { role: "assistant", parts: [], pending: true }] }));
    setInput(""); setBusy(true); stick.current = true;
    const ctrl = new AbortController(); abort.current = ctrl;
    const addText = (delta) => patchLast(id, (m) => {
      const parts = m.parts.slice(), last = parts[parts.length - 1];
      if (last?.type === "text") parts[parts.length - 1] = { ...last, text: last.text + delta }; else parts.push({ type: "text", text: delta });
      return { ...m, parts };
    });
    try {
      const res = await fetch("/api/agent/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ messages: history, text }), signal: ctrl.signal });
      if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || res.statusText); }
      for await (const [ev, d] of sse(res)) {
        if (ev === "text") addText(d.delta);
        else if (ev === "tool_start") patchLast(id, (m) => ({ ...m, parts: [...m.parts, { type: "tool", id: d.id, name: d.name, input: d.input, state: "run" }] }));
        else if (ev === "tool_end") patchLast(id, (m) => ({ ...m, parts: m.parts.map((p) => (p.id === d.id ? { ...p, state: d.ok ? "ok" : "err", summary: d.summary, jobs: d.jobs } : p)) }));
        else if (ev === "done") patch(id, (x) => ({ ...x, history: d.messages, model: d.model, usage: d.usage }));
        else if (ev === "error") throw new Error(d.message);
      }
    } catch (e) {
      if (e.name !== "AbortError") patchLast(id, (m) => ({ ...m, error: String(e.message || e) }));
      else patchLast(id, (m) => ({ ...m, stopped: true }));
    } finally {
      patchLast(id, (m) => ({ ...m, pending: false }));
      setBusy(false); abort.current = null;
    }
  }

  const setStatus = async (key, status) => {
    const [src, jid] = key.split(":");
    const r = await fetch(`/api/jobs/${src}/${jid}/status`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status }) });
    if (!r.ok) throw new Error("save failed");
  };

  const groups = useMemo(() => {
    const g = {};
    [...threads].sort((a, b) => b.updated - a.updated).forEach((t) => (g[when(t.updated)] ||= []).push(t));
    return Object.entries(g);
  }, [threads]);

  const notReady = health && !health.configured;
  return (
    <div className={"agent" + (sideOpen ? " side-open" : "")}>
      <aside className="ag-side" aria-label="Conversations">
        <button className="ag-new" onClick={newChat} disabled={busy}><Icon d="M12 5v14M5 12h14" /> New chat</button>
        <nav className="ag-threads">
          {groups.length === 0 && <div className="ag-none">Your conversations will show up here.</div>}
          {groups.map(([label, ts]) => (
            <div key={label}>
              <div className="ag-group">{label}</div>
              {ts.map((t) => (
                <div key={t.id} className={"ag-thread" + (t.id === activeId ? " on" : "")}>
                  <button onClick={() => { if (!busy) { setActiveId(t.id); setSideOpen(false); } }} title={t.title}>{t.title}</button>
                  <button className="x" aria-label={`Delete “${t.title}”`} onClick={() => remove(t.id)} disabled={busy && t.id === activeId}><Icon d="M6 6l12 12M18 6L6 18" /></button>
                </div>
              ))}
            </div>
          ))}
        </nav>
        <div className="ag-foot">
          <span className={"dot" + (health?.configured ? " ok" : "")} />
          {health == null ? "Connecting…" : health.offline ? "API offline" : health.configured ? health.model : "API key missing"}
        </div>
      </aside>
      <div className="ag-scrim" onClick={() => setSideOpen(false)} />

      <main className="ag-main">
        <header className="ag-head">
          <button className="ag-menu" aria-label="Show conversations" onClick={() => setSideOpen(true)}><Icon d="M4 7h16M4 12h16M4 17h16" /></button>
          <div className="ag-title">{active ? active.title : "New conversation"}</div>
          <span className="ag-chip"><Spark /> Job Match agent</span>
        </header>

        <div className="ag-scroll" ref={scroller} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; }}>
          {notReady && (
            <div className="ag-banner">
              {health.offline ? <>Can't reach the API. Start it with <code>venv/bin/uvicorn api:app --port 8000</code> in <code>pipeline/</code>.</>
                : <>Add <code>ANTHROPIC_API_KEY=…</code> to <code>pipeline/.env</code> and restart the API to turn the agent on.</>}
            </div>
          )}
          {!active || active.items.length === 0 ? (
            <div className="ag-empty">
              <div className="ag-orb"><Spark size={28} /></div>
              <h1>Hi Sudhanshu, what should we look at?</h1>
              <p>I can search and rank your scraped jobs, explain scores, draft notes from your resume, update statuses and kick off scrapes.</p>
              <div className="ag-sugg">
                {SUGGESTIONS.map((s) => (
                  <button key={s.t} onClick={() => send(s.p, !active)} disabled={busy || notReady}>
                    <b>{s.t}</b><span>{s.p}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="ag-msgs">
              {active.items.map((m, i) => (m.role === "user"
                ? <div key={i} className="ag-user"><div className="bubble">{m.text}</div></div>
                : <Assistant key={i} m={m} onAsk={(q) => send(q)} onStatus={setStatus} busy={busy} />))}
            </div>
          )}
        </div>

        <form className="ag-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <div className="ag-box">
            <textarea ref={box} rows={1} value={input} placeholder={notReady ? "Agent is not configured yet" : "Ask about your jobs, CVs or scrapes…"} aria-label="Message"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
            {busy
              ? <button type="button" className="ag-send stop" aria-label="Stop" onClick={() => abort.current?.abort()}><span className="sq" /></button>
              : <button type="submit" className="ag-send" aria-label="Send" disabled={!input.trim() || notReady}><Icon d="M12 19V5M5 12l7-7 7 7" /></button>}
          </div>
          <div className="ag-hint">
            <span>Enter to send · Shift+Enter for a new line</span>
            <button type="button" className="link" onClick={onOpenDashboard}>Open dashboard</button>
          </div>
        </form>
      </main>
    </div>
  );
}

function Assistant({ m, onAsk, onStatus, busy }) {
  const empty = !m.parts.length;
  return (
    <div className="ag-bot">
      <div className="ag-avatar" aria-hidden="true"><Spark /></div>
      <div className="ag-body">
        {empty && m.pending && <div className="ag-typing" aria-label="Thinking"><i /><i /><i /></div>}
        {m.parts.map((p, i) => (p.type === "text"
          ? <div key={i} className="ag-md" dangerouslySetInnerHTML={{ __html: md(p.text) }} />
          : <Tool key={p.id} p={p} onAsk={onAsk} onStatus={onStatus} busy={busy} />))}
        {m.pending && !empty && m.parts.at(-1)?.type === "text" && <span className="ag-caret" aria-hidden="true" />}
        {m.stopped && <div className="ag-note">Stopped.</div>}
        {m.error && <div className="ag-err">{m.error}</div>}
      </div>
    </div>
  );
}

function Tool({ p, onAsk, onStatus, busy }) {
  const [open, setOpen] = useState(false);
  const [run, done] = TOOL_LABELS[p.name] || [p.name, p.name];
  const args = Object.entries(p.input || {}).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(" · ");
  const jobs = p.jobs || [];
  return (
    <div className="ag-tool-wrap">
      <button className={"ag-tool " + p.state} onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="ic">{p.state === "run" ? <span className="spin" /> : p.state === "ok" ? <Icon d="M5 12l5 5L20 7" /> : <Icon d="M12 8v5M12 16h.01" />}</span>
        <span className="lbl">{p.state === "run" ? run : done}</span>
        {p.summary && <span className="sum">{p.summary}</span>}
        <Icon className="chev" d="M9 6l6 6-6 6" />
      </button>
      {open && <pre className="ag-args">{args || "no arguments"}</pre>}
      {jobs.length > 0 && (
        <div className={"ag-cards" + (jobs.length === 1 ? " one" : "")}>
          {jobs.slice(0, 8).map((j) => <JobCard key={j.key} j={j} onAsk={onAsk} onStatus={onStatus} busy={busy} />)}
          {jobs.length > 8 && <div className="ag-more">+{jobs.length - 8} more in the dashboard</div>}
        </div>
      )}
    </div>
  );
}

function JobCard({ j, onAsk, onStatus, busy }) {
  const [status, setStatus] = useState(j.status);
  const [err, setErr] = useState(false);
  const change = (s) => { const prev = status; setStatus(s); setErr(false); onStatus(j.key, s).catch(() => { setStatus(prev); setErr(true); }); };
  return (
    <article className="ag-card">
      <div className="top">
        <span className={"score " + band(j.score)}>{j.score}</span>
        <span className={"tag " + j.src}>{j.src}</span>
      </div>
      <div className="t" title={j.title}>{j.title}</div>
      <div className="c">{j.company}</div>
      <div className="meta">{[j.loc, j.exp, j.sal].filter(Boolean).join(" · ")}</div>
      <div className="row">
        <select aria-label={`Status for ${j.title}`} value={status} onChange={(e) => change(e.target.value)} className={err ? "bad" : ""}>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
        <a href={j.url} target="_blank" rel="noopener noreferrer" aria-label={`Open ${j.title} posting`}><Icon d="M14 5h5v5M19 5l-8 8M18 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h4" /></a>
        <button onClick={() => onAsk(`Tell me about ${j.title} at ${j.company} (${j.key}): why this score, the gaps, and whether I should apply.`)} disabled={busy}>Ask</button>
      </div>
    </article>
  );
}

function Icon({ d, className = "", size = 16 }) {
  return <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;
}
function Spark({ size = 16 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2c.4 3.9 1.6 6.4 3.4 8.1 1.7 1.7 4.2 2.9 6.6 3.4-2.4.5-4.9 1.7-6.6 3.4-1.8 1.7-3 4.2-3.4 7.1-.4-2.9-1.6-5.4-3.4-7.1C6.9 15.2 4.4 14 2 13.5c2.4-.5 4.9-1.7 6.6-3.4C10.4 8.4 11.6 5.9 12 2z" /></svg>;
}
