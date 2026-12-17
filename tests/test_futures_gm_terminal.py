"""Tests for GoldMiner terminal auto-detection and auto-launch helper."""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "frontend-v2" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import gm_terminal  # noqa: E402


def test_find_gm_executable_override(tmp_path, monkeypatch):
    fake = tmp_path / "goldminer3.exe"
    fake.write_bytes(b"MZ")
    monkeypatch.setenv("GM_TERMINAL_EXE", str(fake))
    assert gm_terminal.find_gm_executable() == fake


@pytest.mark.anyio
async def test_ensure_gm_ready_launches_and_waits(tmp_path, monkeypatch):
    fake = tmp_path / "goldminer3.exe"
    fake.write_bytes(b"MZ")

    calls = {"probe": 0, "launched": 0}
    messages = []

    async def fake_probe(root, timeout=10.0):
        calls["probe"] += 1
        return calls["probe"] >= 3

    def fake_launch(exe=None):
        calls["launched"] += 1
        return fake

    monkeypatch.setattr(gm_terminal, "probe_gm_ready", fake_probe)
    monkeypatch.setattr(gm_terminal, "is_gm_process_running", lambda: False)
    monkeypatch.setattr(gm_terminal, "launch_gm_terminal", fake_launch)

    res = await gm_terminal.ensure_gm_ready(
        tmp_path, on_status=messages.append, wait_seconds=2.0, poll_interval=0.02,
    )
    assert res["ready"] is True and res["launched"] is True
    assert calls["launched"] == 1 and calls["probe"] == 3
    assert any("自动启动" in m for m in messages)


@pytest.mark.anyio
async def test_ensure_gm_ready_timeout(tmp_path, monkeypatch):
    async def never_ready(root, timeout=10.0):
        return False

    monkeypatch.setattr(gm_terminal, "probe_gm_ready", never_ready)
    monkeypatch.setattr(gm_terminal, "is_gm_process_running", lambda: True)

    with pytest.raises(RuntimeError, match="未连接成功"):
        await gm_terminal.ensure_gm_ready(tmp_path, wait_seconds=0.05, poll_interval=0.02)
