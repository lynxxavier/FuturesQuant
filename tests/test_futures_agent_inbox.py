"""Antigravity acting as the supervisor through the local file inbox."""
import json
import threading
import time

import pytest

from quantaalpha.llm import agent_inbox, supervisor
from test_futures_supervision import dual, mine  # noqa: F401  (fixture reuse)
from test_futures_preparation import snapshot  # noqa: F401
from test_futures_research import research_snapshot  # noqa: F401


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("FQ_AGENT_INBOX", str(tmp_path / "inbox"))
    return agent_inbox.inbox_dir()


def test_resolve_agent_mode(monkeypatch):
    monkeypatch.setattr(supervisor, "_environment", lambda: ["", "", "", "agent"])
    endpoint = supervisor.resolve()
    assert endpoint.protocol == "agent" and endpoint.key == ""
    settings = supervisor.public_settings()
    assert settings["ready"] and settings["environment"] and settings["protocol"] == "agent"
    with pytest.raises(ValueError):
        supervisor.save_local("https://example.invalid/v1", "m", "k", "chat")
    with pytest.raises(ValueError):
        supervisor.complete(endpoint, "s", "p", usage={}, max_tokens=1000)


def test_inbox_rejects_then_accepts(inbox):
    def check(text):
        if json.loads(text).get("action") != "ACCEPT":
            raise ValueError("bad action")

    def answer():
        request = inbox / "abc.request.json"
        while not request.exists():
            time.sleep(0.05)
        (inbox / "abc.response.json").write_text('{"action":"MAYBE"}', encoding="utf-8")
        while not (inbox / "abc.error.txt").exists():
            time.sleep(0.05)
        assert [i["id"] for i in agent_inbox.pending() if not i["answered"]] == ["abc"]
        reply = inbox / "reply.json"
        reply.write_text('{"action":"ACCEPT"}', encoding="utf-8")
        agent_inbox.main(["reply", "abc", str(reply)])

    thread = threading.Thread(target=answer)
    thread.start()
    text = agent_inbox.complete("sys", '{"x":1}', request_id="abc", step="终审", run_id="r", check=check,
                                poll=0.05, timeout=10)
    thread.join()
    assert json.loads(text) == {"action": "ACCEPT"}
    assert not agent_inbox.pending() and (inbox / "done" / "abc.request.json").exists()


def test_inbox_timeout(inbox):
    with pytest.raises(ValueError, match="超时"):
        agent_inbox.complete("s", "p", request_id="t1", step="立项", run_id="r", check=lambda t: None,
                             poll=0.01, timeout=0.05)
    assert agent_inbox.pending()[0]["id"] == "t1"


def _responder(inbox, decisions, seen, stop):
    while not stop.is_set():
        for item in agent_inbox.pending():
            if not item["answered"] and not item["error"]:
                request = json.loads((inbox / f"{item['id']}.request.json").read_text(encoding="utf-8"))
                seen.append(request["step"])
                (inbox / f"{item['id']}.response.json").write_text(json.dumps(decisions.pop(0), ensure_ascii=False),
                                                                    encoding="utf-8")
        time.sleep(0.05)


def test_agent_supervises_full_run(dual, inbox, monkeypatch):
    cfg, decisions, lead, worker = dual
    monkeypatch.setattr(supervisor, "resolve", lambda: supervisor.agent_endpoint())
    seen, stop = [], threading.Event()
    thread = threading.Thread(target=_responder, args=(inbox, decisions, seen, stop), daemon=True)
    thread.start()
    try:
        m = mine(cfg)
    finally:
        stop.set()
        thread.join()
    assert m["status"] == "completed", m["progress"]
    assert seen == ["立项", "中期审查", "最终审查"] and not lead and len(worker) == 8
    assert m["supervision"]["accepted"] == "00001" and m["supervision"]["usage"]["supervisor"]["calls"] == 3


def test_agent_timeout_pauses_then_resumes(dual, inbox, monkeypatch):
    cfg, decisions, lead, worker = dual
    monkeypatch.setattr(supervisor, "resolve", lambda: supervisor.agent_endpoint())
    monkeypatch.setenv("FQ_AGENT_WAIT_SECONDS", "0.2")
    m = mine(cfg)
    assert m["status"] == "paused" and not worker
    assert m["supervision"]["usage"]["supervisor"]["calls"] == 0
    monkeypatch.setenv("FQ_AGENT_WAIT_SECONDS", "30")
    seen, stop = [], threading.Event()
    thread = threading.Thread(target=_responder, args=(inbox, decisions, seen, stop), daemon=True)
    thread.start()
    try:
        resumed = mine(cfg, resume_from=m["run_id"])
    finally:
        stop.set()
        thread.join()
    assert resumed["status"] == "completed", resumed["progress"]
    assert seen == ["立项", "中期审查", "最终审查"]
