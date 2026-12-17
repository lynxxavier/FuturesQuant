"""Offline contract tests for the two-model research path."""
import json
from dataclasses import replace
from datetime import date

import pytest

from quantaalpha.futures.config import load_futures_config
from quantaalpha.futures.gm_backtest import freeze_winner
from quantaalpha.futures.prepare import prepare_futures_run
from quantaalpha.futures.results import list_runs
from quantaalpha.llm import supervisor, workbuddy
from test_futures_preparation import DAYS, snapshot
from test_futures_research import research_snapshot


@pytest.fixture
def dual(research_snapshot, monkeypatch):
    config = load_futures_config(research_snapshot[0])
    cfg = replace(config, validation_end=date.fromisoformat(DAYS[5]), test_end=date.fromisoformat(DAYS[7]),
                  agent=replace(config.agent, mode="semi_auto", provider="workbuddy", model="worker",
                                rounds=3, min_validation_days=1))
    lead, worker = [], []
    decisions = [dict(hypothesis="价格与持仓", mechanism="压力", control="量价", falsifier="无增量", tasks=["增仓"]),
                 dict(action="REDIRECT", focus="检查换月影响", reason="需要对照"),
                 dict(action="ACCEPT", candidate="00001", reason="开发集证据有限")]
    endpoint = supervisor.Endpoint("https://not-real.invalid/v1", "lead", "private-test-key")
    monkeypatch.setattr(supervisor, "resolve", lambda: endpoint)

    def direct(ep, system, prompt, *, usage, max_tokens):
        assert ep == endpoint
        assert "test_report" not in prompt and "gm_report" not in prompt and "net_return" not in prompt
        lead.append(json.loads(prompt))
        usage["total_tokens"] = 111
        return json.dumps(decisions.pop(0))

    def execute(model, system, prompt, *, usage, max_tokens):
        assert model == "worker" and "private-test-key" not in str((system, prompt))
        assert "test_report" not in prompt and "net_return" not in prompt
        worker.append(system)
        usage["total_tokens"] = 55
        if system.startswith("Propose daily"):
            data = json.loads(prompt)
            assert data["research_plan"]["mechanism"] == "压力"
            return json.dumps({"candidates": [
                {"name": "test", "expressions": {"flow": f"$open_interest + {len(worker)}", "rank": "TS_MAX($close, 2)"}},
                {"name": "future", "expressions": {"bad": "DELAY($return, -1)"}}]})
        if system.startswith("Review validation"):
            return '{"observations":"limited","decision":true}'
        if system.startswith("Mutate"):
            return '{"new_hypothesis":"reversal","exploration_direction":"change"}'
        if system.startswith("Combine"):
            return '{"hybrid_hypothesis":"mix","fusion_logic":"combine"}'
        raise AssertionError(system)

    monkeypatch.setattr(supervisor, "complete", direct)
    monkeypatch.setattr(workbuddy, "complete", execute)
    return cfg, decisions, lead, worker


def mine(cfg, **kwargs):
    return prepare_futures_run(cfg, task_kind="mining", agent=True, **kwargs)


def test_redirect_accept_and_seal(dual):
    cfg, decisions, lead, worker = dual
    m = mine(cfg)
    assert m["status"] == "completed", m["progress"]
    state = m["supervision"]
    assert len(lead) == 3 and len(worker) == 8 and not decisions
    assert all("检查换月影响" in system for system in worker[-3:])
    assert state["usage"]["supervisor"]["tokens"] == 333 and state["usage"]["worker"]["tokens"] == 440
    assert state["accepted"] == "00001"
    assert "paired_ic_delta" in lead[-1]["candidates"][0]
    assert "test_report" not in m["files"] and "gm_report" not in m["files"]
    frozen, _ = freeze_winner(cfg, m["run_id"])
    assert frozen.factors.expressions["flow"] == "$open_interest + 1"
    root = cfg.output_dir / m["run_id"]
    for doc in root.glob("*.json"):
        assert "private-test-key" not in doc.read_text(encoding="utf-8")
    assert "rejected" in (root / "agent_report.json").read_text(encoding="utf-8")


