"""Regression tests for the futures-only public surface."""

import asyncio
import json
from pathlib import Path
import runpy
import subprocess
import sys

import httpx
import pytest

from quantaalpha import cli
from quantaalpha.futures.config import load_futures_config
from quantaalpha.futures.cache import provenance
from quantaalpha.futures.results import list_runs

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("payload", ["asset_class: stock", "{}", "asset_class: other"])
def test_only_futures_profiles_are_accepted(tmp_path, payload):
    path = tmp_path / "other.yaml"
    path.write_text(payload, encoding="utf8")
    for command in (cli.mine, cli.backtest):
        with pytest.raises(SystemExit, match="expected asset_class: futures"):
            command(config_path=path)
        with pytest.raises(SystemExit, match="Choose one"):
            command(config_path=path, futures_config=path)
    assert list(tmp_path.iterdir()) == [path]


def test_api_rejects_unrelated_requests_before_dispatch(tmp_path):
    api = runpy.run_path(str(ROOT / "frontend-v2/backend/app.py"))
    app = api["app"]
    paths = set(app.openapi()["paths"]) - {"/", "/api/health"}
    assert "/api/v1/futures/start" in paths
    assert all(path.startswith("/api/v1/futures/") for path in paths)
    invalid = tmp_path / "other.yaml"
    invalid.write_text("asset_class: stock", encoding="utf8")

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for path in ("factors", "system/config", "backtest/config", "mining/directions"):
                assert (await client.get("/api/v1/" + path)).status_code == 404
            for kind in ("futures", "mining", "backtest"):
                endpoint = f"/api/v1/{kind}/start"
                assert (await client.post(endpoint, json={})).status_code == 422
                payload = {"futuresConfigPath": str(invalid)} if kind == "mining" else {"configPath": str(invalid)}
                if kind == "futures":
                    payload["mode"] = "prepare"
                assert (await client.post(endpoint, json=payload)).status_code == 422
                valid = "futuresConfigPath" if kind == "mining" else "configPath"
                payload.update({valid: "configs/futures.yaml", "stockPool": "example"})
                assert (await client.post(endpoint, json=payload)).status_code == 422
            assert (await client.get("/api/v1/futures/tasks")).json()["data"]["tasks"] == []

    asyncio.run(check())


def test_old_development_records_are_read_only(tmp_path):
    cfg = load_futures_config(ROOT / "configs/futures.yaml")
    for name, version in (("current", provenance(cfg.seed)), ("older", {})):
        directory = tmp_path / name
        directory.mkdir()
        manifest = dict(asset_class="futures", run_id=name, stage="futures_agent", status="paused",
                        supervision={"direction": "open interest"}, provenance=version)
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    records = {r["run_id"]: r for r in list_runs(tmp_path, config=cfg)}
    assert records["current"]["can_resume"]
    assert not records["older"]["can_resume"]
    assert not records["older"]["can_replay"]


@pytest.mark.parametrize("entry", ["quantaalpha/backtest/run_backtest.py", "quantaalpha/cli.py"])
def test_direct_script_starts_outside_package(tmp_path, entry):
    result = subprocess.run([sys.executable, "-B", str(ROOT / entry), "--help"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "backtest" in (result.stdout + result.stderr).lower()


@pytest.mark.parametrize("argv", [
    ["mine", "--universe", "other"],
    ["mine", "--agent", "--step-n", "10"],
    ["backtest", "--gm-backtest", "--factor-path", "old.json"],
    ["backtest", "--gm-backtest", "--simulate"],
    ["backtest", "--gm"],
])
def test_unknown_or_conflicting_arguments_never_dispatch(monkeypatch, argv):
    monkeypatch.setattr(cli, "_run", lambda *a, **kw: pytest.fail("task started before argument validation"))
    with pytest.raises(SystemExit) as exc:
        cli.app(argv)
    assert exc.value.code == 2
