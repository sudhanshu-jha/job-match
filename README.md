# Job Match

![CI](https://github.com/OWNER/job-match/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)

Daily LinkedIn + Naukri job scan for senior backend / tech-lead roles (remote India or Delhi NCR):
**scrape → score against my resume → tailored CV per job → Postgres → React dashboard + Claude-powered agent.**

Architecture diagram: [`docs/architecture.excalidraw`](docs/architecture.excalidraw) (open at excalidraw.com).

## Features
- Headless Playwright scrape of LinkedIn and Naukri, deduplicated across runs
- 0–100 match score per job against the resume, plus a tailored CV and an Excel workbook
- Postgres store with per-job application status
- React dashboard and an Agent tab backed by Claude tool use
- One-command Docker setup

## Stack
Python 3.13 · FastAPI · Playwright · Postgres (psycopg 3) · Anthropic SDK · React 18 + Vite

## Layout
| Path | Purpose |
|---|---|
| `pipeline/job_scan.py` | Headless scrape; writes the day's raw files, then runs convert + build |
| `pipeline/scrape_snippets.js` | The same scrape as browser snippets for Claude in Chrome |
| `pipeline/scrape_loop.sh` | Repeats the scrape on an interval |
| `pipeline/convert.py`, `build.py`, `score.py` | Parse, score, tailored CVs, Excel workbook |
| `pipeline/db.py` | Postgres store |
| `pipeline/api.py` | FastAPI: jobs, statuses, scrape runner, UI hosting |
| `pipeline/agent.py` | Job Match agent (Claude + tools), mounted at `/api/agent` |
| `web/` | React dashboard + Agent tab |

## Quick start
### Docker
```bash
docker compose up --build      # Postgres + API/UI/scraper on http://localhost:8000
```
Reads `pipeline/.env` for `ANTHROPIC_API_KEY` if present.

Sign in to LinkedIn and Naukri once (saved in the `browser` volume, so it survives rebuilds):
```bash
docker compose run --rm --service-ports login
# open http://localhost:6080/vnc.html → Connect, sign in to both tabs, then press Enter in the terminal
```
Repeat only if a scrape starts landing on a login page.

### Local
```bash
cd pipeline
python3 -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/playwright install chromium
cp .env.example .env            # add ANTHROPIC_API_KEY for the agent
(cd ../web && npm ci && npm run build)
venv/bin/uvicorn api:app --port 8000   # http://localhost:8000  (agent: /#/agent)
```
Stop the local uvicorn before running Docker; both use port 8000.

## Configuration (`pipeline/.env`)
| Variable | Default | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | – | Required for the Agent tab only |
| `DATABASE_URL` | `postgresql:///jobmatch` | Local socket, current user |
| `JOBMATCH_AGENT_MODEL` | `claude-sonnet-5-5` | Claude model id |
| `JOBMATCH_AGENT_MAX_STEPS` | `10` | Tool-loop cap |

## Development
```bash
cd pipeline
uvx ruff check .                                                    # lint
DATABASE_URL=postgresql:///jobmatch venv/bin/python test_agent.py   # agent tests, no API calls
```
CI (`.github/workflows/ci.yml`) lints the pipeline, runs the agent tests against Postgres 16, and builds the web app.

## License
[MIT](LICENSE)