def test_pause_and_resume(dual):
    cfg, _, lead, worker = dual
    m = mine(replace(cfg, agent=replace(cfg.agent, supervisor_max_calls=2)), direction="独立研究方向")
    assert m["status"] == "paused" and len(lead) == 2 and len(worker) == 8
    with pytest.raises(ValueError, match="completed"):
        freeze_winner(cfg, m["run_id"])
    resumed = mine(cfg, resume_from=m["run_id"])
    assert resumed["status"] == "completed", resumed["progress"]
    assert resumed["supervision"]["reused"] == 10
    assert resumed["run_id"] != m["run_id"] and len(worker) == 8 and len(lead) == 3


@pytest.mark.parametrize("stage,action", [(1, "STOP"), (2, "REJECT"), (2, "ACCEPT")])
def test_no_publish_when_stopped_or_invalid(dual, stage, action):
    cfg, decisions, lead, worker = dual
    decisions[stage] = dict(action=action, candidate="00002", reason="不满足要求")
    m = mine(cfg)
    assert m["status"] == ("paused" if action == "ACCEPT" else "stopped")
    assert len(lead) == stage + 1
    assert len(worker) == (5 if stage == 1 else 8)
    assert not list_runs(cfg.output_dir, config=cfg)[0]["can_replay"]
    assert not (cfg.output_dir / "factor_library.sqlite3").exists()


def test_tiny_budget_and_tamper(dual):
    cfg, _, lead, worker = dual
    m = mine(replace(cfg, agent=replace(cfg.agent, supervisor_max_tokens=1)))
    assert not worker and not lead and m["status"] == "paused"
    (cfg.output_dir / m["run_id"] / ".research-checkpoint.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="续跑校验"):
        mine(cfg, resume_from=m["run_id"])
    assert not worker and not lead


def test_pause_on_worker_error_and_resume(dual, monkeypatch):
    cfg, decisions, lead, worker = dual
    original = workbuddy.complete
    def fail(*args, **kwargs):
        raise ValueError("simulated outage")
    monkeypatch.setattr(workbuddy, "complete", fail)
    m = mine(cfg)
    assert m["status"] == "paused" and len(lead) == 1 and not worker
    assert m["supervision"]["usage"]["worker"]["estimated"] == 1
    monkeypatch.setattr(workbuddy, "complete", original)
    resumed = mine(cfg, resume_from=m["run_id"])
    assert resumed["status"] == "completed" and len(lead) == 3
    assert resumed["supervision"]["usage"]["worker"]["calls"] == 9


def test_no_eligible_or_supervisor_bypass(dual):
    cfg, _, lead, _ = dual
    m = mine(replace(cfg, agent=replace(cfg.agent, min_validation_days=200)))
    assert m["status"] == "stopped" and len(lead) == 2
    assert not any(c["eligible"] for c in m["supervision"]["shortlist"])
    assert "agent_report" not in m["files"]


@pytest.mark.parametrize("protocol", ["responses", "chat"])
def test_protocol_and_redaction(protocol, monkeypatch):
    import httpx
    endpoint = supervisor.Endpoint("https://example.invalid/v1", "custom", "private-test-key", protocol).validate()
    assert endpoint.key not in repr(endpoint)
    def post(self, url, **kwargs):
        assert not self.follow_redirects
        assert kwargs["headers"]["Authorization"] == "Bearer private-test-key"
        body = kwargs["json"]
        assert "private-test-key" not in str(body)
        if protocol == "chat":
            assert url.endswith("/chat/completions") and body["max_tokens"] == 1234
            data = dict(choices=[dict(message=dict(content="{}"), finish_reason="stop")])
        else:
            assert url.endswith("/responses") and body["max_output_tokens"] == 1234 and not body["store"]
            data = dict(status="completed", output=[dict(type="message", content=[dict(type="output_text", text="{}")])])
        return httpx.Response(200, json={**data, "usage": {"total_tokens": 12}})
    monkeypatch.setattr(httpx.Client, "post", post)
    usage = {}
    assert supervisor.complete(endpoint, "s", "p", usage=usage, max_tokens=1234) == "{}"
    assert usage["total_tokens"] == 12
    monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: httpx.Response(401, text="private-test-key"))
    with pytest.raises(ValueError, match="401") as exc:
        supervisor.complete(endpoint, "s", "p", usage={}, max_tokens=1234)
    assert "private-test-key" not in str(exc.value)


