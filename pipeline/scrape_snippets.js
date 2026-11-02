// Job-match daily scan: browser snippets for Claude in Chrome (run with javascript_tool).
// Lessons from the first run:
//  - javascript_tool returns only ~1 KB, so dump data into the page DOM and read it with get_page_text.
//  - Background tabs throttle timers; long loops can stall. Keep loops short or use a Web Worker.
//  - Bulk calls to LinkedIn's guest *search* API get HTTP 429; load normal search pages in hidden iframes instead.
//  - Naukri's /jobapi needs a captcha; never try to bypass it. Read the rendered search page (React props) instead.
//  - Save progress to localStorage so a tab reload doesn't lose data.

// ===================== shared =====================
window.JM = {
  TITLES: ['Senior Backend Engineer Python','Principal Backend Engineer','Staff Backend Engineer','Backend Engineering Manager',
    'Engineering Manager Backend','Technical Lead Backend','Tech Lead Python','Senior Software Engineer Python','Senior Python Developer',
    'Backend Team Lead','Engineering Manager Platform','Senior Platform Engineer','Kafka Backend Engineer','API Platform Engineer',
    'Senior AI Engineer LLM','GenAI Engineer Python','Technical Lead AI','Contract Backend Engineer Python','Fractional CTO',
    'Data Pipeline Engineer Python'],
  KEYS: ["python","fastapi","fast api","django","flask","postgresql","postgres","mysql","mongodb","redis","kafka","graphql","rest",
    "microservices","aws","lambda","sqs","docker","ci/cd","event-driven","event driven","serverless","observability","typescript",
    "nest","pandas","sql","llm","genai","gen ai","generative ai","langchain","rag","leadership","architecture","system design",
    "backend","java","spring","golang","go","node.js","nodejs",".net","c#","kubernetes","terraform","gcp","azure","vector db",
    "vector database","langgraph","airflow","spark","php","angular","react"],
  OFF: /\bjava\b|\.net|front ?end|react|ui\/ux|android|\bios\b|\bsap\b|salesforce|mainframe|network|database administrator|\bdba\b|devops|\bsre\b|\bqa\b|\btest|azure cloud|cloud architect|data scientist|mlops|sitewise|opentext|servicenow|oracle|golang developer|php/i,
  TECH: /engineer|developer|architect|lead|manager|cto|sde|programmer|head of engineering|technolog|specialist/i,
  NONTECH: /venture|private equity|due diligence|sales|recruit|accountant|marketing|functional consultant|security operations/i,
  kw(b) { const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return this.KEYS.filter(k => new RegExp('(?<![a-z0-9.])' + esc(k) + '(?![a-z0-9])').test(b)); },
  keep(title) { return this.TECH.test(title) && !this.NONTECH.test(title) && !this.OFF.test(title); },
  dump(lines) { document.body.innerHTML = '<main><pre id="d"></pre></main>';
    document.getElementById('d').textContent = 'BEGIN\n' + lines.join('\n') + '\nEND'; return lines.length; },
};

