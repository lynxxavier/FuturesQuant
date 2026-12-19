"""Tests for WorkBuddy weak-model discovery and reverse-proxy whitelist sync."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from quantaalpha.llm.workbuddy import (
    get_proxy_key_state,
    normalize_model_id,
    sync_worker_model_to_proxy,
)


def _seed_manager_db(db_path: Path, token: str, models: list[str], realm: str = "") -> None:
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute(
            """CREATE TABLE api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                prefix TEXT,
                key_hash TEXT,
                enabled INTEGER,
                models TEXT,
                realm TEXT
            )"""
        )
        conn.execute(
            "INSERT INTO api_keys(name, prefix, key_hash, enabled, models, realm) VALUES (?,?,?,?,?,?)",
            (
                "因子挖掘",
                token[:12],
                hashlib.sha256(token.encode("utf-8")).hexdigest(),
                1,
                json.dumps(models),
                realm,
            ),
        )
        conn.execute(
            "INSERT INTO api_keys(name, prefix, key_hash, enabled, models, realm) VALUES (?,?,?,?,?,?)",
            (
                "其他密钥",
                "wbk_other_00",
                hashlib.sha256(b"wbk_other_token_never_touched").hexdigest(),
                1,
                json.dumps(["fast-model"]),
                "cn",
            ),
        )
    conn.close()


def test_normalize_model_id():
    assert normalize_model_id("cn:deepseek-v4.1-flash") == "deepseek-v4.1-flash"
    assert normalize_model_id("deepseek-v4.1-flash") == "deepseek-v4.1-flash"
    assert normalize_model_id("global:gpt-5.4-mini") == "global:gpt-5.4-mini"
    with pytest.raises(ValueError):
        normalize_model_id("")
    with pytest.raises(ValueError):
        normalize_model_id("bad model with spaces")


def test_proxy_key_state_and_targeted_sync(tmp_path):
    db_path = tmp_path / "manager.db"
    token = "wbk_test_futuresquant_key_123456"
    _seed_manager_db(db_path, token, ["deepseek-v4.1-flash"], realm="cn")

    state = get_proxy_key_state(db_path=db_path, gateway_key=token)
    assert state["connected"] is True
    assert state["key_name"] == "因子挖掘"
    assert state["allowed_models"] == ["deepseek-v4.1-flash"]

    # Sync a new CN model (with cn: prefix) -> normalized and written ONLY to matched key
    synced = sync_worker_model_to_proxy("cn:glm-5.3-flash", db_path=db_path, gateway_key=token)
    assert synced["synced"] is True
    assert synced["allowed_models"] == ["glm-5.3-flash"]
    assert synced["realm"] == "cn"

    # Switching to a global model clears conflicting CN realm lock
    synced_global = sync_worker_model_to_proxy("global:gpt-5.4-mini", db_path=db_path, gateway_key=token)
    assert synced_global["allowed_models"] == ["global:gpt-5.4-mini"]
    assert synced_global["realm"] == ""

    # Unrelated key must remain untouched
    conn = sqlite3.connect(str(db_path))
    other = conn.execute("SELECT models, realm FROM api_keys WHERE name = '其他密钥'").fetchone()
    conn.close()
    assert json.loads(other[0]) == ["fast-model"]
    assert other[1] == "cn"


@pytest.mark.anyio
async def test_worker_model_api_updates_yaml_and_proxy(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    httpx = pytest.importorskip("httpx")

    db_path = tmp_path / "manager.db"
    token = "wbk_api_test_key_987654321"
    _seed_manager_db(db_path, token, ["deepseek-v4.1-flash"])
    monkeypatch.setenv("WORKBUDDY_MANAGER_DB", str(db_path))
    monkeypatch.setenv("FUTURESQUANT_WORKBUDDY_KEY", token)

    root = Path(__file__).resolve().parents[1]
    base_cfg = (root / "configs" / "futures.formal.yaml").read_text(encoding="utf-8")
    # Point relative paths to real repo dirs via absolute paths so validation succeeds in tmp_path
    cfg_file = tmp_path / "futures.test.yaml"
    cfg_file.write_text(
        base_cfg.replace("../data/", (root / "data").as_posix() + "/"),
        encoding="utf-8",
    )

    spec = importlib.util.spec_from_file_location("fq_worker_test_app", root / "frontend-v2/backend/app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    transport = httpx.ASGITransport(app=mod.app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        r_get = await client.get("/api/v1/futures/worker/models", params={"configPath": str(cfg_file)})
        assert r_get.status_code == 200
        d_get = r_get.json()["data"]
        assert d_get["currentModel"] == "deepseek-v4.1-flash"
        assert d_get["proxyKey"]["connected"] is True
        assert d_get["inSync"] is True

        r_put = await client.put(
            "/api/v1/futures/worker/model",
            headers={"origin": "http://127.0.0.1:3000", "content-type": "application/json"},
            json={"configPath": str(cfg_file), "model": "cn:fast-model", "syncProxy": True},
        )
        assert r_put.status_code == 200, r_put.text
        d_put = r_put.json()["data"]
        assert d_put["model"] == "fast-model"
        assert d_put["proxySynced"] is True
        assert d_put["proxyKey"]["allowed_models"] == ["fast-model"]

    # Confirm YAML and SQLite DB both updated
    assert "model: fast-model" in cfg_file.read_text(encoding="utf-8")
    state_after = get_proxy_key_state(db_path=db_path, gateway_key=token)
    assert state_after["allowed_models"] == ["fast-model"]