@pytest.mark.parametrize("bad", ["http://remote.invalid/v1", "https://remote.invalid/v1?token=foo",
                                "https://u:p@remote.invalid/v1", "http://127.0.0.1:7864/v1"])
def test_bad_endpoint(bad):
    with pytest.raises(ValueError):
        supervisor.Endpoint(bad, "x", "fake").validate()


def test_web_no_secret_and_no_automatic_fallback(monkeypatch):
    import asyncio
    import importlib.util
    from pathlib import Path
    httpx = pytest.importorskip("httpx")
    pytest.importorskip("fastapi")
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("semi_api", root / "frontend-v2/backend/app.py")
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    monkeypatch.setattr(supervisor, "_environment", lambda: [""] * 4)
    monkeypatch.setattr(supervisor, "_read_local", lambda: None)
    saved = []
    def save(base, model, key, protocol):
        saved.append(model)
        return dict(ready=True, model=model)
    monkeypatch.setattr(supervisor, "save_local", save)
    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url="http://test") as client:
            path = "/api/v1/futures/"
            cfg = (await client.get(path+"profile")).json()["data"]
            assert not cfg["supervisor"]["ready"] and cfg["config"]["agent"]["mode"] == "semi_auto"
            r = await client.post(path+"start", json={"mode":"agent"})
            assert r.status_code == 422 and not backend.tasks
            fields = dict(baseUrl="https://example.invalid/v1",model="new",key="test-key-only",protocol="chat")
            r = await client.put(path+"supervisor", json=fields)
            assert r.status_code == 403 and not saved
            headers = {"Origin":"http://127.0.0.1:3000"}
            r = await client.put(path+"supervisor", headers=headers, json=fields)
            assert r.status_code == 200 and saved == ["new"] and "test-key-only" not in r.text
            r = await client.put(path+"supervisor", headers=headers, json={**fields, "key": ["test-key-only"]})
            assert r.status_code == 422 and "test-key-only" not in r.text
    asyncio.run(verify())


def test_pipeline_never_replays_unapproved(monkeypatch, capsys):
    from quantaalpha.futures import __main__ as cli
    from test_futures_preparation import ROOT
    calls = []
    def prepare(cfg, **kwargs):
        calls.append(kwargs)
        return dict(status="stopped", run_id="stop")
    monkeypatch.setattr(cli, "prepare_futures_run", prepare)
    assert cli.main(["-c", str(ROOT/"configs/futures.yaml"), "--pipeline"]) == 0
    assert len(calls) == 1 and calls[0]["agent"] and "stopped" in capsys.readouterr().out


def test_model_can_change_without_forwarding_old_key(monkeypatch):
    import sys
    from types import SimpleNamespace
    if supervisor.os.name != "nt":
        pytest.skip("Windows Credential Manager")
    store = {}
    monkeypatch.setattr(supervisor, "_environment", lambda: [""] * 4)
    monkeypatch.setitem(sys.modules, "win32cred", SimpleNamespace(
        CRED_TYPE_GENERIC=1, CRED_PERSIST_LOCAL_MACHINE=2,
        CredWrite=lambda obj, flags: store.update(obj), CredRead=lambda *args: store))
    address = "https://example.invalid/v1"
    first = supervisor.save_local(address, "a", "private-test-key", "chat")
    second = supervisor.save_local(address, "b", "", "responses")
    assert first["model"] == "a" and second["model"] == "b"
    assert "private-test-key" not in json.dumps(second)
    assert supervisor.resolve().key == "private-test-key"
    with pytest.raises(ValueError, match="更换地址"):
        supervisor.save_local("https://elsewhere.invalid/v1", "b", "", "responses")
    assert supervisor.resolve().base_url == address