// ===================== NAUKRI (run on any https://www.naukri.com page, logged in) =====================
// Step N1: start collection (last 24h: jobAge=1). Then poll JSON.stringify(window.__nkst) until fin:true.
window.JM.naukri = function () {
  window.__nk = JSON.parse(localStorage.getItem('__nk_'+new Date().toISOString().slice(0,10)) || '{}'); window.__nkst = { log: [], fin: false };
  const load = (path, label) => new Promise(res => {
    const f = document.createElement('iframe'); f.style.cssText = 'width:1200px;height:900px;position:fixed;left:-3000px;top:0';
    f.src = path; document.body.appendChild(f); let tries = 0;
    const iv = setInterval(() => { tries++; let n = 0;
      try { for (const c of f.contentDocument.querySelectorAll('div.cursor-pointer.rounded-3xl')) {
          const k = Object.keys(c).find(k => k.startsWith('__reactFiber')); let fb = c[k], o;
          for (let i = 0; i < 15 && fb; i++) { for (const v of Object.values(fb.memoizedProps || {})) { if (v && typeof v === 'object' && v.jobId) { o = v; break; } } if (o) break; fb = fb.return; }
          if (!o) continue; n++;
          if (!window.__nk[o.jobId]) { const ph = Object.fromEntries((o.placeholders || []).map(p => [p.type, p.label]));
            const jd = (o.jobDescription || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
            window.__nk[o.jobId] = { id: o.jobId, title: o.title, company: o.companyName, exp: ph.experience || '', sal: ph.salary || '',
              loc: ph.location || '', age: (o.footerPlaceholderLabel || '').replace(/ Ago/i, ''),
              kw: window.JM.kw((o.title + ' ' + (o.tagsAndSkills || '') + ' ' + jd).toLowerCase()).join(','),
              slug: (o.jdURL || '').replace('/job-listings-', '').replace(/-\d{9,}$/, '') }; } } } catch (e) {}
      if ((n > 0 && tries > 8) || tries > 30) { clearInterval(iv); window.__nkst.log.push(label + ':' + n);
        localStorage.setItem('__nk_'+new Date().toISOString().slice(0,10), JSON.stringify(window.__nk)); f.remove(); res(n); } }, 1000); });
  (async () => { for (const t of window.JM.TITLES.map(x => x.toLowerCase())) { const slug = t.replace(/ /g, '-');
      await load('/' + slug + '-jobs?k=' + encodeURIComponent(t) + '&wfhType=2&jobAge=1', t + ' | remote');
      await load('/' + slug + '-jobs-in-delhi-ncr?k=' + encodeURIComponent(t) + '&l=delhi%20%2F%20ncr&jobAge=1', t + ' | delhi'); }
    window.__nkst.fin = true; })();
  return 'naukri started';
};
// Step N2: dump compact lines -> read with get_page_text -> save as naukri_1.txt (split into naukri_2.txt etc. if long)
// Line format: id | title | company | loc | exp | sal | age | kw | slug
window.JM.naukriDump = function () {
  return window.JM.dump(Object.values(window.__nk).filter(j => window.JM.keep(j.title)).map(j =>
    [j.id, j.title, j.company, j.loc, j.exp, j.sal, j.age, j.kw, j.slug].map(x => String(x || '').replace(/[|\n\t]/g, ' ').trim()).join(' | ')));
};

// ===================== LINKEDIN (run on https://www.linkedin.com/robots.txt, logged in) =====================
// Step L1: collect search cards (last 24h: f_TPR=r86400). Poll JSON.stringify({n:Object.keys(window.__li).length, ...window.__list}).
window.JM.linkedin = function () {
  window.__li = JSON.parse(localStorage.getItem('__li_'+new Date().toISOString().slice(0,10)) || '{}'); window.__list = { log: [], fin: false };
  const grab = doc => { let n = 0; for (const el of doc.querySelectorAll('[componentkey]')) {
      const m = el.getAttribute('componentkey').match(/\b(4\d{9})\b/); if (!m) continue;
      const parts = (el.innerText || '').split('\n').map(s => s.trim()).filter(Boolean).filter(s => !/^\(?Verified job\)?$/.test(s));
      if (parts.length < 3) continue; n++;
      if (!window.__li[m[1]]) { const title = parts[0].replace(/\s*\(Verified job\)\s*$/, ''); const i = parts[1] === title ? 2 : 1;
        const extra = parts.slice(i + 2, i + 5).join(' · ');
        window.__li[m[1]] = { id: m[1], title, company: parts[i], loc: parts[i + 1] || '',
          extra: (extra.match(/[\d.$]+[KM]? ?(INR|\/hr)[^·]*/) || [''])[0] + ' ' + (extra.match(/\d+ \w+ ago/) || [''])[0] + (/Applied/.test(extra) ? ' Applied' : '') }; } }
    return n; };
  const load = (qs, label) => new Promise(res => {
    const f = document.createElement('iframe'); f.style.cssText = 'width:1300px;height:2000px;position:fixed;left:-4000px;top:0';
    f.src = '/jobs/search-results/?' + qs; document.body.appendChild(f); let t = 0, last = -1;
    const iv = setInterval(() => { t++; let n = 0;
      try { const d = f.contentDocument; const sc = [...d.querySelectorAll('div')].find(x => x.scrollHeight > x.clientHeight + 200 && /overflow|scroll/.test(getComputedStyle(x).overflowY));
        if (sc) sc.scrollTop += 1200; n = grab(d); } catch (e) {}
      if ((n > 0 && n === last && t > 6) || t > 25) { clearInterval(iv); window.__list.log.push(label + ':' + n);
        localStorage.setItem('__li_'+new Date().toISOString().slice(0,10), JSON.stringify(window.__li)); f.remove(); res(n); } last = n; }, 1200); });
  (async () => { for (const t of window.JM.TITLES) {
      await load('keywords=' + encodeURIComponent(t) + '&location=India&f_WT=2&f_TPR=r86400', t + ' | remote');
      await load('keywords=' + encodeURIComponent(t) + '&location=Delhi%2C%20India&f_TPR=r86400', t + ' | delhi'); }
    window.__list.fin = true; })();
  return 'linkedin started';
};
// Step L2: dump cards -> save as linkedin.txt. Line format: id | title | company | loc | extra
window.JM.linkedinDump = function () {
  window.__liKeep = Object.values(window.__li).filter(j => window.JM.keep(j.title));
  return window.JM.dump(window.__liKeep.map(j => [j.id, j.title, j.company, j.loc, j.extra].map(x => String(x || '').replace(/[|\n\t]/g, ' ').trim()).join(' | ')));
};
// Step L3: fetch each job description in a Web Worker (not throttled). Poll JSON.stringify(window.__jdst).
window.JM.linkedinJD = function () {
  window.__jd = {}; const ids = window.__liKeep.map(j => j.id); window.__jdst = { done: 0, total: ids.length, err: 0, fin: false };
  const src = `onmessage=async e=>{const sleep=ms=>new Promise(r=>setTimeout(r,ms));for(const id of e.data){let html=null;for(let a=0;a<3;a++){try{const r=await fetch('https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/'+id,{credentials:'omit'});if(r.status===429){await sleep(20000);continue;}if(r.ok)html=await r.text();break;}catch(err){await sleep(3000);}}postMessage({id,html});await sleep(2500);}postMessage({done:true});};`;
  const w = new Worker(URL.createObjectURL(new Blob([src], { type: 'text/javascript' })));
  w.onmessage = e => { const m = e.data; if (m.done) { window.__jdst.fin = true; return; } window.__jdst.done++;
    if (!m.html) { window.__jdst.err++; return; }
    const d = new DOMParser().parseFromString(m.html, 'text/html'); const desc = d.querySelector('.show-more-less-html__markup, .description__text')?.textContent || '';
    const crit = Object.fromEntries([...d.querySelectorAll('.description__job-criteria-item')].map(x => [x.querySelector('h3')?.textContent.trim(), x.querySelector('span')?.textContent.trim()]));
    const yrs = desc.match(/(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(\d{1,2})?\s*\+?\s*years?/i) || [];
    window.__jd[m.id] = [m.id, window.JM.kw(desc.toLowerCase()).join(','), yrs[0] ? yrs[0].replace(/\s+/g, ' ') : '', crit['Seniority level'] || '', crit['Employment type'] || '', ''].join(' | '); };
  w.postMessage(ids); return 'jd worker started for ' + ids.length;
};
// Step L4: dump descriptions in the same order as linkedin.txt -> save as linkedin_jd.txt
window.JM.linkedinJDDump = function () {
  return window.JM.dump(window.__liKeep.map(j => window.__jd[j.id] || (j.id + ' | MISSING')));
};
