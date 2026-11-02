"""Offline checks for agent.py: tools against Postgres, and the tool loop with a scripted fake Claude.

    DATABASE_URL=postgresql:///jobmatch venv/bin/python test_agent.py
"""
import json
from types import SimpleNamespace as NS

import agent
import db


class Block(NS):
    def model_dump(self, exclude_none=True):
        return {k: v for k, v in vars(self).items() if v is not None}


class FakeStream:
    def __init__(self, reply):
        self.reply = reply

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for b in self.reply:
            if b["type"] == "text":
                for w in b["text"].split(" "):
                    yield NS(type="text", text=w + " ")

    def get_final_message(self):
        blocks = [Block(**b) for b in self.reply]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in self.reply) else "end_turn"
        return NS(content=blocks, stop_reason=stop, usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeClient:
    """Plays back a script: one list of content blocks per model call. Records what it was sent."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = NS(stream=self._stream)

    def _stream(self, **kw):
        self.calls.append(kw)
        return FakeStream(self.script.pop(0))


def events(gen):
    out = []
    for chunk in gen:
        head, data = chunk.strip().split("\n", 1)
        out.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


FIXTURES = [  # throwaway rows so the tests don't depend on a scraped DB (CI starts empty)
    {"src": "Test", "id": "1", "score": 88, "title": "Senior Backend Engineer", "company": "Acme", "loc": "Remote",
     "hits": ["python", "fastapi"], "gaps": [], "notes": [], "cv": "Tailored CV text", "jd": "Python backend role."},
    {"src": "Test", "id": "2", "score": 64, "title": "Python Developer", "company": "Beta", "loc": "Gurugram",
     "hits": ["python"], "gaps": ["go"], "notes": [], "cv": "CV text"},
]


def clear_fixtures():
    with db.connect() as c:
        c.execute("DELETE FROM jobs WHERE src = 'Test'")


def test_tools():
    t = agent.Tools()
    res, summary, cards = t.run("search_jobs", {"band": "Strong", "limit": 5})
    assert res["jobs"] and all(j["score"] >= 75 for j in res["jobs"]), res
    key = res["jobs"][0]["key"]
    res, _, cards = t.run("get_job", {"key": key})
    assert res["key"] == key and res["cv"] and cards[0]["key"] == key
    res, _, _ = t.run("search_jobs", {"location": "ncr", "min_score": 60})
    assert all(j["score"] >= 60 for j in res["jobs"])
    res, _, _ = t.run("pipeline_stats", {"scan": "latest"})
    assert res["total"] > 0 and res["latest_scan"]
    res, _, _ = t.run("get_resume", {})
    assert len(res["bullets"]) == len(agent.resume.BANK)
    old = next(j for j in db.all_jobs() if j["key"] == key)["status"]
    t.run("update_status", {"key": key, "status": "Skipped"})
    assert next(j for j in db.all_jobs() if j["key"] == key)["status"] == "Skipped"
    t.run("update_status", {"key": key, "status": old})
    try:
        t.run("get_job", {"key": "Nope:1"}); raise AssertionError("expected error")
    except ValueError:
        pass
    print("tools ok")


def test_loop():
    fake = FakeClient([
        [{"type": "text", "text": "Checking your strong matches."},
         {"type": "tool_use", "id": "t1", "name": "search_jobs", "input": {"band": "Strong", "limit": 3}},
         {"type": "tool_use", "id": "t2", "name": "get_job", "input": {"key": "Bad:0"}}],
        [{"type": "text", "text": "You have **2 strong** matches."}],
    ])
    ev = events(agent.run_turn(fake, agent.Tools(), [{"role": "user", "content": "best jobs?"}]))
    kinds = [e for e, _ in ev]
    assert kinds[-1] == "done" and "tool_start" in kinds and "error" not in kinds, kinds
    ends = [d for e, d in ev if e == "tool_end"]
    assert ends[0]["ok"] and ends[0]["jobs"] and not ends[1]["ok"]
    msgs = ev[-1][1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[2]["content"][1]["is_error"] is True
    # second model call got the tool results and the cached system prompt
    assert fake.calls[1]["messages"][-1]["content"][0]["tool_use_id"] == "t1"
    assert fake.calls[0]["system"][0]["cache_control"]["type"] == "ephemeral"
    text = "".join(d["delta"] for e, d in ev if e == "text")
    assert "strong" in text
    print("loop ok")


if __name__ == "__main__":
    db.init()
    clear_fixtures()
    db.ingest(FIXTURES)
    try:
        test_tools()
        test_loop()
    finally:
        clear_fixtures()
